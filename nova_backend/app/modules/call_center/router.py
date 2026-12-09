"""call_center · DELIVERY layer — Telnyx's call events, the call log, the lines.

The webhooks are public: Telnyx sends no Authorization header. Every event is
checked twice before anything in it is read: Telnyx's Ed25519 signature
(`integrations/telnyx.py`, `TELNYX_PUBLIC_KEY`) proves Telnyx sent it, and the
signed URL (`CallCenterService`) proves which tenant and call it is for. The
connection is scoped to that tenant before anything is read. They are the
voice channel's equivalent of `POST /webhooks/moyasar`.

Telnyx waits for every webhook's answer, and a caller's turn takes seconds of
model time, so a call's events are answered 200 at once and handled after the
response (`BackgroundTasks`), on a session of their own (`get_voice_sessions`).
"""

import logging
import time
from contextlib import suppress
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.deps import get_db_session
from app.core.exceptions import DomainError
from app.core.throttling import write_rate_limit
from app.db.session import set_tenant_scope
from app.integrations.telnyx import verify_webhook
from app.integrations.voice.telnyx import CallEvent, CallEventKind, VoiceGatewayError, VoiceReply
from app.modules.ai_agents.exceptions import AiBusyError
from app.modules.call_center.dependencies import (
    VoiceCallServices,
    get_call_center_service,
    get_sara_voice,
)
from app.modules.call_center.domain import Call
from app.modules.call_center.exceptions import AudioNotFoundError
from app.modules.call_center.schemas import (
    CallOut,
    CreatePhoneLineRequest,
    PhoneLineOut,
    PhoneLineSetupOut,
)
from app.modules.call_center.service import CallCenterService, LineSetup, SaraVoice, command_id
from app.modules.identity.dependencies import RequirePermission, require_superuser
from app.modules.identity.domain import StaffPermission

logger = logging.getLogger(__name__)

webhook_router = APIRouter(prefix="/webhooks/voice", tags=["call_center"])

#: The events a call's handler acts on. Anything else is answered and dropped.
_CALL_EVENTS = frozenset(
    {
        CallEventKind.ANSWERED,
        CallEventKind.SPEECH,
        CallEventKind.KEYS,
        CallEventKind.KEYS_TIMED_OUT,
        CallEventKind.SPOKEN,
        CallEventKind.HANGUP,
    }
)


def _base_url(request: Request) -> str:
    """Where Telnyx reaches this API: configured, or the origin it just used."""
    return get_settings().voice_public_base_url or str(request.base_url)


def _deadline() -> float:
    """When this turn's answer must be ready (`VOICE_TURN_BUDGET_SECONDS`)."""
    return time.monotonic() + get_settings().voice_turn_budget_seconds


async def _verified_event(request: Request, voice: VoiceCallServices) -> CallEvent:
    """The event, once Telnyx's signature checks out. 422 `invalid_webhook_signature`
    otherwise, and 503 `integration_not_configured` without `TELNYX_PUBLIC_KEY`."""
    raw = await request.body()
    body = verify_webhook(raw, request.headers, public_key=get_settings().telnyx_public_key)
    return voice.gateway.parse_event(body)


@webhook_router.post("/{tenant_id}/lines/{line_token}")
async def line_event(
    tenant_id: UUID,
    line_token: str,
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    voice: Annotated[VoiceCallServices, Depends()],
) -> dict:
    """The line's Call Control Application: one of the tenant's numbers rings.

    On `call.initiated` for an incoming call, the call is saved and picked up,
    with its later events sent to the call's own signed URL. Sara speaks once
    Telnyx reports it answered. Other events are acknowledged and ignored. A
    forged or revoked line URL answers 404 `phone_line_not_found`; an unsigned
    event, 422 `invalid_webhook_signature`.
    """
    event = await _verified_event(request, voice)
    await set_tenant_scope(session, tenant_id)
    service = voice.build(session, tenant_id)
    if event.kind is not CallEventKind.INITIATED or event.direction != "incoming":
        await service.line_for(line_token)
        return {"received": True}

    inbound = await service.answer(
        line_token, event, base_url=_base_url(request), now=datetime.now(UTC)
    )
    await session.commit()
    if inbound is not None and event.call_control_id is not None:
        try:
            await service.gateway.answer(
                event.call_control_id,
                webhook_url=inbound.events_url,
                command_id=command_id(inbound.call_id, event.event_id, "answer"),
            )
        except DomainError as exc:
            # The caller may have hung up already. Telnyx's `call.hangup`, or
            # the sweep, ends the call.
            logger.warning("voice_answer_failed", extra={"code": exc.code})
    return {"received": True}


@webhook_router.post("/{tenant_id}/calls/{call_token}")
async def call_event(
    tenant_id: UUID,
    call_token: str,
    request: Request,
    background: BackgroundTasks,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    voice: Annotated[VoiceCallServices, Depends()],
) -> dict:
    """An event on one call: answered, the caller spoke or pressed keys, Sara
    finished speaking, or the line went dead.

    Answered 200 at once and handled after the response. On the caller's turn
    keys are handled by the service, never by the model: 1 books the time Sara
    is holding, 2 cancels a booking Sara offered to cancel, 3 sends a booking's
    details, and a 4-digit code proves the caller holds the customer's phone.
    The model runs with no transaction open, and Sara's voice gets what is
    left of `VOICE_TURN_BUDGET_SECONDS`. A forged or expired link answers 404
    `call_not_found`; an unsigned event, 422 `invalid_webhook_signature`.
    """
    deadline = _deadline()
    event = await _verified_event(request, voice)
    service = voice.build(session, tenant_id)
    call_id = service.call_id_from(call_token)
    # A genuine link under another tenant's path: RLS shows no call, 404.
    await set_tenant_scope(session, tenant_id)
    await service.require_call(call_id)
    await session.commit()
    if event.kind in _CALL_EVENTS and event.call_control_id is not None:
        background.add_task(
            handle_call_event,
            voice,
            tenant_id=tenant_id,
            call_id=call_id,
            event=event,
            base_url=_base_url(request),
            deadline=deadline,
        )
    return {"received": True}


async def handle_call_event(
    voice: VoiceCallServices,
    *,
    tenant_id: UUID,
    call_id: UUID,
    event: CallEvent,
    base_url: str,
    deadline: float,
) -> None:
    """One call event, after its webhook was answered. Never raises: a failure
    is logged, and the caller hears nothing until their next turn."""
    try:
        async with voice.sessions() as session:
            service = voice.build(session, tenant_id)
            await _dispatch(service, session, call_id, event, base_url, deadline)
    except Exception:
        logger.exception(
            "voice_event_failed", extra={"event": str(event.kind), "call_id": str(call_id)}
        )


async def _dispatch(
    service: CallCenterService,
    session: AsyncSession,
    call_id: UUID,
    event: CallEvent,
    base_url: str,
    deadline: float,
) -> None:
    gateway = service.gateway
    control_id = event.call_control_id or ""

    def command(action: str) -> str:
        return command_id(call_id, event.event_id, action)

    async def say(reply: VoiceReply) -> None:
        spoken = await service.speak(reply, base_url=base_url, deadline=deadline)
        # Logged by the gateway; the caller hung up, most likely.
        with suppress(VoiceGatewayError):
            await gateway.say(control_id, spoken, command_id=command("say"))

    await set_tenant_scope(session, service.tenant_id)
    if event.kind is CallEventKind.ANSWERED:
        reply = await service.on_answered(call_id, event)
        await session.commit()
        if reply is None:
            return
        if reply.listen:
            # Without it she still speaks, and the keypad still works.
            with suppress(VoiceGatewayError):
                await gateway.listen(control_id, locale=reply.locale, command_id=command("listen"))
        await say(reply)
        return

    if event.kind is CallEventKind.HANGUP:
        await service.on_hangup(call_id, now=datetime.now(UTC))
        await session.commit()
        return

    if event.kind is CallEventKind.SPOKEN:
        if event.ends_call:
            await gateway.hangup(control_id, command_id=command("hangup"))
        return

    if event.kind is CallEventKind.KEYS_TIMED_OUT:
        keys = await service.keys_wanted(call_id)
        await session.commit()
        if keys is not None:
            await gateway.await_keys(control_id, keys=keys, command_id=command("keys"))
        return

    # The caller's turn: words or keys.
    plan = await service.begin_answer(call_id, event, now=datetime.now(UTC))
    await session.commit()
    if plan.silent:
        return
    if plan.reply is not None:
        await say(plan.reply)
        return

    try:
        turn = await service.converse(plan)
    except (AiBusyError, DomainError):
        # Busy, or the plan locked mid-call: ask again rather than drop the call.
        turn = None

    await set_tenant_scope(session, service.tenant_id)
    reply = await service.finish_answer(plan, turn, now=datetime.now(UTC))
    await session.commit()
    # The model has had its share of the turn; speech gets what is left.
    await say(reply)


@webhook_router.get(
    "/audio/{key}.wav",
    response_class=Response,
    responses={200: {"content": {"audio/wav": {}}}},
)
async def sara_audio(key: str, voice: Annotated[SaraVoice, Depends(get_sara_voice)]) -> Response:
    """One of Sara's replies as audio, for Telnyx to play (ADR-0017, ADR-0025).

    The key is an HMAC of the voice and the words, so a clip cannot be found
    without the link Sara's reply carried. Clips expire after
    `VOICE_TTS_CACHE_SECONDS`; an unknown or expired one answers 404
    `audio_not_found`. Reads no database and no tenant.
    """
    audio = await voice.clip(key)
    if audio is None:
        raise AudioNotFoundError()
    return Response(content=audio, media_type="audio/wav")


router = APIRouter(prefix="/tenants/{tenant_id}/call-center", tags=["call_center"])


def _call_out(call: Call) -> CallOut:
    return CallOut(
        id=call.id,
        line_id=call.line_id,
        business_id=call.business_id,
        direction=str(call.direction),
        purpose=str(call.purpose),
        status=str(call.status),
        outcome=str(call.outcome) if call.outcome else None,
        caller_e164=call.caller_e164,
        customer_id=call.customer_id,
        booking_id=call.booking_id,
        turns=call.turns,
        verified=call.verified,
        started_at=call.started_at,
        ended_at=call.ended_at,
    )


def _setup_out(setup: LineSetup) -> PhoneLineSetupOut:
    return PhoneLineSetupOut(
        line=PhoneLineOut.model_validate(setup.line, from_attributes=True),
        answer_url=setup.answer_url,
    )


@router.get(
    "/calls",
    response_model=list[CallOut],
    dependencies=[Depends(RequirePermission(StaffPermission.VIEW_CUSTOMERS))],
)
async def list_calls(
    tenant_id: UUID,
    *,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    service: Annotated[CallCenterService, Depends(get_call_center_service)],
) -> list[CallOut]:
    """The business's calls with Sara, newest first: who called, and what came of it.

    Callers' numbers are customer data, so this needs `view_customers`.
    """
    return [_call_out(call) for call in await service.recent_calls(limit=limit, offset=offset)]


@router.get(
    "/lines",
    response_model=list[PhoneLineOut],
    dependencies=[Depends(require_superuser)],
)
async def list_lines(
    tenant_id: UUID,
    service: Annotated[CallCenterService, Depends(get_call_center_service)],
) -> list[PhoneLineOut]:
    """The tenant's phone lines. Nuvyra administrators only: Nuvyra buys the numbers."""
    return [
        PhoneLineOut.model_validate(line, from_attributes=True)
        for line in await service.list_lines()
    ]


@router.post(
    "/lines",
    response_model=PhoneLineSetupOut,
    status_code=201,
    dependencies=[Depends(require_superuser), Depends(write_rate_limit)],
)
async def create_line(
    tenant_id: UUID,
    payload: CreatePhoneLineRequest,
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[CallCenterService, Depends(get_call_center_service)],
) -> PhoneLineSetupOut:
    """Connects a Telnyx number to one business, and returns the URL to give Telnyx.

    Nuvyra administrators only. Set `answer_url` as the webhook URL of the Call
    Control Application the number is assigned to. It is the line's credential
    and is shown once here (and again by `rotate`). 409 `phone_number_taken`
    when the number already rings a business.
    """
    setup = await service.provision_line(
        business_id=payload.business_id,
        number_e164=payload.number_e164,
        locale=payload.locale,
        base_url=_base_url(request),
    )
    await session.commit()
    return _setup_out(setup)


@router.post(
    "/lines/{line_id}/rotate",
    response_model=PhoneLineSetupOut,
    dependencies=[Depends(require_superuser), Depends(write_rate_limit)],
)
async def rotate_line(
    tenant_id: UUID,
    line_id: UUID,
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[CallCenterService, Depends(get_call_center_service)],
) -> PhoneLineSetupOut:
    """A new answer URL for the line. The old one stops working at once."""
    setup = await service.rotate_line(line_id, base_url=_base_url(request))
    await session.commit()
    return _setup_out(setup)
