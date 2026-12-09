"""The Mailtrap adapter's request shape and error handling, against a mock transport."""

import json

import httpx
import pytest

from app.integrations.base import IntegrationNotConfiguredError
from app.integrations.email import (
    EmailDeliveryError,
    MailtrapClient,
    NotConfiguredEmailClient,
    build_email_client,
)


def _client(handler, *, inbox: str | None = None) -> MailtrapClient:
    return MailtrapClient(
        api_token="tok",
        from_address="no-reply@example.com",
        from_name="Nuvyra",
        sandbox_inbox_id=inbox,
        transport=httpx.MockTransport(handler),
    )


async def _send(client: MailtrapClient) -> str:
    return await client.send(
        to="a@example.com", subject="Hi", text="t", html="<p>t</p>", category="password_reset"
    )


async def test_sends_the_documented_body_with_a_bearer_token() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"success": True, "message_ids": ["m-1"]})

    assert await _send(_client(handler)) == "m-1"
    (request,) = seen
    assert str(request.url) == "https://send.api.mailtrap.io/api/send"
    assert request.headers["Authorization"] == "Bearer tok"
    assert json.loads(request.content) == {
        "from": {"email": "no-reply@example.com", "name": "Nuvyra"},
        "to": [{"email": "a@example.com"}],
        "subject": "Hi",
        "text": "t",
        "html": "<p>t</p>",
        "category": "password_reset",
    }


async def test_a_sandbox_inbox_sends_there_instead() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, json={"success": True, "message_ids": ["m-2"]})

    await _send(_client(handler, inbox="12345"))
    assert seen == ["https://sandbox.api.mailtrap.io/api/send/12345"]


@pytest.mark.parametrize("status", [400, 401, 403, 429, 500])
async def test_a_refusal_is_a_delivery_error(status: int) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={"success": False, "errors": ["nope"]})

    with pytest.raises(EmailDeliveryError):
        await _send(_client(handler))


async def test_an_unreachable_server_is_a_delivery_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    with pytest.raises(EmailDeliveryError):
        await _send(_client(handler))


async def test_without_credentials_it_says_so() -> None:
    client = build_email_client(
        api_token=None, from_address="x@example.com", from_name="N", sandbox_inbox_id=None
    )
    assert isinstance(client, NotConfiguredEmailClient)
    with pytest.raises(IntegrationNotConfiguredError):
        await client.send(to="a@example.com", subject="s", text="t", html="h", category="c")
