"""The Telnyx adapters (voice and WhatsApp) through the official SDK, with the
network replaced by `httpx.MockTransport`. No database, no account.

What is pinned here is what a request to Telnyx must look like (paths, bodies,
the headers that matter) and how a webhook is verified: an Ed25519 signature
over `"{timestamp}|{body}"`, signed here with a key made for the test.
"""

import base64
import json
import time
from typing import Any

import httpx
import pytest
from nacl.signing import SigningKey

from app.integrations import telnyx
from app.integrations.base import IntegrationNotConfiguredError
from app.integrations.telnyx import TelnyxWebhookSignatureError, verify_webhook
from app.integrations.voice.telnyx import (
    END_OF_CALL,
    CallEventKind,
    NotConfiguredVoiceGateway,
    TelnyxVoiceGateway,
    VoiceGatewayError,
    VoiceReply,
    build_voice_gateway,
    parse_event,
)
from app.integrations.whatsapp.client import (
    NotConfiguredWhatsAppClient,
    TelnyxWhatsAppClient,
    WhatsAppSendError,
    build_whatsapp_client,
)

API_KEY = "KEY_test"
CONTROL_ID = "v3:abc123"
SIGNING_KEY = SigningKey.generate()
PUBLIC_KEY = base64.b64encode(bytes(SIGNING_KEY.verify_key)).decode()


def signed_headers(body: bytes, *, key: SigningKey = SIGNING_KEY, at: int | None = None) -> dict:
    """What Telnyx sends with a webhook: the timestamp, and its signature."""
    timestamp = str(at if at is not None else int(time.time()))
    signature = key.sign(f"{timestamp}|{body.decode()}".encode()).signature
    return {
        "telnyx-timestamp": timestamp,
        "telnyx-signature-ed25519": base64.b64encode(signature).decode(),
    }


class Recorder:
    """Plays Telnyx: records every request and answers each path as told."""

    def __init__(self, answers: dict[str, httpx.Response] | None = None) -> None:
        self.requests: list[httpx.Request] = []
        self.answers = answers or {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        for suffix, response in self.answers.items():
            if request.url.path.endswith(suffix):
                return response
        return httpx.Response(200, json={"data": {"result": "ok"}})

    def bodies(self, suffix: str) -> list[dict[str, Any]]:
        return [json.loads(r.content) for r in self.requests if r.url.path.endswith(suffix)]

    @property
    def paths(self) -> list[str]:
        return [r.url.path for r in self.requests]


def voice(recorder: Recorder, **settings: Any) -> TelnyxVoiceGateway:
    client = telnyx.build_client(api_key=API_KEY, transport=httpx.MockTransport(recorder))
    return TelnyxVoiceGateway(client=client, connection_id="app-1", **settings)


def whatsapp(recorder: Recorder) -> TelnyxWhatsAppClient:
    client = telnyx.build_client(api_key=API_KEY, transport=httpx.MockTransport(recorder))
    return TelnyxWhatsAppClient(client=client, from_number="+966500000001")


# --- webhook verification ---------------------------------------------------------


def test_a_signed_webhook_is_read():
    body = json.dumps({"data": {"event_type": "call.answered", "id": "e-1"}}).encode()
    assert verify_webhook(body, signed_headers(body), public_key=PUBLIC_KEY)["data"]["id"] == "e-1"


@pytest.mark.parametrize(
    "tamper",
    [
        pytest.param(lambda body, headers: (body + b" ", headers), id="body changed"),
        pytest.param(
            lambda body, headers: (body, signed_headers(body, key=SigningKey.generate())),
            id="someone else's key",
        ),
        pytest.param(
            lambda body, headers: (body, signed_headers(body, at=int(time.time()) - 600)),
            id="replayed ten minutes later",
        ),
        pytest.param(lambda body, headers: (body, {}), id="unsigned"),
    ],
)
def test_a_webhook_telnyx_did_not_sign_is_refused(tamper):
    body = json.dumps({"data": {"event_type": "call.initiated"}}).encode()
    body, headers = tamper(body, signed_headers(body))
    with pytest.raises(TelnyxWebhookSignatureError):
        verify_webhook(body, headers, public_key=PUBLIC_KEY)


def test_without_a_public_key_no_webhook_is_trusted():
    body = b"{}"
    with pytest.raises(IntegrationNotConfiguredError):
        verify_webhook(body, signed_headers(body), public_key=None)


# --- events ------------------------------------------------------------------------


def _event(event_type: str, **payload: Any) -> dict:
    return {
        "data": {
            "event_type": event_type,
            "id": "evt-1",
            "payload": {"call_control_id": CONTROL_ID, **payload},
        }
    }


def test_an_incoming_call_names_who_is_calling_whom():
    event = parse_event(
        _event("call.initiated", direction="incoming", to="+966800111222", **{"from": "+9665"})
    )
    assert event.kind is CallEventKind.INITIATED
    assert (event.direction, event.caller, event.recipient) == (
        "incoming",
        "+9665",
        "+966800111222",
    )
    assert (event.event_id, event.call_control_id) == ("evt-1", CONTROL_ID)


def test_only_a_final_transcript_is_the_caller_s_turn():
    final = parse_event(
        _event(
            "call.transcription",
            transcription_data={"transcript": " أبي موعد ", "is_final": True, "confidence": 0.9},
        )
    )
    assert (final.kind, final.text, final.confidence) == (CallEventKind.SPEECH, "أبي موعد", 0.9)
    interim = parse_event(
        _event("call.transcription", transcription_data={"transcript": "أبي", "is_final": False})
    )
    assert interim.kind is CallEventKind.OTHER


@pytest.mark.parametrize(
    ("status", "digits", "kind", "keys"),
    [
        ("valid", "1", CallEventKind.KEYS, "1"),
        ("valid", "4821#", CallEventKind.KEYS, "4821"),
        # Only what a keypad sends: not Arabic-Indic digits.
        ("valid", "١٢", CallEventKind.OTHER, ""),
        ("timeout", "", CallEventKind.KEYS_TIMED_OUT, ""),
        # Stopped because Sara is answering, or the caller hung up.
        ("cancelled", "", CallEventKind.OTHER, ""),
        ("call_hangup", "", CallEventKind.OTHER, ""),
    ],
)
def test_keys_come_from_a_finished_gather(status, digits, kind, keys):
    event = parse_event(_event("call.gather.ended", status=status, digits=digits))
    assert (event.kind, event.digits) == (kind, keys)


def test_sara_s_last_words_ending_hang_up_the_call():
    marked = base64.b64encode(END_OF_CALL.encode()).decode()
    assert parse_event(_event("call.playback.ended", client_state=marked)).ends_call
    assert parse_event(_event("call.speak.ended", client_state=marked)).ends_call
    assert not parse_event(_event("call.playback.ended")).ends_call


def test_a_hangup_carries_its_cause():
    event = parse_event(_event("call.hangup", hangup_cause="normal_clearing"))
    assert (event.kind, event.hangup_cause) == (CallEventKind.HANGUP, "normal_clearing")


def test_anything_else_is_ignored():
    assert parse_event({"data": "nonsense"}).kind is CallEventKind.OTHER
    assert parse_event(_event("call.bridged")).kind is CallEventKind.OTHER


# --- call control ------------------------------------------------------------------


async def test_answering_sends_later_events_to_the_call_s_own_url():
    recorder = Recorder()
    await voice(recorder).answer(CONTROL_ID, webhook_url="https://api/calls/t", command_id="c-1")
    [request] = recorder.requests
    assert request.url.path == f"/v2/calls/{CONTROL_ID}/actions/answer"
    assert request.headers["authorization"] == f"Bearer {API_KEY}"
    assert json.loads(request.content) == {
        "webhook_url": "https://api/calls/t",
        "command_id": "c-1",
    }


@pytest.mark.parametrize(
    ("engine", "config"),
    [
        ("Google", {"transcription_engine": "Google", "language": "ar", "interim_results": False}),
        (
            "Humain",
            {
                "transcription_engine": "Humain",
                "language": "ar",
                "transcription_model": "humain/realtime",
            },
        ),
    ],
)
async def test_transcription_listens_to_the_caller_only(engine, config):
    recorder = Recorder()
    await voice(recorder, transcription_engine=engine).listen(
        CONTROL_ID, locale="ar", command_id="c-2"
    )
    [body] = recorder.bodies("/actions/transcription_start")
    assert body == {
        "transcription_engine": engine,
        "transcription_engine_config": config,
        "transcription_tracks": "inbound",
        "command_id": "c-2",
    }


async def test_sara_s_own_voice_plays_while_the_keypad_listens():
    recorder = Recorder()
    reply = VoiceReply("حياكم الله", "ar", audio_url="https://api/audio/k.wav")
    await voice(recorder).say(CONTROL_ID, reply, command_id="c-3")
    # The open gather is stopped first: the caller may be interrupting her.
    assert [p.rsplit("/", 1)[1] for p in recorder.paths] == ["gather_stop", "gather_using_audio"]
    [body] = recorder.bodies("/actions/gather_using_audio")
    assert body["audio_url"] == "https://api/audio/k.wav"
    assert (body["minimum_digits"], body["maximum_digits"]) == (1, 1)
    # Never read twice while the caller answers in words.
    assert body["maximum_tries"] == 1
    assert body["command_id"] == "c-3"


async def test_without_her_clip_telnyx_s_saudi_voice_reads_the_text():
    recorder = Recorder()
    await voice(recorder).say(CONTROL_ID, VoiceReply("اكتبوا الرمز", "ar", keys=4), command_id="c")
    [body] = recorder.bodies("/actions/gather_using_speak")
    assert (body["payload"], body["voice"]) == ("اكتبوا الرمز", "Humain.sara-ar")
    # A code: four keys, with time between them to read the WhatsApp message.
    assert body["maximum_digits"] == 4
    assert body["inter_digit_timeout_millis"] >= 3000


async def test_a_last_reply_is_marked_to_hang_up_once_said():
    recorder = Recorder()
    await voice(recorder).say(
        CONTROL_ID,
        VoiceReply("في أمان الله", "ar", listen=False, audio_url="https://a/b.wav"),
        command_id="c",
    )
    [body] = recorder.bodies("/actions/playback_start")
    assert base64.b64decode(body["client_state"]).decode() == END_OF_CALL
    assert not recorder.bodies("/actions/gather_using_audio")

    recorder = Recorder()
    await voice(recorder).say(CONTROL_ID, VoiceReply("Goodbye", "en", listen=False), command_id="c")
    [body] = recorder.bodies("/actions/speak")
    assert body["voice"] == "Humain.sara-en"
    assert base64.b64decode(body["client_state"]).decode() == END_OF_CALL


async def test_no_open_gather_to_stop_is_not_a_failure():
    recorder = Recorder({"/gather_stop": httpx.Response(422, json={"errors": [{"code": "90018"}]})})
    await voice(recorder).say(CONTROL_ID, VoiceReply("نعم", "ar"), command_id="c")
    assert recorder.bodies("/actions/gather_using_speak")


async def test_a_refused_command_is_a_gateway_error():
    recorder = Recorder({"/hangup": httpx.Response(422, json={"errors": [{"code": "90018"}]})})
    with pytest.raises(VoiceGatewayError):
        await voice(recorder).hangup(CONTROL_ID, command_id="c")


async def test_a_reminder_is_dialled_through_the_call_control_app():
    recorder = Recorder(
        {"/v2/calls": httpx.Response(200, json={"data": {"call_control_id": "v3:out"}})}
    )
    placed = await voice(recorder).place_call(
        to="+966500000777", caller_id="+966800111222", webhook_url="https://api/calls/t"
    )
    assert placed == "v3:out"
    [body] = recorder.bodies("/v2/calls")
    assert body["connection_id"] == "app-1"
    assert (body["to"], body["from"], body["webhook_url"]) == (
        "+966500000777",
        "+966800111222",
        "https://api/calls/t",
    )


@pytest.mark.parametrize(
    ("answer", "may_have_rung"),
    [
        pytest.param(httpx.Response(422, json={"errors": []}), False, id="refused"),
        pytest.param(httpx.Response(503, json={"errors": []}), True, id="telnyx failing"),
    ],
)
async def test_a_failed_dial_says_whether_the_phone_may_be_ringing(answer, may_have_rung):
    recorder = Recorder({"/v2/calls": answer})
    with pytest.raises(VoiceGatewayError) as raised:
        await voice(recorder).place_call(to="+9665", caller_id="+9668", webhook_url="https://x")
    assert raised.value.may_have_placed is may_have_rung
    # Never retried by the SDK: a second request could ring a second time.
    assert len(recorder.requests) == 1


@pytest.mark.parametrize(
    ("error", "may_have_rung"),
    [
        pytest.param(httpx.ConnectError("refused"), False, id="never connected"),
        pytest.param(httpx.ReadTimeout("slow"), True, id="sent, no answer"),
    ],
)
async def test_a_dial_lost_on_the_network(error, may_have_rung):
    def fail(request: httpx.Request) -> httpx.Response:
        raise error

    client = telnyx.build_client(api_key=API_KEY, transport=httpx.MockTransport(fail))
    gateway = TelnyxVoiceGateway(client=client, connection_id="app-1")
    with pytest.raises(VoiceGatewayError) as raised:
        await gateway.place_call(to="+9665", caller_id="+9668", webhook_url="https://x")
    assert raised.value.may_have_placed is may_have_rung


async def test_without_credentials_no_command_is_sent():
    gateway = build_voice_gateway(api_key=None, connection_id=None)
    assert isinstance(gateway, NotConfiguredVoiceGateway)
    with pytest.raises(IntegrationNotConfiguredError):
        await gateway.answer(CONTROL_ID, webhook_url="https://x", command_id="c")


# --- WhatsApp ----------------------------------------------------------------------


async def test_a_template_goes_from_the_business_number_with_its_variables_in_order():
    recorder = Recorder({"/messages/whatsapp": httpx.Response(200, json={"data": {"id": "msg-1"}})})
    message_id = await whatsapp(recorder).send_template_message(
        to_phone="+966500000777",
        template_name="booking_confirmed",
        params={"b_time": "10:00", "a_name": "سارة"},
        language="ar",
        idempotency_key="notification-1-1",
    )
    assert message_id == "msg-1"
    [request] = recorder.requests
    assert request.url.path == "/v2/messages/whatsapp"
    assert request.headers["idempotency-key"] == "notification-1-1"
    body = json.loads(request.content)
    assert (body["from"], body["to"], body["type"]) == (
        "+966500000001",
        "+966500000777",
        "WHATSAPP",
    )
    template = body["whatsapp_message"]["template"]
    assert template["name"] == "booking_confirmed"
    assert template["language"] == {"code": "ar"}
    assert [p["text"] for p in template["components"][0]["parameters"]] == ["سارة", "10:00"]


async def test_a_refused_message_is_an_error_and_names_no_recipient(caplog):
    detail = {
        "errors": [{"code": "131026", "title": "Not a WhatsApp user", "detail": "+966500000777"}]
    }
    recorder = Recorder({"/messages/whatsapp": httpx.Response(400, json=detail)})
    with pytest.raises(WhatsAppSendError):
        await whatsapp(recorder).send_template_message(
            to_phone="+966500000777", template_name="t", params={}
        )
    [record] = [r for r in caplog.records if r.message == "whatsapp_send_refused"]
    assert "131026" in record.errors
    assert "+966500000777" not in str(record.__dict__)


def test_without_a_sending_number_whatsapp_is_off():
    assert isinstance(
        build_whatsapp_client(api_key=API_KEY, from_number=None), NotConfiguredWhatsAppClient
    )
