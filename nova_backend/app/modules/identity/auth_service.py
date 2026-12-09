"""identity · APPLICATION layer — authentication use cases.

The token issuer ADR-0006 listed as missing. Tokens are minted here from the
`memberships` table, so `Principal.tenant_ids` reflects real grants rather than
anything a client asserted.
"""

import asyncio
import hashlib
import hmac
import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import totp
from app.core.events import publish_event
from app.core.exceptions import DomainError, NotFoundError, ValidationDomainError
from app.core.passwords import hash_password, needs_rehash, verify_password
from app.core.rate_limit import (
    LOGIN_FAILURE_POLICY,
    RateLimiter,
    RateLimitExceeded,
    RateLimitPolicy,
)
from app.core.security import (
    ACCESS_TOKEN_TTL_SECONDS,
    REFRESH_TOKEN_TTL_SECONDS,
    AuthenticationError,
    AuthorizationError,
    MfaEnrollmentRequiredError,
    Principal,
    PrincipalKind,
    decode_purpose_token,
    decode_token,
    issue_purpose_token,
    issue_token,
    purpose_key,
)
from app.db.session import bypass_tenant_scope
from app.integrations.email import EmailClient, NotConfiguredEmailClient
from app.integrations.whatsapp.client import NotConfiguredWhatsAppClient, WhatsAppClient
from app.modules.identity.emails import password_changed_email, password_reset_email
from app.modules.identity.events import PasswordChanged, PasswordResetRequested
from app.modules.identity.models import Membership, User

logger = logging.getLogger(__name__)

#: Consecutive failed logins at one account, from any address, before it locks.
#:
#: Well above `LOGIN_FAILURE_POLICY`, the allowance for one client at one
#: account, on purpose. A lock stops the owner too, so it is kept for guessing
#: spread across several addresses: one address runs out of attempts long before
#: it could lock anybody out on its own.
MAX_FAILED_LOGINS = 20
LOCKOUT_DURATION = timedelta(minutes=15)

#: docs/14 TM-01. A short-lived, purpose-signed JWT (`issue_purpose_token`),
#: not a numeric one-time code in a database table: verifying the signature
#: is the whole check, so there is nothing to hash, store, or count wrong
#: guesses against — a valid signature cannot be brute-forced in any
#: practical time, unlike a 6-digit code. The token is not tracked as
#: single-use: replaying it before it expires only re-confirms an already-
#: idempotent fact (`phone_verified_at`), so the state that would buy is not
#: worth keeping.
PHONE_VERIFY_PURPOSE = "phone_verification"
PHONE_VERIFY_TTL_SECONDS = 10 * 60
#: Per account, not per client address: the account owner is the one who
#: should be requesting these, however many devices they use, and an
#: attacker who can only see the account (never its phone) should not be
#: able to ring it with WhatsApp messages indefinitely.
PHONE_VERIFY_REQUEST_POLICY = RateLimitPolicy(limit=3, window_seconds=15 * 60)

#: A reset link is a purpose token carrying `pwf`, a fingerprint of the password
#: hash it was issued against. Setting a new password changes the hash, so the
#: link works once, and any earlier link dies with it, without a table of
#: issued links to keep or clean up.
PASSWORD_RESET_PURPOSE = "password_reset"
PASSWORD_RESET_TTL_SECONDS = 30 * 60
#: Per address asked about, whether or not it has an account, so the limit
#: says nothing about which addresses do. Stops anyone using the form to flood
#: one inbox; `login_rate_limit` already caps each client address.
PASSWORD_RESET_REQUEST_POLICY = RateLimitPolicy(limit=3, window_seconds=60 * 60)

#: The second step of a two-factor sign-in (ADR-0024): a purpose token proving
#: the password was right, traded with a code for the real token pair. Bound to
#: `token_version`, so a password reset or logout-everywhere voids it.
MFA_LOGIN_PURPOSE = "mfa_login"
MFA_LOGIN_TTL_SECONDS = 5 * 60
#: Wrong codes per account. Five in 15 minutes against a 6-digit code accepted
#: over three steps leaves an attacker about 1 in 66,000 per window; failures
#: also count towards `MAX_FAILED_LOGINS`.
TOTP_FAILURE_POLICY = RateLimitPolicy(limit=5, window_seconds=15 * 60)


class InvalidCredentialsError(AuthenticationError):
    code = "invalid_credentials"

    def __init__(self) -> None:
        # Deliberately identical whether the email is unknown, the password is
        # wrong or the account is locked. Distinguishing them turns the login
        # form into an account enumeration oracle.
        super().__init__("Email or password is incorrect.")


class EmailAlreadyRegisteredError(DomainError):
    status_code = 409
    code = "email_already_registered"

    def __init__(self) -> None:
        super().__init__("That email address is already registered.")


class NoPhoneToVerifyError(ValidationDomainError):
    code = "no_phone_to_verify"

    def __init__(self) -> None:
        super().__init__("Add a phone number to your account before verifying it.")


class InvalidVerificationTokenError(ValidationDomainError):
    """One answer for wrong, expired, wrong-purpose, and missing — same
    reasoning as `InvalidCredentialsError`: distinguishing them tells a
    guesser which one they got right."""

    code = "invalid_verification_token"

    def __init__(self) -> None:
        super().__init__("That verification link or code is invalid or has expired.")


class InvalidResetTokenError(ValidationDomainError):
    """One answer for a wrong, expired, used or superseded reset link."""

    code = "invalid_reset_token"

    def __init__(self) -> None:
        super().__init__("That reset link is invalid or has expired. Ask for a new one.")


class InvalidTotpCodeError(ValidationDomainError):
    """A wrong, reused or expired code, recovery code or sign-in step.

    422, not 401: a signed-in caller typing a wrong code at enrolment must not
    set off the web client's refresh-and-retry, which a 401 does.
    """

    code = "invalid_totp_code"

    def __init__(self) -> None:
        super().__init__("That code is incorrect or has expired.")


class IncorrectPasswordError(ValidationDomainError):
    """The signed-in account's own password, asked again before a sensitive change."""

    code = "incorrect_password"

    def __init__(self) -> None:
        super().__init__("That password is incorrect.")


class TotpAlreadyEnabledError(DomainError):
    status_code = 409
    code = "totp_already_enabled"

    def __init__(self) -> None:
        super().__init__("Two-factor sign-in is already on. Turn it off first to change it.")


class TotpNotEnabledError(DomainError):
    status_code = 409
    code = "totp_not_enabled"

    def __init__(self) -> None:
        super().__init__("Two-factor sign-in is not on for this account.")


class MfaChallenge:
    """The password was right; a code is still needed (`login_with_totp`)."""

    __slots__ = ("expires_in", "mfa_token")

    def __init__(self, mfa_token: str) -> None:
        self.mfa_token = mfa_token
        self.expires_in = MFA_LOGIN_TTL_SECONDS


class TotpEnrolment:
    __slots__ = ("otpauth_uri", "secret")

    def __init__(self, secret: str, otpauth_uri: str) -> None:
        self.secret = secret
        self.otpauth_uri = otpauth_uri


class TokenPair:
    __slots__ = ("access_token", "expires_in", "refresh_token", "token_type")

    def __init__(self, access_token: str, refresh_token: str) -> None:
        self.access_token = access_token
        self.refresh_token = refresh_token
        self.expires_in = ACCESS_TOKEN_TTL_SECONDS
        self.token_type = "bearer"


def _email_digest(email: str) -> str:
    """Keys a limit to an account without writing the address into Redis."""
    return hashlib.sha256(email.encode()).hexdigest()[:32]


def _email_locale(locale: str | None) -> str:
    return "ar" if (locale or "").lower().startswith("ar") else "en"


class AuthService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        secret_key: str,
        limiter: RateLimiter,
        whatsapp: WhatsAppClient | None = None,
        email: EmailClient | None = None,
        public_app_url: str = "http://localhost:5173",
        mfa_enforce: bool = True,
    ) -> None:
        self.session = session
        self.secret_key = secret_key
        self.limiter = limiter
        self.whatsapp = whatsapp or NotConfiguredWhatsAppClient()
        self.email = email or NotConfiguredEmailClient()
        self.public_app_url = public_app_url.rstrip("/")
        self.mfa_enforce = mfa_enforce

    # --- registration ------------------------------------------------------

    async def register(
        self, *, email: str, password: str, full_name: str, phone: str | None = None
    ) -> User:
        email = email.strip().lower()

        if await self._find_by_email(email) is not None:
            raise EmailAlreadyRegisteredError()

        user = User(
            email=email,
            full_name=full_name,
            phone=phone,
            password_hash=await asyncio.to_thread(hash_password, password),
        )
        self.session.add(user)
        await self.session.flush()
        return user

    # --- login -------------------------------------------------------------

    async def login(
        self, *, email: str, password: str, client_key: str
    ) -> TokenPair | MfaChallenge:
        """Signs a user in, or refuses with one answer for every kind of failure.

        Three limits apply, each against a different attacker:

          - `login_rate_limit` caps how fast one client address tries anything
            (the router applies it);
          - `LOGIN_FAILURE_POLICY` stops one client address guessing at one
            account, without touching the owner signing in from anywhere else;
          - `MAX_FAILED_LOGINS` locks the account against guessing spread over
            many addresses.

        When this raises `InvalidCredentialsError` the caller must still commit.
        The failure count is the point of a failed attempt, and it used to roll
        back with the error, so no account ever locked.

        An account with two-factor sign-in gets an `MfaChallenge` instead of
        tokens; `login_with_totp` finishes the sign-in.
        """
        email = email.strip().lower()
        failures = f"login-failures:{_email_digest(email)}:{client_key}"

        # Asked before the account is looked up, so an address with no account
        # is limited exactly like one with an account.
        allowance = await self.limiter.peek(failures, LOGIN_FAILURE_POLICY)
        if not allowance.allowed:
            raise RateLimitExceeded(allowance.retry_after_seconds, LOGIN_FAILURE_POLICY)

        try:
            user = await self._authenticate(email, password)
        except InvalidCredentialsError:
            await self.limiter.check(failures, LOGIN_FAILURE_POLICY)
            raise

        # Successful login clears the failure counts and opportunistically
        # upgrades a hash whose cost parameters are now below policy.
        user.failed_login_attempts = 0
        user.locked_until = None
        if needs_rehash(user.password_hash):
            user.password_hash = await asyncio.to_thread(hash_password, password)
        await self.limiter.forget(failures)

        await self.session.flush()
        if user.totp_enabled_at is not None:
            return MfaChallenge(
                issue_purpose_token(
                    subject_id=user.id,
                    purpose=MFA_LOGIN_PURPOSE,
                    secret=self.secret_key,
                    ttl_seconds=MFA_LOGIN_TTL_SECONDS,
                    extra_claims={"ver": str(user.token_version)},
                )
            )
        return await self._issue_pair(user)

    async def login_with_totp(
        self, *, mfa_token: str, code: str | None, recovery_code: str | None
    ) -> TokenPair:
        """The second step: the challenge from `login`, and a code or recovery code.

        Wrong codes are limited per account (`TOTP_FAILURE_POLICY`) and count
        towards the lockout. Like `login`, the caller commits even when this
        raises, so the count survives.
        """
        try:
            claims = decode_purpose_token(
                mfa_token, purpose=MFA_LOGIN_PURPOSE, secret=self.secret_key
            )
            user_id = UUID(str(claims.get("sub")))
        except (AuthenticationError, ValueError) as exc:
            raise InvalidTotpCodeError() from exc

        user = await self.session.get(User, user_id)
        if (
            user is None
            or not user.is_active
            or user.totp_enabled_at is None
            or str(claims.get("ver")) != str(user.token_version)
        ):
            raise InvalidTotpCodeError()

        failures = f"totp-failures:{user.id}"
        allowance = await self.limiter.peek(failures, TOTP_FAILURE_POLICY)
        if not allowance.allowed:
            raise RateLimitExceeded(allowance.retry_after_seconds, TOTP_FAILURE_POLICY)

        if not self._accept_second_factor(user, code=code, recovery_code=recovery_code):
            await self.limiter.check(failures, TOTP_FAILURE_POLICY)
            await self._record_failed_login(user)
            raise InvalidTotpCodeError()

        user.failed_login_attempts = 0
        await self.limiter.forget(failures)
        await self.session.flush()
        return await self._issue_pair(user)

    async def refresh(self, refresh_token: str) -> TokenPair:
        claims = decode_token(refresh_token, secret=self.secret_key)

        # A refresh token must not be usable as an access token, or a stolen
        # long-lived token would grant immediate API access.
        if claims.get("typ") != "refresh":
            raise AuthenticationError("Expected a refresh token.")

        user = await self.session.get(User, UUID(claims["sub"]))
        if user is None or not user.is_active:
            raise AuthenticationError("Account is no longer active.")

        # Rejects tokens minted before a logout-everywhere or password change.
        if claims.get("ver", 0) != user.token_version:
            raise AuthenticationError("Token has been revoked.")

        return await self._issue_pair(user)

    async def revoke_all_tokens(self, user_id: UUID) -> None:
        """Logout-everywhere. Invalidates every outstanding token at once."""
        user = await self.session.get(User, user_id)
        if user is not None:
            user.token_version += 1
            await self.session.flush()

    async def set_account_active(self, user_id: UUID, *, active: bool) -> User:
        """Suspends or restores an account (the platform console, `admin`).

        Deactivating also bumps `token_version`, so the account's live tokens
        end with it rather than at their expiry: `get_principal` re-reads both
        on every request. Restoring leaves `token_version` alone; the owner
        signs in again.
        """
        user = await self.session.get(User, user_id)
        if user is None:
            raise NotFoundError(f"No account {user_id}.")
        if user.is_active != active:
            user.is_active = active
            if not active:
                user.token_version += 1
            await self.session.flush()
        return user

    # --- the caller's own account -------------------------------------------

    async def get_account(self, principal: Principal) -> User:
        """The account behind a staff or customer token. A service principal
        names none."""
        user = None
        if principal.kind is not PrincipalKind.SERVICE:
            user = await self.session.get(User, principal.subject_id)
        if user is None:
            raise AuthorizationError("This token does not belong to an account.")
        return user

    async def require_superuser(self, principal: Principal) -> None:
        """Refuses anyone but a Nuvyra administrator (`User.is_superuser`).

        Read from the account row on every call, never from the token, so
        clearing the flag takes effect at once. A service principal is platform
        machinery and passes, as it does for `MembershipService.require_permission`.
        """
        if principal.kind is PrincipalKind.SERVICE:
            return
        user = await self.session.get(User, principal.subject_id)
        if user is None or not user.is_superuser:
            raise AuthorizationError("Only a Nuvyra administrator can do this.")
        # The console reads and edits every tenant: never on a password alone.
        if self.mfa_enforce and user.totp_enabled_at is None:
            raise MfaEnrollmentRequiredError()

    # --- phone verification (docs/14 TM-01) --------------------------------

    async def request_phone_verification(self, user_id: UUID) -> None:
        """Sends a short-lived, purpose-signed JWT to the account's own phone.

        Required before `CustomerService.ensure_for_user` will let a
        self-service booking claim an existing, unclaimed customer record by
        phone match — otherwise the claim rests on nothing but the caller's
        say-so. Rate-limited per account: the account owner is the one who
        should be asking, however many devices they use.

        No server-side row is written for the token itself — `decode_
        purpose_token` verifies it by signature alone, so there is nothing to
        invalidate here the way an OTP row would need clearing on a fresh
        request. A replay before expiry only re-confirms an already-true
        fact; see `PHONE_VERIFY_PURPOSE`'s comment above.
        """
        user = await self.session.get(User, user_id)
        if user is None or not user.phone:
            raise NoPhoneToVerifyError()

        allowance = await self.limiter.check(
            f"phone-verify-request:{user_id}", PHONE_VERIFY_REQUEST_POLICY
        )
        if not allowance.allowed:
            raise RateLimitExceeded(allowance.retry_after_seconds, PHONE_VERIFY_REQUEST_POLICY)

        token = issue_purpose_token(
            subject_id=user_id,
            purpose=PHONE_VERIFY_PURPOSE,
            secret=self.secret_key,
            ttl_seconds=PHONE_VERIFY_TTL_SECONDS,
        )
        # No PII in the WhatsApp message body beyond the token: the phone
        # number and account name stay server-side (Curity JWT best practice
        # #2 — a front-channel message should not carry sensitive data, and
        # the token itself carries none either, only `sub`/`typ`/`jti`/times).
        await self.whatsapp.send_template_message(
            to_phone=user.phone,
            template_name="phone_verification",
            params={"token": token},
        )

    async def confirm_phone_verification(self, user_id: UUID, token: str) -> None:
        """Marks the account's phone verified, if `token` is live and its own.

        Checking `claims["sub"] == user_id` (not just that the token is
        valid for *some* account) matters: without it, a token that leaked
        from one account's WhatsApp thread could verify a different,
        already-authenticated caller's phone instead of its own.
        """
        try:
            claims = decode_purpose_token(
                token, purpose=PHONE_VERIFY_PURPOSE, secret=self.secret_key
            )
        except AuthenticationError as exc:
            raise InvalidVerificationTokenError() from exc

        if claims.get("sub") != str(user_id):
            raise InvalidVerificationTokenError()

        user = await self.session.get(User, user_id)
        if user is not None:
            user.phone_verified_at = datetime.now(UTC)
        await self.session.flush()

    # --- two-factor sign-in (TOTP, ADR-0024) ---------------------------------

    async def begin_totp_enrolment(self, user_id: UUID) -> TotpEnrolment:
        """A fresh secret for the authenticator app. Nothing changes at sign-in
        until `confirm_totp_enrolment` proves the app holds it."""
        user = await self._own_account(user_id)
        if user.totp_enabled_at is not None:
            raise TotpAlreadyEnabledError()
        user.totp_nonce = totp.new_nonce()
        await self.session.flush()
        secret = self._totp_secret(user)
        return TotpEnrolment(
            secret=totp.to_base32(secret),
            otpauth_uri=totp.provisioning_uri(secret, account=user.email),
        )

    async def confirm_totp_enrolment(self, user_id: UUID, code: str) -> tuple[list[str], TokenPair]:
        """Turns two-factor sign-in on with a code from the app.

        Returns the recovery codes, shown once, and a new token pair: every
        token issued before this one is revoked, since none of them passed a
        second factor.
        """
        user = await self._own_account(user_id)
        if user.totp_enabled_at is not None:
            raise TotpAlreadyEnabledError()
        if user.totp_nonce is None:
            raise TotpNotEnabledError()
        step = totp.matching_step(self._totp_secret(user), code)
        if step is None:
            raise InvalidTotpCodeError()

        codes = totp.new_recovery_codes()
        user.totp_enabled_at = datetime.now(UTC)
        user.totp_last_step = step
        user.totp_recovery_hashes = [totp.hash_recovery_code(c) for c in codes]
        user.token_version += 1
        await self.session.flush()
        return codes, await self._issue_pair(user)

    async def disable_totp(
        self, user_id: UUID, *, password: str, code: str | None, recovery_code: str | None
    ) -> None:
        """Turns it off. Needs the password and a code: a stolen session alone
        cannot remove the second factor."""
        user = await self._own_account(user_id)
        if user.totp_enabled_at is None:
            raise TotpNotEnabledError()
        if not await asyncio.to_thread(verify_password, password, user.password_hash):
            raise IncorrectPasswordError()
        if not self._accept_second_factor(user, code=code, recovery_code=recovery_code):
            raise InvalidTotpCodeError()
        user.totp_nonce = None
        user.totp_enabled_at = None
        user.totp_last_step = None
        user.totp_recovery_hashes = []
        await self.session.flush()

    async def regenerate_recovery_codes(self, user_id: UUID, code: str) -> list[str]:
        """Replaces every recovery code, used or not. Shown once."""
        user = await self._own_account(user_id)
        if user.totp_enabled_at is None:
            raise TotpNotEnabledError()
        if not self._accept_second_factor(user, code=code, recovery_code=None):
            raise InvalidTotpCodeError()
        codes = totp.new_recovery_codes()
        user.totp_recovery_hashes = [totp.hash_recovery_code(c) for c in codes]
        await self.session.flush()
        return codes

    def _totp_secret(self, user: User) -> bytes:
        assert user.totp_nonce is not None
        return totp.derive_secret(self.secret_key, user_id=user.id, nonce=user.totp_nonce)

    def _accept_second_factor(
        self, user: User, *, code: str | None, recovery_code: str | None
    ) -> bool:
        """Checks and spends one code: an app code no older than the last one
        used, or an unused recovery code, which is then removed."""
        if code:
            step = totp.matching_step(self._totp_secret(user), code, after_step=user.totp_last_step)
            if step is None:
                return False
            user.totp_last_step = step
            return True
        if recovery_code:
            digest = totp.hash_recovery_code(recovery_code)
            remaining = list(user.totp_recovery_hashes or [])
            if digest not in remaining:
                return False
            remaining.remove(digest)
            user.totp_recovery_hashes = remaining
            return True
        return False

    async def _own_account(self, user_id: UUID) -> User:
        user = await self.session.get(User, user_id)
        if user is None or not user.is_active:
            raise AuthorizationError("This token does not belong to an active account.")
        return user

    # --- password reset -----------------------------------------------------

    async def request_password_reset(self, *, email: str, locale: str | None) -> None:
        """Queues a reset link for `email`, if it opens an active account.

        Answers the same way for every address: the caller learns nothing about
        which have accounts. The link is minted and sent by the worker
        (`send_password_reset_email`), so no credential is written to the outbox
        and the response takes as long whether an email goes out or not.
        """
        email = email.strip().lower()
        allowance = await self.limiter.check(
            f"password-reset:{_email_digest(email)}", PASSWORD_RESET_REQUEST_POLICY
        )
        if not allowance.allowed:
            raise RateLimitExceeded(allowance.retry_after_seconds, PASSWORD_RESET_REQUEST_POLICY)

        user = await self._find_by_email(email)
        if user is None or not user.is_active:
            return
        await publish_event(
            self.session, PasswordResetRequested(user_id=user.id, locale=_email_locale(locale))
        )

    async def send_password_reset_email(self, user_id: UUID, *, locale: str) -> None:
        """Mints a reset link bound to the current password and emails it.

        Called by the worker. An account deactivated since the request gets
        nothing.
        """
        user = await self.session.get(User, user_id)
        if user is None or not user.is_active:
            return
        token = issue_purpose_token(
            subject_id=user.id,
            purpose=PASSWORD_RESET_PURPOSE,
            secret=self.secret_key,
            ttl_seconds=PASSWORD_RESET_TTL_SECONDS,
            extra_claims={"pwf": self._password_fingerprint(user.password_hash)},
        )
        content = password_reset_email(
            name=user.full_name,
            link=f"{self.public_app_url}/reset-password?token={token}",
            ttl_minutes=PASSWORD_RESET_TTL_SECONDS // 60,
            locale=locale,
        )
        await self.email.send(
            to=user.email,
            subject=content.subject,
            text=content.text,
            html=content.html,
            category="password_reset",
        )

    async def reset_password(self, *, token: str, new_password: str, locale: str | None) -> None:
        """Sets a new password with a link from `send_password_reset_email`.

        Signs the account out everywhere (`token_version`), lifts any lockout,
        and tells the owner by email. Two-factor sign-in, if on, still applies.
        """
        try:
            claims = decode_purpose_token(
                token, purpose=PASSWORD_RESET_PURPOSE, secret=self.secret_key
            )
            user_id = UUID(str(claims.get("sub")))
        except (AuthenticationError, ValueError) as exc:
            raise InvalidResetTokenError() from exc

        user = await self.session.get(User, user_id)
        if (
            user is None
            or not user.is_active
            or not hmac.compare_digest(
                str(claims.get("pwf") or ""), self._password_fingerprint(user.password_hash)
            )
        ):
            raise InvalidResetTokenError()

        user.password_hash = await asyncio.to_thread(hash_password, new_password)
        user.token_version += 1
        user.failed_login_attempts = 0
        user.locked_until = None
        await self.session.flush()
        await publish_event(
            self.session, PasswordChanged(user_id=user.id, locale=_email_locale(locale))
        )

    async def send_password_changed_email(self, user_id: UUID, *, locale: str) -> None:
        """Tells the owner their password changed. Called by the worker."""
        user = await self.session.get(User, user_id)
        if user is None:
            return
        content = password_changed_email(name=user.full_name, locale=locale)
        await self.email.send(
            to=user.email,
            subject=content.subject,
            text=content.text,
            html=content.html,
            category="password_changed",
        )

    def _password_fingerprint(self, password_hash: str) -> str:
        """Names the current password without revealing anything about it."""
        key = purpose_key(self.secret_key, "password_reset_fingerprint")
        return hmac.new(key.encode(), password_hash.encode(), hashlib.sha256).hexdigest()[:24]

    # --- internals ---------------------------------------------------------

    async def _authenticate(self, email: str, password: str) -> User:
        """The account these credentials open, or `InvalidCredentialsError`.

        Every refusal costs one password hash, so none answers measurably faster
        than another.
        """
        user = await self._find_by_email(email)
        if user is None:
            await asyncio.to_thread(hash_password, password)
            raise InvalidCredentialsError()

        if user.locked_until is not None and user.locked_until > datetime.now(UTC):
            # No separate "locked" answer. It told anyone which addresses have an
            # account, and a correct password must not reveal that either.
            await asyncio.to_thread(hash_password, password)
            raise InvalidCredentialsError()

        if not user.is_active or not await asyncio.to_thread(
            verify_password, password, user.password_hash
        ):
            await self._record_failed_login(user)
            raise InvalidCredentialsError()

        return user

    async def _find_by_email(self, email: str) -> User | None:
        stmt = select(User).where(func.lower(User.email) == email)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def _record_failed_login(self, user: User) -> None:
        user.failed_login_attempts += 1
        if user.failed_login_attempts >= MAX_FAILED_LOGINS:
            user.locked_until = datetime.now(UTC) + LOCKOUT_DURATION
            # Starts the count again, so the next lock needs as many fresh
            # failures. Left at the threshold, one failure each time a lock
            # expired would have re-locked the account indefinitely.
            user.failed_login_attempts = 0
            logger.warning("account_locked", extra={"user_id": str(user.id)})
        await self.session.flush()

    async def _active_tenant_ids(self, user_id: UUID) -> frozenset[UUID]:
        stmt = select(Membership.tenant_id).where(
            Membership.user_id == user_id, Membership.is_active.is_(True)
        )
        result = await self.session.execute(stmt)
        return frozenset(result.scalars().all())

    async def _active_roles(self, user_id: UUID) -> frozenset[str]:
        stmt = select(Membership.role).where(
            Membership.user_id == user_id, Membership.is_active.is_(True)
        )
        result = await self.session.execute(stmt)
        return frozenset(str(r) for r in result.scalars().all())

    async def _issue_pair(self, user: User) -> TokenPair:
        # `memberships` carries the RLS policy from `d4e5f6a7b8c9`, and login
        # has no tenant to scope to — "which salons does this person belong
        # to?" is the question being asked. With the variable unset the policy
        # fails closed and matches nothing, so without this bypass every login
        # would mint a token with an empty `tenants` claim and every staff
        # member would authenticate as a customer.
        #
        # This is the one request path allowed to open it. It is bounded the
        # way the payment webhook's is: the two reads below select `tenant_id`
        # and `role` keyed by `user_id`, nothing else in this transaction
        # touches a tenant table, and `SET LOCAL` releases it at commit.
        await bypass_tenant_scope(self.session)

        tenant_ids = await self._active_tenant_ids(user.id)
        roles = await self._active_roles(user.id)

        # A user with no tenant membership is a customer; any membership makes
        # them staff for the tenants they belong to.
        kind = PrincipalKind.STAFF if tenant_ids else PrincipalKind.CUSTOMER

        common: dict[str, Any] = {
            "subject_id": user.id,
            "kind": kind,
            "secret": self.secret_key,
            "tenant_ids": tenant_ids,
            "roles": roles,
            "token_version": user.token_version,
        }
        return TokenPair(
            access_token=issue_token(
                **common, ttl_seconds=ACCESS_TOKEN_TTL_SECONDS, token_type="access"
            ),
            refresh_token=issue_token(
                **common, ttl_seconds=REFRESH_TOKEN_TTL_SECONDS, token_type="refresh"
            ),
        )
