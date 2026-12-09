"""Two-factor sign-in (TOTP, ADR-0024): enrolment, the two-step login, recovery
codes, and who must use it. Needs Postgres."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import totp
from app.core.passwords import hash_password
from app.core.rate_limit import RateLimiter, RateLimitExceeded
from app.core.security import MfaEnrollmentRequiredError, Principal, PrincipalKind, get_principal
from app.modules.identity.auth_service import (
    TOTP_FAILURE_POLICY,
    AuthService,
    IncorrectPasswordError,
    InvalidTotpCodeError,
    MfaChallenge,
    TokenPair,
    TotpAlreadyEnabledError,
)
from app.modules.identity.models import User

SECRET = "totp-login-test-secret"
PASSWORD = "correct-horse-battery"
CLIENT = "203.0.113.9"


@pytest.fixture
def auth(db_session: AsyncSession) -> AuthService:
    return AuthService(db_session, secret_key=SECRET, limiter=RateLimiter())


@pytest_asyncio.fixture
async def user(db_session: AsyncSession) -> User:
    account = User(
        email=f"totp-{uuid4().hex[:8]}@example.com",
        full_name="Owner",
        password_hash=hash_password(PASSWORD),
    )
    db_session.add(account)
    await db_session.flush()
    return account


def _code(user: User, offset: int = 0) -> str:
    assert user.totp_nonce
    secret = totp.derive_secret(SECRET, user_id=user.id, nonce=user.totp_nonce)
    return totp.hotp(secret, totp.current_step() + offset)


async def _enrol(auth: AuthService, user: User) -> list[str]:
    await auth.begin_totp_enrolment(user.id)
    codes, _ = await auth.confirm_totp_enrolment(user.id, _code(user, -1))
    return codes


async def _challenge(auth: AuthService, user: User) -> str:
    result = await auth.login(email=user.email, password=PASSWORD, client_key=CLIENT)
    assert isinstance(result, MfaChallenge)
    return result.mfa_token


async def test_without_totp_login_returns_tokens(auth: AuthService, user: User) -> None:
    assert isinstance(
        await auth.login(email=user.email, password=PASSWORD, client_key=CLIENT), TokenPair
    )


async def test_enrolment_needs_a_code_and_revokes_older_tokens(
    auth: AuthService, user: User
) -> None:
    setup = await auth.begin_totp_enrolment(user.id)
    assert setup.otpauth_uri.startswith("otpauth://totp/")
    assert user.totp_enabled_at is None, "nothing changes until a code confirms it"

    with pytest.raises(InvalidTotpCodeError):
        await auth.confirm_totp_enrolment(
            user.id, "000000" if _code(user) != "000000" else "111111"
        )

    version = user.token_version
    codes, tokens = await auth.confirm_totp_enrolment(user.id, _code(user))
    assert len(codes) == totp.RECOVERY_CODE_COUNT
    assert user.totp_enabled_at is not None
    assert user.token_version == version + 1
    assert tokens.access_token

    with pytest.raises(TotpAlreadyEnabledError):
        await auth.begin_totp_enrolment(user.id)


async def test_login_then_code_signs_in_and_the_code_cannot_be_replayed(
    auth: AuthService, user: User
) -> None:
    await _enrol(auth, user)
    code = _code(user)

    tokens = await auth.login_with_totp(
        mfa_token=await _challenge(auth, user), code=code, recovery_code=None
    )
    assert tokens.access_token

    with pytest.raises(InvalidTotpCodeError):
        await auth.login_with_totp(
            mfa_token=await _challenge(auth, user), code=code, recovery_code=None
        )


async def test_a_recovery_code_works_once(auth: AuthService, user: User) -> None:
    codes = await _enrol(auth, user)

    await auth.login_with_totp(
        mfa_token=await _challenge(auth, user), code=None, recovery_code=codes[0].upper()
    )
    assert len(user.totp_recovery_hashes) == totp.RECOVERY_CODE_COUNT - 1
    with pytest.raises(InvalidTotpCodeError):
        await auth.login_with_totp(
            mfa_token=await _challenge(auth, user), code=None, recovery_code=codes[0]
        )


async def test_wrong_codes_are_limited_and_count_towards_the_lockout(
    auth: AuthService, user: User
) -> None:
    await _enrol(auth, user)
    token = await _challenge(auth, user)
    wrong = "000000" if _code(user) != "000000" else "999999"

    for _ in range(TOTP_FAILURE_POLICY.limit):
        with pytest.raises(InvalidTotpCodeError):
            await auth.login_with_totp(mfa_token=token, code=wrong, recovery_code=None)
    assert user.failed_login_attempts == TOTP_FAILURE_POLICY.limit

    with pytest.raises(RateLimitExceeded):
        await auth.login_with_totp(mfa_token=token, code=_code(user), recovery_code=None)


async def test_a_challenge_dies_with_a_password_reset_or_logout_everywhere(
    auth: AuthService, user: User
) -> None:
    await _enrol(auth, user)
    token = await _challenge(auth, user)
    await auth.revoke_all_tokens(user.id)
    with pytest.raises(InvalidTotpCodeError):
        await auth.login_with_totp(mfa_token=token, code=_code(user), recovery_code=None)


async def test_a_challenge_is_not_an_access_token(auth: AuthService, user: User) -> None:
    await _enrol(auth, user)
    with pytest.raises(InvalidTotpCodeError):
        await auth.login_with_totp(mfa_token="forged.token.here", code="123456", recovery_code=None)


async def test_turning_it_off_needs_the_password_and_a_code(auth: AuthService, user: User) -> None:
    codes = await _enrol(auth, user)
    with pytest.raises(IncorrectPasswordError):
        await auth.disable_totp(user.id, password="wrong", code=None, recovery_code=codes[0])
    with pytest.raises(InvalidTotpCodeError):
        await auth.disable_totp(user.id, password=PASSWORD, code=None, recovery_code="nope")

    await auth.disable_totp(user.id, password=PASSWORD, code=None, recovery_code=codes[1])
    assert user.totp_enabled_at is None and user.totp_recovery_hashes == []
    assert isinstance(
        await auth.login(email=user.email, password=PASSWORD, client_key=CLIENT), TokenPair
    )


async def test_new_recovery_codes_replace_the_old(auth: AuthService, user: User) -> None:
    old = await _enrol(auth, user)
    new = await auth.regenerate_recovery_codes(user.id, _code(user))
    assert not set(old) & set(new)
    with pytest.raises(InvalidTotpCodeError):
        await auth.login_with_totp(
            mfa_token=await _challenge(auth, user), code=None, recovery_code=old[0]
        )


async def test_a_superuser_without_totp_is_refused(auth: AuthService, user: User) -> None:
    user.is_superuser = True
    principal = Principal(subject_id=user.id, kind=PrincipalKind.CUSTOMER)
    with pytest.raises(MfaEnrollmentRequiredError):
        await auth.require_superuser(principal)
    user.totp_enabled_at = datetime.now(UTC)
    await auth.require_superuser(principal)


# --- who must use it, at the route boundary -----------------------------------


def _staff(tenant_id: UUID, role: str, *, second_factor: bool) -> Principal:
    return Principal(
        subject_id=uuid4(),
        kind=PrincipalKind.STAFF,
        tenant_ids=frozenset({tenant_id}),
        roles=frozenset({role}),
        second_factor=second_factor,
    )


@pytest.mark.parametrize(
    ("role", "second_factor", "refused"),
    [
        ("owner", False, True),
        ("manager", False, True),
        ("owner", True, False),
        ("receptionist", False, False),
    ],
)
async def test_owners_and_managers_must_enrol_before_any_business_route(
    app: FastAPI, client: AsyncClient, tenant_factory, role: str, second_factor: bool, refused: bool
) -> None:
    tenant = await tenant_factory()
    app.dependency_overrides[get_principal] = lambda: _staff(
        tenant.id, role, second_factor=second_factor
    )
    response = await client.get(f"/api/v1/tenants/{tenant.id}/memberships/me")
    if refused:
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "mfa_enrollment_required"
    else:
        assert response.json().get("error", {}).get("code") != "mfa_enrollment_required"
