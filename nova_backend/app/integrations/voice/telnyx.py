"""Telnyx Call Control adapter: the phone line Sara answers (ADR-0025).

Infrastructure only: Telnyx's webhook events and its Call Control commands,
through the official SDK. It knows nothing about bookings or agents.
`modules/call_center` decides what Sara says; this file says it in Telnyx's
words, and swapping carriers means another class satisfying `VoiceGateway`.

How Telnyx runs a call. It is event-driven: Telnyx POSTs an event to a webhook,
answers 200 at once, and the call moves on only when Nuvyra sends a command.

- **Inbound.** The number's Call Control Application POSTs `call.initiated` to
  its webhook URL, which is the line's signed `answer_url`. Nuvyra `answer`s
  with `webhook_url` set to the call's own signed URL, so every later event of
  the call goes there.
- **Outbound** (reminders): `dial` with the same per-call `webhook_url`.
- **`call.answered`**: transcription starts on the caller's side of the call
  (`start_transcription`, `transcription_tracks: inbound`), and Sara speaks.
- **Sara speaks and the keypad listens at once**: `gather_using_audio` plays
  her own voice (a WAV we host, `speech.py`) and collects keys; without the
  clip, `gather_using_speak` has Telnyx read the text in its own voice
  (`TELNYX_VOICE_AR`, `Humain.sara-ar` by default). A last reply is played
  without a gather, marked in `client_state`, and the call is hung up when
  `call.playback.ended` or `call.speak.ended` comes back with that mark.
- **The caller's turn** is either a final `call.transcription` (words, with a
  `confidence`) or `call.gather.ended` with `status: valid` (keys). Before
  Sara answers, the open gather is stopped, which also stops her if she is
  still talking: the caller may interrupt her.
- **`call.hangup`** ends the call, with Telnyx's `hangup_cause`.

Every command carries a `command_id` derived from the event it answers, so a
webhook Telnyx delivers twice cannot make Sara say a thing twice.
"""

import base64
import contextlib
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol

import httpx

from app.core.exceptions import DomainError
from app.integrations import telnyx
from app.integrations.base import IntegrationNotConfiguredError

logger = logging.getLogger(__name__)


class VoiceGatewayError(DomainError):
    """Telnyx refused a command or could not be reached. Its own message is logged.

    `may_have_placed` is True when a dial reached Telnyx and the answer was
    lost (a read timeout, a 5xx): the phone may be ringing, so trying again
    could ring it twice. It is False only when the call certainly was not
    placed: no connection was made, or Telnyx refused it with a 4xx.
    """

    status_code = 502
    code = "voice_gateway_error"

    def __init__(
        self,
        message: str = "The phone provider refused the request.",
        may_have_placed: bool = False,
    ) -> None:
        super().__init__(message)
        self.may_have_placed = may_have_placed
        self.retryable = not may_have_placed


@dataclass(frozen=True)
class VoiceReply:
    """One thing Sara says, then, with `listen`, the caller's turn.

    Without `listen` the call is hung up once she has spoken. With `audio_url`
    (her own voice, `speech.py`) the clip is played; without it, Telnyx's
    text-to-speech reads `say`. `keys` is how many keys the keypad collects:
    1, or a whole verification code.
    """

    say: str
    locale: str
    listen: bool = True
    audio_url: str | None = None
    keys: int = 1


class CallEventKind(StrEnum):
    INITIATED = "initiated"
    ANSWERED = "answered"
    #: The caller said something (a final transcript).
    SPEECH = "speech"
    #: The caller pressed keys.
    KEYS = "keys"
    #: The keypad stopped listening with nothing pressed.
    KEYS_TIMED_OUT = "keys_timed_out"
    #: Sara finished speaking.
    SPOKEN = "spoken"
    HANGUP = "hangup"
    #: An event Sara does not act on.
    OTHER = "other"


@dataclass(frozen=True)
class CallEvent:
    """One Telnyx webhook, reduced to what Sara acts on. Pure data, already verified."""

    kind: CallEventKind
    #: Telnyx's id for this delivery's event, the same on a retry.
    event_id: str | None
    call_control_id: str | None
    direction: str | None = None
    caller: str | None = None
    recipient: str | None = None
    text: str = ""
    digits: str = ""
    confidence: float | None = None
    #: Sara's last words have been said: hang up.
    ends_call: bool = False
    hangup_cause: str | None = None


class VoiceGateway(Protocol):
    """Operations Nuvyra needs from the phone provider."""

    def parse_event(self, body: Mapping[str, Any]) -> CallEvent: ...

    async def answer(self, call_control_id: str, *, webhook_url: str, command_id: str) -> None:
        """Picks up an inbound call; its later events go to `webhook_url`."""
        ...

    async def listen(self, call_control_id: str, *, locale: str, command_id: str) -> None:
        """Starts transcribing what the caller says."""
        ...

    async def say(self, call_control_id: str, reply: VoiceReply, *, command_id: str) -> None:
        """Says `reply`, then listens for keys, or hangs up after it."""
        ...

    async def await_keys(self, call_control_id: str, *, keys: int, command_id: str) -> None:
        """Listens for keys again, saying nothing, after the keypad timed out."""
        ...

    async def hangup(self, call_control_id: str, *, command_id: str) -> None: ...

    async def place_call(self, *, to: str, caller_id: str, webhook_url: str) -> str:
        """Dials `to` from `caller_id`. Returns Telnyx's `call_control_id`."""
        ...


#: `client_state` on Sara's last words: their `*.ended` event hangs up.
END_OF_CALL = "nuvyra:end"
_END_STATE = base64.b64encode(END_OF_CALL.encode()).decode()
#: What a phone's keypad can send. `#` ends a code early.
_KEYS = frozenset("0123456789*#")
_VALID_DIGITS = "0123456789*"
#: Between two keys of a code, read from a WhatsApp message.
_CODE_KEY_GAP_MS = 5000
#: After Sara stops talking, the keypad listens this long. It is re-armed
#: (`await_keys`) when it times out, so a key is always heard.
_KEYPAD_WAIT_MS = 60000
#: How long a reminder rings before it counts as unanswered.
_RING_SECONDS = 30
#: Telnyx's limit on text to speak.
_SPEAK_LIMIT = 3000

#: Telnyx's speech-to-text engines Sara can use, and their settings.
_TRANSCRIPTION_MODELS = {
    "Humain": "humain/realtime",
    "Telnyx": "openai/whisper-large-v3-turbo",
}

#: Errors raised before the request reached Telnyx: no call can have been placed.
_NEVER_SENT = (
    httpx.ConnectError,
    httpx.ConnectTimeout,
    httpx.PoolTimeout,
    httpx.UnsupportedProtocol,
)


def _text(value: Any) -> str | None:
    return str(value) if value not in (None, "") else None


def _decode_state(value: Any) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return base64.b64decode(value, validate=True).decode()
    except (ValueError, UnicodeDecodeError):
        return None


def parse_event(body: Mapping[str, Any]) -> CallEvent:
    """A verified webhook body (`integrations.telnyx.verify_webhook`) as a `CallEvent`."""
    data = body.get("data")
    if not isinstance(data, Mapping):
        return CallEvent(CallEventKind.OTHER, None, None)
    payload = data.get("payload")
    if not isinstance(payload, Mapping):
        payload = {}
    event_type = data.get("event_type")
    base: dict[str, Any] = {
        "event_id": _text(data.get("id")),
        "call_control_id": _text(payload.get("call_control_id")),
    }

    if event_type in ("call.initiated", "call.answered", "call.hangup"):
        kind = {
            "call.initiated": CallEventKind.INITIATED,
            "call.answered": CallEventKind.ANSWERED,
            "call.hangup": CallEventKind.HANGUP,
        }[event_type]
        return CallEvent(
            kind,
            **base,
            direction=_text(payload.get("direction")),
            caller=_text(payload.get("from")),
            recipient=_text(payload.get("to")),
            hangup_cause=_text(payload.get("hangup_cause")),
        )

    if event_type == "call.transcription":
        heard = payload.get("transcription_data")
        if not isinstance(heard, Mapping) or heard.get("is_final") is False:
            # An interim result: the caller is still talking.
            return CallEvent(CallEventKind.OTHER, **base)
        confidence = heard.get("confidence")
        try:
            score = float(confidence) if confidence is not None else None
        except (TypeError, ValueError):
            score = None
        return CallEvent(
            CallEventKind.SPEECH,
            **base,
            text=str(heard.get("transcript") or "").strip(),
            confidence=score,
        )

    if event_type == "call.gather.ended":
        status = payload.get("status")
        # Keys only: anything else is not something a phone sends. Not
        # `str.isdigit`, which also passes Arabic-Indic digits and "²".
        digits = "".join(c for c in str(payload.get("digits") or "") if c in _KEYS).rstrip("#")
        if status in ("valid", "invalid") and digits:
            return CallEvent(CallEventKind.KEYS, **base, digits=digits)
        if status == "timeout":
            return CallEvent(CallEventKind.KEYS_TIMED_OUT, **base)
        # Cancelled (Sara is answering) or hung up.
        return CallEvent(CallEventKind.OTHER, **base)

    if event_type in ("call.playback.ended", "call.speak.ended"):
        ends = _decode_state(payload.get("client_state")) == END_OF_CALL
        return CallEvent(CallEventKind.SPOKEN, **base, ends_call=ends)

    return CallEvent(CallEventKind.OTHER, **base)


class TelnyxVoiceFormat:
    """Telnyx's event shapes. Pure: no network, no credentials."""

    def parse_event(self, body: Mapping[str, Any]) -> CallEvent:
        return parse_event(body)


class NotConfiguredVoiceGateway(TelnyxVoiceFormat):
    """Reads events, which needs no credentials, but sends no command."""

    async def answer(self, call_control_id: str, *, webhook_url: str, command_id: str) -> None:
        raise IntegrationNotConfiguredError("Telnyx Call Control")

    async def listen(self, call_control_id: str, *, locale: str, command_id: str) -> None:
        raise IntegrationNotConfiguredError("Telnyx Call Control")

    async def say(self, call_control_id: str, reply: VoiceReply, *, command_id: str) -> None:
        raise IntegrationNotConfiguredError("Telnyx Call Control")

    async def await_keys(self, call_control_id: str, *, keys: int, command_id: str) -> None:
        raise IntegrationNotConfiguredError("Telnyx Call Control")

    async def hangup(self, call_control_id: str, *, command_id: str) -> None:
        raise IntegrationNotConfiguredError("Telnyx Call Control")

    async def place_call(self, *, to: str, caller_id: str, webhook_url: str) -> str:
        raise IntegrationNotConfiguredError("Telnyx Call Control")


class TelnyxVoiceGateway(TelnyxVoiceFormat):
    """Live adapter: Telnyx Call Control commands through the SDK."""

    def __init__(
        self,
        *,
        client: Any,
        connection_id: str | None,
        transcription_engine: str = "Google",
        voice_ar: str = "Humain.sara-ar",
        voice_en: str = "Humain.sara-en",
    ) -> None:
        self.client = client
        #: The Call Control Application reminders are dialled through.
        self.connection_id = connection_id
        self.transcription_engine = transcription_engine
        self.voices = {"ar": voice_ar, "en": voice_en}

    @property
    def _actions(self) -> Any:
        return self.client.calls.actions

    async def _command(self, name: str, call_control_id: str, **params: Any) -> None:
        """One Call Control command. A refusal or a network failure is a
        `VoiceGatewayError`; the event handler logs it and the call goes on."""
        from telnyx import APIConnectionError, APIStatusError

        try:
            await getattr(self._actions, name)(call_control_id, **params)
        except APIStatusError as exc:
            logger.warning(
                "telnyx_command_refused",
                extra={
                    "command": name,
                    "status": exc.status_code,
                    "errors": telnyx.error_summary(exc),
                },
            )
            raise VoiceGatewayError() from exc
        except (APIConnectionError, httpx.HTTPError) as exc:
            logger.warning("telnyx_unreachable", extra={"command": name, "error": repr(exc)})
            raise VoiceGatewayError("The phone provider could not be reached.") from exc

    async def answer(self, call_control_id: str, *, webhook_url: str, command_id: str) -> None:
        await self._command(
            "answer", call_control_id, webhook_url=webhook_url, command_id=command_id
        )

    async def listen(self, call_control_id: str, *, locale: str, command_id: str) -> None:
        language = "en" if locale.startswith("en") else "ar"
        config: dict[str, Any] = {
            "transcription_engine": self.transcription_engine,
            "language": language,
        }
        if self.transcription_engine == "Google":
            # Final results only: each one is a caller's turn.
            config["interim_results"] = False
        model = _TRANSCRIPTION_MODELS.get(self.transcription_engine)
        if model is not None:
            config["transcription_model"] = model
        await self._command(
            "start_transcription",
            call_control_id,
            transcription_engine=self.transcription_engine,
            transcription_engine_config=config,
            # The caller's side only: Sara's own words are not a turn.
            transcription_tracks="inbound",
            command_id=command_id,
        )

    def _keypad(self, keys: int) -> dict[str, Any]:
        code = keys > 1
        return {
            "minimum_digits": 1,
            "maximum_digits": keys,
            "valid_digits": _VALID_DIGITS,
            "terminating_digit": "#",
            # One key ends the gather at once; a code allows time to read it.
            "inter_digit_timeout_millis": _CODE_KEY_GAP_MS if code else 1000,
        }

    async def _stop_listening_for_keys(self, call_control_id: str) -> None:
        """Stops the open gather, and with it any prompt still playing.

        There may be none (it timed out, or this is the first reply): a
        refusal here is expected and ignored.
        """
        with contextlib.suppress(VoiceGatewayError):
            await self._command("stop_gather", call_control_id)

    async def say(self, call_control_id: str, reply: VoiceReply, *, command_id: str) -> None:
        await self._stop_listening_for_keys(call_control_id)
        text = reply.say[:_SPEAK_LIMIT]
        voice = self.voices.get(reply.locale[:2], self.voices["ar"])
        if reply.listen:
            keypad = {
                **self._keypad(reply.keys),
                # Once only: a caller who answers in words is not read the
                # same sentence again while they talk.
                "maximum_tries": 1,
                "timeout_millis": _KEYPAD_WAIT_MS,
                "command_id": command_id,
            }
            if reply.audio_url is not None:
                await self._command(
                    "gather_using_audio", call_control_id, audio_url=reply.audio_url, **keypad
                )
            else:
                await self._command(
                    "gather_using_speak", call_control_id, payload=text, voice=voice, **keypad
                )
            return
        if reply.audio_url is not None:
            await self._command(
                "start_playback",
                call_control_id,
                audio_url=reply.audio_url,
                client_state=_END_STATE,
                command_id=command_id,
            )
        else:
            await self._command(
                "speak",
                call_control_id,
                payload=text,
                voice=voice,
                client_state=_END_STATE,
                command_id=command_id,
            )

    async def await_keys(self, call_control_id: str, *, keys: int, command_id: str) -> None:
        await self._command(
            "gather",
            call_control_id,
            **self._keypad(keys),
            initial_timeout_millis=_KEYPAD_WAIT_MS,
            command_id=command_id,
        )

    async def hangup(self, call_control_id: str, *, command_id: str) -> None:
        await self._command("hangup", call_control_id, command_id=command_id)

    async def place_call(self, *, to: str, caller_id: str, webhook_url: str) -> str:
        """`POST /calls`. Never retried (`max_retries=0`): a retry after a
        timeout could ring twice.

        Raises `VoiceGatewayError`, whose `may_have_placed` tells a caller
        whether trying again later is safe.
        """
        from telnyx import APIConnectionError, APIStatusError

        if not self.connection_id:
            raise IntegrationNotConfiguredError("Telnyx Call Control (TELNYX_CALL_CONTROL_APP_ID)")
        try:
            response = await self.client.calls.dial(
                connection_id=self.connection_id,
                to=to,
                from_=caller_id,
                webhook_url=webhook_url,
                timeout_secs=_RING_SECONDS,
            )
        except APIStatusError as exc:
            logger.error(
                "telnyx_dial_refused",
                extra={"status": exc.status_code, "errors": telnyx.error_summary(exc)},
            )
            raise VoiceGatewayError(
                "The phone provider could not place the call.",
                may_have_placed=exc.status_code >= 500,
            ) from exc
        except (APIConnectionError, httpx.HTTPError) as exc:
            logger.warning("telnyx_dial_unreachable", extra={"error": repr(exc)})
            # Only a request that never left can be sent again without a doubt.
            cause = exc.__cause__ if isinstance(exc, APIConnectionError) else exc
            raise VoiceGatewayError(
                "The phone provider could not be reached.",
                may_have_placed=not isinstance(cause, _NEVER_SENT),
            ) from exc
        call_control_id = getattr(getattr(response, "data", None), "call_control_id", None)
        if not call_control_id:
            raise VoiceGatewayError(
                "The phone provider accepted the call but returned no id.", may_have_placed=True
            )
        return str(call_control_id)


def build_voice_gateway(
    *,
    api_key: str | None,
    connection_id: str | None,
    transcription_engine: str = "Google",
    voice_ar: str = "Humain.sara-ar",
    voice_en: str = "Humain.sara-en",
) -> VoiceGateway:
    """Picks the live adapter or the placeholder, based on configuration."""
    if not api_key:
        return NotConfiguredVoiceGateway()
    return TelnyxVoiceGateway(
        client=telnyx.shared_client(api_key, None),
        connection_id=connection_id,
        transcription_engine=transcription_engine,
        voice_ar=voice_ar,
        voice_en=voice_en,
    )


__all__ = [
    "END_OF_CALL",
    "CallEvent",
    "CallEventKind",
    "NotConfiguredVoiceGateway",
    "TelnyxVoiceGateway",
    "VoiceGateway",
    "VoiceGatewayError",
    "VoiceReply",
    "build_voice_gateway",
    "parse_event",
]
