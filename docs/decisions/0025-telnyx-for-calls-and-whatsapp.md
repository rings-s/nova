# 0025 — Telnyx Carries Sara's Calls and Every WhatsApp Message

## Status

Accepted — 2026-12-09. Supersedes ADR-0017's choice of **Unifonic Voice** as the carrier (its
decision 1 and the "Unifonic's webhooks" parts of decisions 2 and 5). Everything else in ADR-0017
stands: Nuvyra owns Sara, the keypad decides and never the model, caller ID only finds the
customer, reminders need voice consent. Replaces the unnamed "approved BSP" WhatsApp adapter.
Threat model: docs/14 TM-21.

## Context

ADR-0017 put Sara on Unifonic Voice. Unifonic's API reference sits behind a login, so the field
names in `integrations/voice/unifonic.py` were taken from public guides and never checked: what
the inbound request carries, the recognised-speech field, the outbound endpoint, whether `play`
takes an audio URL (which Sara's own voice needs), and how long Unifonic waits for a reply.
Unifonic also sends nothing on a hang-up and signs nothing, so the only proof that a webhook came
from Unifonic was the secret URL.

WhatsApp went through `WhatsAppCloudClient`, written to Meta's Cloud API shape for "an approved
BSP" that was never chosen (`WHATSAPP_BSP_*`).

Telnyx offers both, with a public, versioned API and an official Python SDK generated from its
OpenAPI spec: Call Control for voice (Saudi numbers, real-time transcription with Arabic engines,
playback from a URL) and a WhatsApp Business API on the same account.

## Decision

1. **One provider, one SDK.** `telnyx[webhooks]` (`app/integrations/telnyx.py`), with
   `max_retries=0`: the adapters decide what may be retried, because a dial retried after a
   timeout can ring a customer twice. One client per process. Settings: `TELNYX_API_KEY`,
   `TELNYX_PUBLIC_KEY`. Unifonic is removed: no adapter, no settings, no fallback.

2. **Every webhook is verified before it is read.** Telnyx signs each one with Ed25519 over
   `"{telnyx-timestamp}|{raw body}"`; the SDK's `webhooks.unwrap` checks it against the account's
   public key and refuses a timestamp more than five minutes off. No key configured: every
   webhook is refused (503). A bad signature: 422 `invalid_webhook_signature`.

3. **The signed URLs stay.** The signature proves Telnyx sent an event; it does not say which
   tenant it is for. Each line's number is assigned to its own Call Control Application, whose
   webhook URL is the line's HMAC-signed `answer_url`, with the tenant in the path. Answering a
   call (`answer`) and dialling one (`dial`) set `webhook_url` to the call's own purpose-token
   URL, so every later event of the call arrives there. No `bypass_tenant_scope` is needed to
   find the tenant. A valid link under another tenant's path still answers 404.

4. **Event-driven calls.** Telnyx sends events and answers nothing, so a call is no longer a loop
   of webhook replies:
   - `call.initiated` (incoming) → the call is saved and answered.
   - `call.answered` → `start_transcription` on the caller's side only, and Sara's first words.
   - Sara speaks with `gather_using_audio` (her Qwen3-TTS clip, a WAV the API hosts) or, when
     the clip is not ready in time or the reply is English, `gather_using_speak` with Telnyx's
     `Humain.sara-ar` / `Humain.sara-en` voices. The gather collects 1 key, or the 4 of a
     verification code while one is awaited, and plays once (`maximum_tries: 1`).
   - A caller's turn is a final `call.transcription` or a `call.gather.ended` with keys. Before
     she answers, the open gather is stopped, which also lets the caller interrupt her.
   - A keypad that times out is re-armed silently, so a key pressed later is heard.
   - Last words are played without a gather, marked in `client_state`; their `*.ended` event
     hangs up.
   - `call.hangup` ends the call at once. A reminder hung up before any key is `no_answer`.
     `end_abandoned_calls` stays as the net for a lost hang-up event.

5. **Answer at once, think afterwards.** A call event is answered 200 immediately and handled
   after the response (`BackgroundTasks`), on a session of its own (`get_voice_sessions`).
   Telnyx's webhook timeout never meets the model's seconds, and a retried delivery is not run
   twice: the call row remembers the last event it answered, and every command carries a
   `command_id` derived from the event, which Telnyx deduplicates.

6. **One turn at a time.** Transcription is continuous, so a second sentence can arrive while
   the model is answering the first. `voice_calls.thinking_since` (migration `6a7b8c9d0e1f`)
   marks the turn in progress for up to 30 s; speech meanwhile is dropped (counted as
   `nova_voice_speech_while_thinking_total`), and the caller hears the answer to the first.

7. **WhatsApp through Telnyx** (`POST /messages/whatsapp`, `TelnyxWhatsAppClient`): the same
   `WhatsAppClient` protocol, templates only, from `TELNYX_WHATSAPP_NUMBER`. A notification's
   send carries `Idempotency-Key: notification-{id}-{attempt}`, so a worker that sent and died
   before committing does not send twice, while a recorded failure retries under a fresh key.
   Logs carry Telnyx's error codes and titles, never the error detail, which can quote the
   recipient's number.

## Consequences

- **One account to provision** (Mission Control): the API and public keys, a WhatsApp Business
  Account on the sending number with every template approved by Meta, and per line a Call
  Control Application whose webhook URL is the line's `answer_url`. Reminders also need
  `TELNYX_CALL_CONTROL_APP_ID` and `VOICE_PUBLIC_BASE_URL`. Steps: `nova_backend/README.md`,
  "Telnyx".
- **Sara's own voice is unchanged**: the compose `tts` service (ADR-0018) still makes her Saudi
  Qwen3-TTS clips, cached in Redis and served at `/webhooks/voice/audio/{key}.wav`, which Telnyx
  now fetches. The public origin must be reachable by Telnyx over HTTPS.
- **Speech recognition moved to Telnyx**: `TELNYX_TRANSCRIPTION_ENGINE` is `Google` (final
  results only), `Humain` (a Saudi engine for Gulf Arabic) or `Telnyx` (Whisper). Confidence is
  0 to 1, so `VOICE_MIN_SPEECH_CONFIDENCE` (0.3) means what it says now.
- **Not yet run against a live Telnyx account.** The command and event fields come from the
  SDK's generated types (4.193), and the adapters are tested against them with a mocked
  transport. To check on a live account before go-live: Arabic recognition quality per engine on
  real Saudi calls, whether `stop_gather` with no gather open answers an error (it is ignored
  either way), the keypad wait (`timeout_millis`, `initial_timeout_millis`, 60 s), and the Call
  Control Application's webhook timeout.
- **An AUTHENTICATION-category WhatsApp template** (Meta's one-time-code type) also needs its
  copy-code button parameter, which `template_message` does not send. The verification-code
  templates (`phone_verification`, `call_verification_code`) should be approved as UTILITY, or
  the adapter extended.
- **Delivery receipts are not read yet.** Telnyx reports `message.sent` and `message.finalized`
  by webhook; `NotificationRecord` stays SENT until a receiver for them is added.
