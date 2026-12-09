"""Bounded context: CALL_CENTER — Sara, the AI agent who answers the phone (ADR-0017).

Aggregates      PhoneLine (a Telnyx number ringing one business),
                Call (one phone call, inbound or a reminder Sara places)
Depends on      ai_agents (AiChatService: Sara thinks like the chat agents),
                booking, catalog, identity, billing — their SERVICES only
Status          implemented on Telnyx Call Control (`integrations/voice/telnyx.py`);
                not yet run against a live Telnyx account
Plan            ADR-0017, ADR-0025 (Telnyx), docs/13 section 4.6

Nuvyra owns Sara: the agent, her tools and every domain rule are Nuvyra's, through
`ai_agents`. Telnyx only carries the call: it sends events (answered, what the
caller said as a transcript, the keys they pressed, hung up), and Nuvyra
answers each with a command (say this and listen, hang up).

Public surface (what other modules may import):

    CallCenterService                    from .service
    build_call_center_service            from .dependencies (worker, webhooks)
    CALL_CENTER_FEATURE                  the plan feature, "ai_call_center"

Rules that live here rather than in the model:

    keypad              1 books the held time, 2 cancels the offered booking,
                        a 4-digit code verifies the caller (`domain.Call`)
    caller ID           finds the customer to book for; reading their bookings
                        needs the code sent to their WhatsApp
    signed webhooks     every event carries Telnyx's Ed25519 signature, and a
                        line's URL and each call's URL are credentials too:
                        the signature says Telnyx, the URL says which tenant
    reminders           voice consent (PDPL), daytime in the branch's timezone,
                        a daily cap, one call per booking
"""
