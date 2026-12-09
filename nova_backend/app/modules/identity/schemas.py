from datetime import datetime
from uuid import UUID

from pydantic import Field, field_validator

from app.core.schemas import ApiSchema
from app.core.validators import validate_email
from app.modules.identity.domain import MembershipRole, StaffPermission


class CreateTenantRequest(ApiSchema):
    name_en: str = Field(min_length=1, max_length=200)
    name_ar: str = Field(min_length=1, max_length=200)
    phone: str
    default_currency: str = Field(default="SAR", min_length=3, max_length=3)

    # No `owner_user_id`: ownership is taken from the authenticated principal.
    # Accepting it would let a caller create a business owned by someone else.


class TenantOut(ApiSchema):
    id: UUID
    name_en: str
    name_ar: str
    slug: str
    phone: str
    default_currency: str
    created_at: datetime
    updated_at: datetime


class CreateCustomerRequest(ApiSchema):
    full_name: str = Field(min_length=1, max_length=255)
    phone: str = Field(max_length=32)
    email: str | None = Field(default=None, max_length=255)
    preferred_language: str | None = Field(default=None, max_length=8)
    marketing_consent: bool = False
    whatsapp_consent: bool = False
    notes: str | None = Field(default=None, max_length=2000)


class UpdateCustomerConsentRequest(ApiSchema):
    marketing_consent: bool | None = None
    whatsapp_consent: bool | None = None
    #: Reminder calls from Sara, the phone agent (ADR-0017).
    voice_consent: bool | None = None


class CustomerOut(ApiSchema):
    id: UUID
    tenant_id: UUID
    full_name: str
    phone: str
    email: str | None
    preferred_language: str
    marketing_consent: bool
    whatsapp_consent: bool
    #: Who last changed each flag ("customer" or "staff") and when; null until
    #: the flag is first turned on.
    marketing_consent_source: str | None = None
    marketing_consent_at: datetime | None = None
    whatsapp_consent_source: str | None = None
    whatsapp_consent_at: datetime | None = None
    voice_consent: bool = False
    voice_consent_source: str | None = None
    voice_consent_at: datetime | None = None
    notes: str | None
    created_at: datetime
    updated_at: datetime


class MyConsentOut(ApiSchema):
    """What a customer sees of their own record: their consent, and nothing
    staff wrote about them (`CustomerOut.notes`)."""

    marketing_consent: bool
    whatsapp_consent: bool
    marketing_consent_at: datetime | None = None
    whatsapp_consent_at: datetime | None = None
    voice_consent: bool = False
    voice_consent_at: datetime | None = None


class CreateMembershipRequest(ApiSchema):
    """Starts an invite to `email`, for whoever redeems its token.

    No `user_id`: an owner adding a colleague knows their email, not their
    internal id, and accepting an id would let a caller probe for valid ones.
    `email` is the inviter's own record of intent — never checked against
    whoever accepts (docs/14 TM-04).
    """

    email: str = Field(max_length=255)
    role: MembershipRole


class MembershipInviteOut(ApiSchema):
    """The invite, plus its one-time token.

    `token` is returned here and nowhere else — only its hash is stored.
    Relaying it to the actual person is the inviter's job.
    """

    id: UUID
    tenant_id: UUID
    email: str
    role: MembershipRole
    token: str
    expires_at: datetime
    created_at: datetime


class MembershipInviteSummary(ApiSchema):
    """A pending invite, listed without its token."""

    id: UUID
    tenant_id: UUID
    email: str
    role: MembershipRole
    expires_at: datetime
    created_at: datetime


class AcceptInviteRequest(ApiSchema):
    token: str = Field(min_length=1, max_length=128)


class UpdateMembershipRoleRequest(ApiSchema):
    role: MembershipRole


class MyAccessOut(ApiSchema):
    """What the caller may do in this business, for showing the right screens.

    `role` is None for a service principal, which is platform machinery rather
    than a member. Informational only: every request is still authorized on
    its own, so a stale copy of this in a client can hide a button but never
    grant anything.
    """

    role: MembershipRole | None
    permissions: list[StaffPermission]
    manageable_roles: list[MembershipRole]


class MembershipOut(ApiSchema):
    id: UUID
    tenant_id: UUID
    user_id: UUID
    # Denormalised from the linked account so a staff list is one request.
    # Never the password hash, the lockout counters, or the token version.
    email: str
    full_name: str
    role: MembershipRole
    is_active: bool
    created_at: datetime
    updated_at: datetime


# --- Authentication -------------------------------------------------------


class RegisterRequest(ApiSchema):
    email: str = Field(max_length=255)
    password: str = Field(min_length=12, max_length=200)
    full_name: str = Field(min_length=1, max_length=200)
    phone: str | None = None

    @field_validator("email")
    @classmethod
    def _normalise_email(cls, value: str) -> str:
        return validate_email(value)


class LoginRequest(ApiSchema):
    email: str = Field(max_length=255)
    password: str = Field(max_length=200)
    #: For browsers: set the refresh token as an httpOnly cookie instead of
    #: returning it, so no script on the page ever holds it. API clients leave
    #: it off and keep the token themselves.
    refresh_cookie: bool = False

    @field_validator("email")
    @classmethod
    def _normalise_email(cls, value: str) -> str:
        return validate_email(value)


class RefreshRequest(ApiSchema):
    #: Omit it to use the cookie a `refresh_cookie` sign-in set; the new refresh
    #: token then replaces the cookie and is not returned.
    refresh_token: str | None = Field(default=None, max_length=4096)


class ConfirmPhoneVerificationRequest(ApiSchema):
    #: The purpose-signed JWT `request_phone_verification` sent over WhatsApp
    #: (`security.issue_purpose_token`), not a typed-in code. A generous cap
    #: rather than none: request bodies have no size limit yet (docs/14
    #: TM-10), so an unbounded string field is a small, free thing to bound.
    token: str = Field(min_length=1, max_length=4096)


class ForgotPasswordRequest(ApiSchema):
    email: str = Field(max_length=255)
    #: The web app's language (`ar` or `en`), for the email's wording.
    locale: str | None = Field(default=None, max_length=16)

    @field_validator("email")
    @classmethod
    def _normalise_email(cls, value: str) -> str:
        return validate_email(value)


class ResetPasswordRequest(ApiSchema):
    #: The token from the emailed link (`?token=`).
    token: str = Field(min_length=1, max_length=4096)
    password: str = Field(min_length=12, max_length=200)
    locale: str | None = Field(default=None, max_length=16)


class TokenOut(ApiSchema):
    access_token: str
    #: None when it was set as the httpOnly refresh cookie instead.
    refresh_token: str | None
    token_type: str
    expires_in: int


class MfaRequiredOut(ApiSchema):
    """The password was right; finish with `POST /auth/login/totp`."""

    mfa_required: bool = True
    mfa_token: str
    expires_in: int


class TotpLoginRequest(ApiSchema):
    mfa_token: str = Field(min_length=1, max_length=4096)
    #: The 6-digit code from the authenticator app, or else a recovery code.
    code: str | None = Field(default=None, max_length=12)
    recovery_code: str | None = Field(default=None, max_length=32)
    refresh_cookie: bool = False


class TotpStatusOut(ApiSchema):
    enabled: bool
    recovery_codes_left: int
    #: This account must turn it on before managing a business (owner, manager
    #: or superuser).
    required: bool


class TotpSetupOut(ApiSchema):
    #: For typing into the app by hand. Shown once; never stored.
    secret: str
    #: Show as a QR code.
    otpauth_uri: str


class TotpCodeRequest(ApiSchema):
    code: str = Field(min_length=6, max_length=12)
    refresh_cookie: bool = False


class TotpEnabledOut(ApiSchema):
    #: Shown once. Each signs in once in place of a code.
    recovery_codes: list[str]
    #: Earlier tokens are revoked; carry on with these.
    tokens: TokenOut


class RecoveryCodesOut(ApiSchema):
    recovery_codes: list[str]


class DisableTotpRequest(ApiSchema):
    password: str = Field(max_length=200)
    code: str | None = Field(default=None, max_length=12)
    recovery_code: str | None = Field(default=None, max_length=32)


class UserOut(ApiSchema):
    id: str
    email: str
    full_name: str
    #: A Nuvyra administrator (`User.is_superuser`). Tells the web app to show
    #: the admin pages; every admin route checks it for itself.
    is_superuser: bool = False
    totp_enabled: bool = False
    #: Two-factor sign-in must be turned on before any business route answers.
    mfa_required: bool = False
