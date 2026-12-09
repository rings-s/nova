"""Password reset: the request, the emailed link, and setting a new password.

Needs Postgres. The worker's half (minting and emailing the link) is called
directly with a fake email client, so no Mailtrap account is needed.
"""

from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.passwords import hash_password, verify_password
from app.core.rate_limit import RateLimiter, RateLimitExceeded
from app.core.security import issue_purpose_token
from app.db.outbox import OutboxEvent
from app.modules.identity.auth_service import (
    PASSWORD_RESET_PURPOSE,
    PASSWORD_RESET_REQUEST_POLICY,
    AuthService,
    InvalidResetTokenError,
)
from app.modules.identity.models import User

SECRET = "password-reset-test-secret"
OLD = "old-password-123"
NEW = "brand-new-password-456"


class FakeEmail:
    def __init__(self) -> None:
        self.sent: list[dict[str, str]] = []

    async def send(self, *, to: str, subject: str, text: str, html: str, category: str) -> str:
        self.sent.append(
            {"to": to, "subject": subject, "text": text, "html": html, "category": category}
        )
        return f"msg-{len(self.sent)}"


@pytest.fixture
def mail() -> FakeEmail:
    return FakeEmail()


@pytest.fixture
def auth(db_session: AsyncSession, mail: FakeEmail) -> AuthService:
    return AuthService(
        db_session,
        secret_key=SECRET,
        limiter=RateLimiter(),
        email=mail,
        public_app_url="https://app.example.com/",
    )


@pytest_asyncio.fixture
async def user(db_session: AsyncSession) -> User:
    account = User(
        email=f"reset-{uuid4().hex[:8]}@example.com",
        full_name="Noura",
        password_hash=hash_password(OLD),
    )
    db_session.add(account)
    await db_session.flush()
    return account


async def _events(db_session: AsyncSession, name: str) -> list[OutboxEvent]:
    await db_session.flush()
    result = await db_session.execute(select(OutboxEvent).where(OutboxEvent.event_name == name))
    return list(result.scalars())


def _token_from(mail: FakeEmail) -> str:
    text = mail.sent[-1]["text"]
    return text.split("reset-password?token=")[1].split()[0]


async def test_a_known_address_queues_an_email_without_a_token(
    auth: AuthService, user: User, db_session: AsyncSession
) -> None:
    await auth.request_password_reset(email=user.email.upper(), locale="ar-SA")

    (event,) = await _events(db_session, "PasswordResetRequested")
    assert event.payload == {"user_id": str(user.id), "locale": "ar"}
    assert event.tenant_id is None


async def test_an_unknown_address_answers_the_same_and_queues_nothing(
    auth: AuthService, db_session: AsyncSession
) -> None:
    await auth.request_password_reset(email="nobody-here@example.com", locale="en")
    assert await _events(db_session, "PasswordResetRequested") == []


async def test_requests_are_limited_per_address(auth: AuthService) -> None:
    for _ in range(PASSWORD_RESET_REQUEST_POLICY.limit):
        await auth.request_password_reset(email="flood@example.com", locale="en")
    with pytest.raises(RateLimitExceeded):
        await auth.request_password_reset(email="flood@example.com", locale="en")


async def test_the_emailed_link_sets_a_new_password_once(
    auth: AuthService, user: User, mail: FakeEmail, db_session: AsyncSession
) -> None:
    await auth.send_password_reset_email(user.id, locale="en")
    assert mail.sent[0]["to"] == user.email
    assert mail.sent[0]["category"] == "password_reset"
    assert "https://app.example.com/reset-password?token=" in mail.sent[0]["text"]
    token = _token_from(mail)
    version = user.token_version

    await auth.reset_password(token=token, new_password=NEW, locale="en")

    assert verify_password(NEW, user.password_hash)
    assert user.token_version == version + 1
    assert len(await _events(db_session, "PasswordChanged")) == 1

    with pytest.raises(InvalidResetTokenError):
        await auth.reset_password(token=token, new_password="another-password-789", locale="en")


async def test_a_newer_password_kills_an_older_link(
    auth: AuthService, user: User, mail: FakeEmail
) -> None:
    await auth.send_password_reset_email(user.id, locale="en")
    first = _token_from(mail)
    await auth.send_password_reset_email(user.id, locale="en")
    second = _token_from(mail)

    await auth.reset_password(token=second, new_password=NEW, locale="en")
    with pytest.raises(InvalidResetTokenError):
        await auth.reset_password(token=first, new_password="another-password-789", locale="en")


async def test_a_reset_lifts_a_lockout(auth: AuthService, user: User, mail: FakeEmail) -> None:
    user.failed_login_attempts = 7
    await auth.send_password_reset_email(user.id, locale="en")
    await auth.reset_password(token=_token_from(mail), new_password=NEW, locale="en")
    assert user.failed_login_attempts == 0
    assert user.locked_until is None


@pytest.mark.parametrize("token", ["not-a-token", ""])
async def test_garbage_is_refused(auth: AuthService, token: str) -> None:
    with pytest.raises(InvalidResetTokenError):
        await auth.reset_password(token=token or "x", new_password=NEW, locale="en")


async def test_a_token_for_another_purpose_is_refused(auth: AuthService, user: User) -> None:
    token = issue_purpose_token(
        subject_id=user.id, purpose="phone_verification", secret=SECRET, ttl_seconds=600
    )
    with pytest.raises(InvalidResetTokenError):
        await auth.reset_password(token=token, new_password=NEW, locale="en")


async def test_a_reset_token_without_the_fingerprint_is_refused(
    auth: AuthService, user: User
) -> None:
    token = issue_purpose_token(
        subject_id=user.id, purpose=PASSWORD_RESET_PURPOSE, secret=SECRET, ttl_seconds=600
    )
    with pytest.raises(InvalidResetTokenError):
        await auth.reset_password(token=token, new_password=NEW, locale="en")


async def test_a_deactivated_account_gets_no_email(
    auth: AuthService, user: User, mail: FakeEmail
) -> None:
    user.is_active = False
    await auth.send_password_reset_email(user.id, locale="en")
    assert mail.sent == []


async def test_the_change_notice_goes_to_the_owner(
    auth: AuthService, user: User, mail: FakeEmail
) -> None:
    await auth.send_password_changed_email(user.id, locale="ar")
    assert mail.sent[0]["to"] == user.email
    assert mail.sent[0]["category"] == "password_changed"
    assert 'dir="rtl"' in mail.sent[0]["html"]
