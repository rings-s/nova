"""RFC 6238 TOTP, against the RFC's own test vectors. Pure — no database."""

from uuid import uuid4

import pytest

from app.core import totp

#: RFC 6238 appendix B, SHA-1, 8 digits, the ASCII secret "12345678901234567890".
RFC_SECRET = b"12345678901234567890"
RFC_VECTORS = [
    (59, "94287082"),
    (1111111109, "07081804"),
    (1111111111, "14050471"),
    (1234567890, "89005924"),
    (2000000000, "69279037"),
    (20000000000, "65353130"),
]


@pytest.mark.parametrize(("at", "expected"), RFC_VECTORS)
def test_rfc_6238_vectors(at: int, expected: str) -> None:
    assert totp.hotp(RFC_SECRET, at // totp.STEP_SECONDS, digits=8) == expected


def test_a_code_matches_its_own_step_and_one_either_side() -> None:
    now = 1_700_000_000
    step = totp.current_step(now)
    for offset in (-1, 0, 1):
        code = totp.hotp(RFC_SECRET, step + offset)
        assert totp.matching_step(RFC_SECRET, code, now=now) == step + offset
    assert totp.matching_step(RFC_SECRET, totp.hotp(RFC_SECRET, step + 2), now=now) is None
    assert totp.matching_step(RFC_SECRET, totp.hotp(RFC_SECRET, step - 2), now=now) is None


def test_a_used_step_cannot_be_used_again() -> None:
    now = 1_700_000_000
    step = totp.current_step(now)
    code = totp.hotp(RFC_SECRET, step)
    assert totp.matching_step(RFC_SECRET, code, now=now, after_step=step) is None
    assert totp.matching_step(RFC_SECRET, code, now=now, after_step=step - 1) == step


@pytest.mark.parametrize("code", ["", "12345", "1234567", "abcdef", "12 34 5x"])
def test_malformed_codes_never_match(code: str) -> None:
    assert totp.matching_step(RFC_SECRET, code) is None


def test_spaces_in_a_typed_code_are_ignored() -> None:
    now = 1_700_000_000
    code = totp.hotp(RFC_SECRET, totp.current_step(now))
    assert totp.matching_step(RFC_SECRET, f"{code[:3]} {code[3:]}", now=now) is not None


def test_the_secret_depends_on_key_account_and_nonce() -> None:
    user = uuid4()
    base = totp.derive_secret("root", user_id=user, nonce="n1")
    assert len(base) == totp.SECRET_BYTES
    assert base == totp.derive_secret("root", user_id=user, nonce="n1")
    assert base != totp.derive_secret("other-root", user_id=user, nonce="n1")
    assert base != totp.derive_secret("root", user_id=uuid4(), nonce="n1")
    assert base != totp.derive_secret("root", user_id=user, nonce="n2")


def test_the_provisioning_uri_is_what_authenticator_apps_read() -> None:
    uri = totp.provisioning_uri(RFC_SECRET, account="owner@example.com")
    assert uri.startswith("otpauth://totp/Nuvyra%3Aowner%40example.com?")
    assert f"secret={totp.to_base32(RFC_SECRET)}" in uri
    assert "issuer=Nuvyra" in uri and "digits=6" in uri and "period=30" in uri


def test_recovery_codes_are_unique_and_hash_regardless_of_formatting() -> None:
    codes = totp.new_recovery_codes()
    assert len(set(codes)) == totp.RECOVERY_CODE_COUNT
    code = codes[0]
    assert totp.hash_recovery_code(code) == totp.hash_recovery_code(code.upper().replace("-", " "))
