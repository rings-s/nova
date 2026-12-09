"""Time-based one-time passwords (RFC 6238), stdlib only.

What every authenticator app (Google Authenticator, 1Password, Microsoft
Authenticator, Authy) speaks: HMAC-SHA1 over a 30-second counter, truncated to
6 digits (RFC 4226 section 5.3). Kept to the standard library, like the JWT code
in `security.py` (ADR-0006), so nothing here depends on a third-party package.

The secret is never stored. `derive_secret` makes it from the root key and a
random nonce kept on the account (ADR-0024), so the users table holds nothing an
attacker could use to mint codes without also holding `SECRET_KEY`.
"""

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote, urlencode
from uuid import UUID

STEP_SECONDS = 30
DIGITS = 6
#: Codes from one step either side are accepted: a phone clock a little off, or
#: a code typed just as it rolled over.
WINDOW = 1
SECRET_BYTES = 20  # 160 bits, RFC 4226's recommended length for SHA-1
RECOVERY_CODE_COUNT = 10


def derive_secret(root_key: str, *, user_id: UUID, nonce: str) -> bytes:
    """The account's TOTP secret: a purpose-keyed HMAC of its id and nonce.

    A new nonce (re-enrolment) gives a new secret. Rotating `SECRET_KEY` changes
    every secret, so every authenticator must be enrolled again; recovery codes
    are hashed independently and still sign in to do that.
    """
    key = hmac.new(root_key.encode(), b"nova:totp", hashlib.sha256).digest()
    return hmac.new(key, f"{user_id}:{nonce}".encode(), hashlib.sha256).digest()[:SECRET_BYTES]


def new_nonce() -> str:
    return secrets.token_urlsafe(24)


def to_base32(secret: bytes) -> str:
    """The form authenticator apps take, without padding."""
    return base64.b32encode(secret).decode().rstrip("=")


def hotp(secret: bytes, counter: int, *, digits: int = DIGITS) -> str:
    """RFC 4226: HMAC-SHA1 of the counter, dynamically truncated."""
    digest = hmac.new(secret, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(value % (10**digits)).zfill(digits)


def current_step(now: float | None = None) -> int:
    return int((time.time() if now is None else now) // STEP_SECONDS)


def matching_step(
    secret: bytes, code: str, *, now: float | None = None, after_step: int | None = None
) -> int | None:
    """The time step `code` was generated for, within the window, or None.

    `after_step` refuses a code from that step or earlier: the last code that
    signed in cannot sign in again, even inside its 30 seconds.
    """
    code = code.strip().replace(" ", "")
    if len(code) != DIGITS or not code.isdigit():
        return None
    step = current_step(now)
    for candidate in range(step - WINDOW, step + WINDOW + 1):
        if after_step is not None and candidate <= after_step:
            continue
        if hmac.compare_digest(hotp(secret, candidate), code):
            return candidate
    return None


def provisioning_uri(secret: bytes, *, account: str, issuer: str = "Nuvyra") -> str:
    """The `otpauth://` URI an authenticator app reads from a QR code."""
    label = quote(f"{issuer}:{account}")
    query = urlencode(
        {
            "secret": to_base32(secret),
            "issuer": issuer,
            "algorithm": "SHA1",
            "digits": DIGITS,
            "period": STEP_SECONDS,
        }
    )
    return f"otpauth://totp/{label}?{query}"


def new_recovery_codes(count: int = RECOVERY_CODE_COUNT) -> list[str]:
    """Single-use backup codes, shown once: `xxxxx-xxxxx`, 50 bits each."""
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
    codes = []
    for _ in range(count):
        raw = "".join(secrets.choice(alphabet) for _ in range(10))
        codes.append(f"{raw[:5]}-{raw[5:]}")
    return codes


def hash_recovery_code(code: str) -> str:
    """SHA-256 is enough: the codes are random and high-entropy, not passwords."""
    normalised = code.strip().lower().replace(" ", "").replace("-", "")
    return hashlib.sha256(normalised.encode()).hexdigest()
