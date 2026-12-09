# 0024 — Two-Factor Sign-In (TOTP) and Password Reset by Email

## Status

Accepted — 2026-12-09. Threat model: docs/14 TM-22.

## Context

An owner moves money, issues refunds, closes the books and reads every customer, on a password
alone. A forgotten password had no way back: there was no reset, and no email channel at all
(`NotificationChannel.EMAIL` existed with no adapter). Both are basics a paying salon expects.

## Decision

1. **Password reset by emailed link, through Mailtrap** (`app/integrations/email`, Mailtrap's
   send API; its sandbox API when `MAILTRAP_SANDBOX_INBOX_ID` is set, so local and staging never
   email a real person).
   - `POST /auth/password/forgot` answers 202 for every address and publishes
     `PasswordResetRequested(user_id)` only for an active account. The worker mints the link and
     sends it, so **no credential is written to the outbox** and the response time does not reveal
     whether an account exists. 3 requests an hour per address, plus the per-IP login limit.
   - The link is a purpose token (`security.issue_purpose_token`, 30 minutes) carrying `pwf`, an
     HMAC fingerprint of the password hash it was issued against. A new password changes the hash,
     so **the link works once** and every older link dies, with no table of issued links.
   - `POST /auth/password/reset` bumps `token_version` (signs out everywhere), lifts the lockout,
     and emails the owner that the password changed (`PasswordChanged`). Two-factor sign-in still
     applies afterwards.
2. **TOTP (RFC 6238), stdlib only** (`app/core/totp.py`), as ADR-0006 keeps the JWT code.
   - **The secret is derived, never stored**: `HMAC(purpose key of SECRET_KEY, user_id:nonce)`.
     `users` holds only the nonce, the last used time step (replay refusal) and SHA-256 hashes of
     10 single-use recovery codes. Rotating `SECRET_KEY` therefore invalidates every
     authenticator; recovery codes still sign in, and support can clear it with
     `make mfa-reset email=…`.
   - **Login becomes two steps** for an enrolled account: `/auth/login` answers
     `{mfa_required, mfa_token}` (a 5-minute purpose token bound to `token_version`), and
     `/auth/login/totp` trades it with a code for the token pair. Wrong codes: 5 per 15 minutes per
     account, and they count towards the account lockout.
   - **Enrolling revokes every earlier token** (it bumps `token_version` and returns a new pair),
     so any token in use since then has passed the second factor. That is what lets
     `get_principal` mark a principal `second_factor` from the account row it already reads
     (`TokenState.totp_enabled`), with no claim in the token and no extra query.
3. **Owners and managers must use it** (`MFA_REQUIRED_ROLES`, `MFA_ENFORCE`, default on).
   `require_tenant_access` refuses a staff principal holding one of those roles without the second
   factor with 403 `mfa_enrollment_required`, on every business route; `require_superuser` does
   the same for the console. Roles in a token span businesses, so an account that owns one salon
   enrols wherever it works. Customers and other staff may turn it on and are not forced.

## Consequences

- The web app's `/app` layout asks `GET /auth/totp` once per account and sends an owner or
  manager without it to `/account/security`, which enrols with a QR code (`otpauth://`, drawn by
  `TicketQr`) and shows the recovery codes once.
- A wrong code answers 422 `invalid_totp_code`, not 401, so a signed-in page typing a wrong code
  does not set off the web client's refresh-and-retry.
- Without Mailtrap credentials the forgot route still answers 202; the worker logs
  `password_reset_email_not_configured` and drops the event rather than retrying forever.
- Not done: WebAuthn/passkeys, remembered devices, email verification at sign-up.
