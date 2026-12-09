"""identity · DELIVERY layer — authentication endpoints.

Unauthenticated by design (that is the point of logging in), so these carry the
tightest rate limits in the system.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.deps import get_db_session
from app.core.security import (
    REFRESH_TOKEN_TTL_SECONDS,
    AuthenticationError,
    Principal,
    get_principal,
)
from app.core.throttling import (
    client_ip_key,
    login_rate_limit,
    refresh_rate_limit,
    write_rate_limit,
)
from app.modules.identity.auth_service import (
    AuthService,
    InvalidCredentialsError,
    InvalidTotpCodeError,
    MfaChallenge,
    TokenPair,
)
from app.modules.identity.dependencies import get_auth_service
from app.modules.identity.schemas import (
    ConfirmPhoneVerificationRequest,
    DisableTotpRequest,
    ForgotPasswordRequest,
    LoginRequest,
    MfaRequiredOut,
    RecoveryCodesOut,
    RefreshRequest,
    RegisterRequest,
    ResetPasswordRequest,
    TokenOut,
    TotpCodeRequest,
    TotpEnabledOut,
    TotpLoginRequest,
    TotpSetupOut,
    TotpStatusOut,
    UserOut,
)

router = APIRouter(prefix="/auth", tags=["auth"])

#: The browser's refresh token, when it signed in with `refresh_cookie`.
#: httpOnly, so page script, and anything injected into the page, cannot read
#: it. Sent only to these routes, and only from the same site (SameSite=Strict),
#: which also keeps another site from spending it.
REFRESH_COOKIE = "nova_refresh"
_REFRESH_COOKIE_PATH = "/api/v1/auth"


def _cookie_options() -> dict[str, Any]:
    # A test client, or a dev server reached over plain http, drops a Secure
    # cookie; everywhere else it must be Secure.
    secure = get_settings().env not in {"local", "test"}
    return {"path": _REFRESH_COOKIE_PATH, "httponly": True, "secure": secure, "samesite": "strict"}


def _token_out(tokens: TokenPair, response: Response, *, as_cookie: bool) -> TokenOut:
    """The pair, with the refresh token either in the body or in the cookie, never both."""
    if as_cookie:
        response.set_cookie(
            REFRESH_COOKIE,
            tokens.refresh_token,
            max_age=REFRESH_TOKEN_TTL_SECONDS,
            **_cookie_options(),
        )
    return TokenOut(
        access_token=tokens.access_token,
        refresh_token=None if as_cookie else tokens.refresh_token,
        token_type=tokens.token_type,
        expires_in=tokens.expires_in,
    )


@router.post(
    "/register",
    response_model=UserOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(login_rate_limit)],
)
async def register(
    payload: RegisterRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> UserOut:
    """Creates an account. It does not sign you in: call `POST /auth/login` next.

    Passwords are at least 12 characters. A new account is a customer; creating a
    business (`POST /tenants`) makes you its owner. Booking needs a phone number on
    the account."""
    user = await service.register(
        email=payload.email,
        password=payload.password,
        full_name=payload.full_name,
        phone=payload.phone,
    )
    await session.commit()
    return UserOut(id=str(user.id), email=user.email, full_name=user.full_name)


@router.get("/me", response_model=UserOut)
async def me(
    service: Annotated[AuthService, Depends(get_auth_service)],
    principal: Annotated[Principal, Depends(get_principal)],
) -> UserOut:
    """The signed-in account: who it is, whether it is a Nuvyra administrator, and
    whether it has, or must turn on, two-factor sign-in."""
    user = await service.get_account(principal)
    return UserOut(
        id=str(user.id),
        email=user.email,
        full_name=user.full_name,
        is_superuser=user.is_superuser,
        totp_enabled=user.totp_enabled_at is not None,
        mfa_required=_mfa_required(principal, is_superuser=user.is_superuser),
    )


def _mfa_required(principal: Principal, *, is_superuser: bool) -> bool:
    settings = get_settings()
    return settings.mfa_enforce and (
        is_superuser or bool(principal.roles & set(settings.mfa_required_roles))
    )


@router.post(
    "/login", response_model=TokenOut | MfaRequiredOut, dependencies=[Depends(login_rate_limit)]
)
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> TokenOut | MfaRequiredOut:
    """Signs in, returning an access token (15 minutes) and a refresh token (30 days).

    Send the access token as `Authorization: Bearer <token>`. With `refresh_cookie`,
    the refresh token is set as an httpOnly cookie instead of returned: what a
    browser should ask for. Every refusal answers 401 `invalid_credentials`,
    whether the password was wrong or repeated failures have locked the account
    for a while.

    An account with two-factor sign-in answers `{mfa_required: true, mfa_token}`
    instead: send that token with a code to `POST /auth/login/totp` within 5
    minutes."""
    try:
        tokens = await service.login(
            email=payload.email, password=payload.password, client_key=client_ip_key(request)
        )
    except InvalidCredentialsError:
        # A failed attempt's count, and any lock it triggers, must outlive the
        # error. Without this commit they rolled back with it, and no account
        # ever locked however many passwords were tried.
        await session.commit()
        raise
    await session.commit()
    if isinstance(tokens, MfaChallenge):
        return MfaRequiredOut(mfa_token=tokens.mfa_token, expires_in=tokens.expires_in)
    return _token_out(tokens, response, as_cookie=payload.refresh_cookie)


@router.post("/login/totp", response_model=TokenOut, dependencies=[Depends(login_rate_limit)])
async def login_with_totp(
    payload: TotpLoginRequest,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> TokenOut:
    """Finishes a two-factor sign-in: the `mfa_token` from `POST /auth/login`, and
    the authenticator app's 6-digit `code` or one unused `recovery_code`.

    Answers like `/login` (`refresh_cookie` included). A wrong, reused or expired
    code answers 422 `invalid_totp_code`; five wrong codes in 15 minutes answer
    429, and wrong codes count towards the account lockout."""
    try:
        tokens = await service.login_with_totp(
            mfa_token=payload.mfa_token, code=payload.code, recovery_code=payload.recovery_code
        )
    except InvalidTotpCodeError:
        # Same reason as `/login`: the failure count must outlive the error.
        await session.commit()
        raise
    await session.commit()
    return _token_out(tokens, response, as_cookie=payload.refresh_cookie)


@router.get("/totp", response_model=TotpStatusOut)
async def totp_status(
    service: Annotated[AuthService, Depends(get_auth_service)],
    principal: Annotated[Principal, Depends(get_principal)],
) -> TotpStatusOut:
    """Whether two-factor sign-in is on for the caller, how many recovery codes
    are left, and whether the account must use it."""
    user = await service.get_account(principal)
    return TotpStatusOut(
        enabled=user.totp_enabled_at is not None,
        recovery_codes_left=len(user.totp_recovery_hashes or []),
        required=_mfa_required(principal, is_superuser=user.is_superuser),
    )


@router.post("/totp/setup", response_model=TotpSetupOut, dependencies=[Depends(write_rate_limit)])
async def setup_totp(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[AuthService, Depends(get_auth_service)],
    principal: Annotated[Principal, Depends(get_principal)],
) -> TotpSetupOut:
    """Starts turning on two-factor sign-in: a new secret for an authenticator app.

    Show `otpauth_uri` as a QR code (or `secret` to type in), then confirm with
    `POST /auth/totp/enable`. Nothing changes at sign-in until then; asking again
    replaces the secret. 409 `totp_already_enabled` when it is already on."""
    enrolment = await service.begin_totp_enrolment(principal.subject_id)
    await session.commit()
    return TotpSetupOut(secret=enrolment.secret, otpauth_uri=enrolment.otpauth_uri)


@router.post(
    "/totp/enable", response_model=TotpEnabledOut, dependencies=[Depends(write_rate_limit)]
)
async def enable_totp(
    payload: TotpCodeRequest,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[AuthService, Depends(get_auth_service)],
    principal: Annotated[Principal, Depends(get_principal)],
) -> TotpEnabledOut:
    """Turns two-factor sign-in on with a code from the app just set up.

    Returns 10 recovery codes, shown only this once, and a new token pair: every
    earlier token, on every device, is revoked."""
    codes, tokens = await service.confirm_totp_enrolment(principal.subject_id, payload.code)
    await session.commit()
    return TotpEnabledOut(
        recovery_codes=codes,
        tokens=_token_out(tokens, response, as_cookie=payload.refresh_cookie),
    )


@router.post(
    "/totp/disable",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(write_rate_limit)],
)
async def disable_totp(
    payload: DisableTotpRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[AuthService, Depends(get_auth_service)],
    principal: Annotated[Principal, Depends(get_principal)],
) -> None:
    """Turns two-factor sign-in off. Needs the password and a code (or a recovery
    code). An owner or manager is then refused at every business route until it
    is turned on again."""
    await service.disable_totp(
        principal.subject_id,
        password=payload.password,
        code=payload.code,
        recovery_code=payload.recovery_code,
    )
    await session.commit()


@router.post(
    "/totp/recovery-codes",
    response_model=RecoveryCodesOut,
    dependencies=[Depends(write_rate_limit)],
)
async def regenerate_recovery_codes(
    payload: TotpCodeRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[AuthService, Depends(get_auth_service)],
    principal: Annotated[Principal, Depends(get_principal)],
) -> RecoveryCodesOut:
    """Replaces every recovery code with 10 new ones, shown only this once. Needs a
    current code from the app."""
    codes = await service.regenerate_recovery_codes(principal.subject_id, payload.code)
    await session.commit()
    return RecoveryCodesOut(recovery_codes=codes)


@router.post("/refresh", response_model=TokenOut, dependencies=[Depends(refresh_rate_limit)])
async def refresh(
    payload: RefreshRequest,
    request: Request,
    response: Response,
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> TokenOut:
    """Exchanges a refresh token for a new access and refresh token.

    Send the refresh token in the body, or send none to use the refresh cookie;
    the new one then replaces the cookie and is not returned. Call it when a
    request answers 401. The new access token carries your current memberships,
    so refresh after creating a business or accepting an invite to reach it.
    Refused after `POST /auth/logout-everywhere`."""
    from_cookie = payload.refresh_token is None
    token = request.cookies.get(REFRESH_COOKIE) if from_cookie else payload.refresh_token
    if not token:
        raise AuthenticationError("No refresh token. Sign in again.")
    tokens = await service.refresh(token)
    return _token_out(tokens, response, as_cookie=from_cookie)


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(refresh_rate_limit)],
)
async def logout(response: Response) -> None:
    """Signs this browser out: deletes the refresh cookie, which page script cannot.

    Tokens already issued stay valid until they expire (the access token within
    15 minutes). To end every one, on every device, use
    `POST /auth/logout-everywhere`."""
    response.delete_cookie(REFRESH_COOKIE, **_cookie_options())


@router.post(
    "/logout-everywhere",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(write_rate_limit)],
)
async def logout_everywhere(
    response: Response,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[AuthService, Depends(get_auth_service)],
    principal: Annotated[Principal, Depends(get_principal)],
) -> None:
    """Revokes every outstanding token for the caller.

    Bumps `token_version`. Every token already issued, access and refresh, is
    refused from its next use: `get_principal` compares the version on every
    request, and refresh does too.
    """
    await service.revoke_all_tokens(principal.subject_id)
    await session.commit()
    response.delete_cookie(REFRESH_COOKIE, **_cookie_options())


@router.post(
    "/phone/verify/request",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(write_rate_limit)],
)
async def request_phone_verification(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[AuthService, Depends(get_auth_service)],
    principal: Annotated[Principal, Depends(get_principal)],
) -> None:
    """Sends a short-lived, purpose-signed JWT to the account's own phone over
    WhatsApp (docs/14 TM-01).

    Proving the number is what lets a later self-service booking claim an
    existing, unclaimed customer record that phone matches — see
    `CustomerService.ensure_for_user`.
    """
    await service.request_phone_verification(principal.subject_id)
    await session.commit()


@router.post(
    "/phone/verify/confirm",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(write_rate_limit)],
)
async def confirm_phone_verification(
    payload: ConfirmPhoneVerificationRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[AuthService, Depends(get_auth_service)],
    principal: Annotated[Principal, Depends(get_principal)],
) -> None:
    """Proves the account's phone number with the token that
    `POST /auth/phone/verify/request` sent over WhatsApp.

    Once proven, a booking at a salon that already has you on record under that
    number links to that record instead of being refused."""
    await service.confirm_phone_verification(principal.subject_id, payload.token)
    await session.commit()


@router.post(
    "/password/forgot",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(login_rate_limit)],
)
async def forgot_password(
    payload: ForgotPasswordRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> None:
    """Emails a password reset link, valid once for 30 minutes.

    Always answers 202, whether or not the address has an account, so the form
    cannot be used to find out who does. At most 3 requests an hour per address.
    """
    await service.request_password_reset(email=payload.email, locale=payload.locale)
    await session.commit()


@router.post(
    "/password/reset",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(login_rate_limit)],
)
async def reset_password(
    payload: ResetPasswordRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> None:
    """Sets a new password with the token from the emailed link.

    Signs the account out on every device and emails the owner that the password
    changed. A used, expired or superseded link answers 422 `invalid_reset_token`.
    Sign in afterwards with `POST /auth/login`; two-factor sign-in still applies.
    """
    await service.reset_password(
        token=payload.token, new_password=payload.password, locale=payload.locale
    )
    await session.commit()
