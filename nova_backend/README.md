# Nuvyra Backend — Code Structure

How this codebase is organised and where to put new code.
Architecture rationale lives in `docs/02-Backend-FastAPI-DDD-Structure.md`.

## The one rule

Dependencies point **inward**. The domain is the centre and knows nothing about the outside.

```
router.py  ──▶  service.py  ──▶  domain.py  ◀──  repository.py
   HTTP          use cases        the rules        persistence
```

| Layer           | May import                          | Must never import        |
| :-------------- | :---------------------------------- | :----------------------- |
| `router.py`     | schemas, service, dependencies      | models, repository       |
| `service.py`    | domain, repository, models, events  | fastapi                  |
| `domain.py`     | stdlib, pydantic, `app.core.values` | fastapi, sqlalchemy      |
| `repository.py` | models, `app.db`                    | fastapi, service         |
| `models.py`     | sqlalchemy, `app.db`                | fastapi, service, domain |

If you are unsure which layer a file is, open it — every file starts with a
header naming its layer and its import rule.

## Where everything lives

```
nova_backend/
├── app/
│   ├── main.py              app factory, middleware, router registration
│   │
│   ├── core/                shared kernel — no business rules
│   │   ├── config.py        Settings from env
│   │   ├── deps.py          get_db_session, get_tenant_context
│   │   ├── exceptions.py    DomainError → NotFound/Conflict/Validation
│   │   ├── error_handlers.py  turns DomainError into an HTTP response
│   │   ├── schemas.py       ApiSchema, Page, ErrorResponse
│   │   ├── values.py        Money, TimeRange       (pure domain)
│   │   ├── validators.py    phone, slug, bilingual (pure domain)
│   │   ├── events.py        publish_event + DomainEvent base
│   │   ├── pagination.py    PageParams
│   │   └── logging.py
│   │
│   ├── db/                  persistence kernel
│   │   ├── base.py          DeclarativeBase + constraint naming convention
│   │   ├── mixins.py        UUIDPK, Timestamp, TenantOwned, SoftDelete
│   │   ├── session.py       async engine and sessionmaker
│   │   └── repository.py    BaseRepository, TenantScopedRepository
│   │
│   ├── modules/             one folder per bounded context
│   │   ├── registry.py      the single place every module is wired in
│   │   ├── identity/        ✅ Tenant, User, Membership, Customer
│   │   ├── catalog/         ✅ Business, Location, Service, Provider, BusinessPhoto
│   │   ├── discovery/       ✅ MarketplaceReferral  ← the only public, cross-tenant slice
│   │   ├── booking/         ✅ Booking (and multi-service visits, ADR-0023), Schedule, SlotHold  ← reference implementation
│   │   ├── queue/           ✅ Queue, QueueEntry, Ticket
│   │   ├── review/          ✅ Review  ← verified 1-5 ratings of completed visits
│   │   ├── payment/         ✅ Payment, Refund
│   │   ├── billing/         ✅ Subscription, CommissionLine, Invoice, Payout
│   │   ├── accounting/      ✅ AccountingSettings, Account, JournalEntry, TaxInvoice, CashDrawerSession, Expense, VatReturn (docs/16)
│   │   ├── analytics/       ✅ owner reports and Plotly charts (pandas, numpy)  ← owns no tables
│   │   ├── notification/    ✅ Notification
│   │   ├── ai_agents/       ✅ PydanticAI agents (calls services, never the DB)
│   │   ├── call_center/     ✅ PhoneLine, Call  ← Sara answers the phone (ADR-0017, Telnyx ADR-0025)
│   │   ├── support/         ✅ FollowUp  ← the inbox behind "someone will get back to you"
│   │   └── admin/           ✅ AdminAuditEntry  ← superuser console: reads every table, audited
│   │
│   ├── integrations/        outbound adapters (Moyasar, Tabby, Tamara, Mailtrap email, Telnyx: WhatsApp + voice) + images.py, storage/ (photos)
│   └── worker/              outbox dispatcher + scheduled jobs (ARQ)
│
├── alembic/                 migrations
└── tests/                   mirrors app/modules/
```

✅ implemented · ⬜ scaffolded, not yet implemented

All twelve contexts are implemented. The agent roster (receptionist, customer service,
accountant, analyst, business manager) and the charts are specified in docs/13 and ADR-0011.
`ai_agents` needs the optional `ai` extra and a reachable
vLLM server (the compose `llm` service) to do inference; it degrades to a human handoff without them, and every other flow is
unaffected (docs/10 section 12).

## Anatomy of a module

Every module under `app/modules/` has the same files, in the same roles.
Open any module and you already know your way around it.

The exception is `analytics`, which owns no tables. It has no `models.py`, `repository.py` or
`events.py`. It reads other modules' fact projections through their services, and adds
`metrics.py` (pandas and numpy, the only place they are imported) and `charts.py` (Plotly).

`admin` (the platform console at `/admin`, superusers only) also differs. Its repository reads
every table generically through `Base.metadata`, never another module's ORM classes, and it owns
no events. It writes through the curated actions in `admin/domain.py`, each run through the owning
module's service, and through direct edits that add, change or delete any row but the audit log's
as plain SQL (no module rule or event runs). Both are scoped to the row's tenant and audited.

| File              | Layer       | Holds                                             |
| :---------------- | :---------- | :------------------------------------------------ |
| `__init__.py`     | —           | context summary: aggregates, deps, public surface |
| `router.py`       | delivery    | FastAPI endpoints. No business rules.             |
| `schemas.py`      | contract    | Pydantic request/response DTOs                    |
| `service.py`      | application | use-case orchestration; flushes, never commits    |
| `domain.py`       | **domain**  | the rules. No framework imports.                  |
| `models.py`       | persistence | SQLAlchemy ORM tables                             |
| `repository.py`   | persistence | queries, tenant-scoped                            |
| `events.py`       | domain      | domain event dataclasses                          |
| `exceptions.py`   | domain      | module errors, subclassing `DomainError`          |
| `dependencies.py` | delivery    | FastAPI DI providers                              |

Three of these are not the same thing, and mixing them is the most common mistake:

- `schemas.py` is the **API boundary** — what the outside world sends and sees.
- `models.py` is **infrastructure** — table shape.
- `domain.py` is the **model** — the rules that must hold regardless of either.

## Two styles of `domain.py`

Not every module earns a rich domain entity. We pay for the mapping layer only
where there is a real lifecycle to protect.

**Pure functions** — `identity`, `catalog`, `discovery`, `review`, `notification`.
Rules are field-level validation; the ORM model _is_ the domain object.

```python
def validate_service_duration(duration_minutes: int) -> int: ...
```

**Rich entities** — `booking`, `queue`, `payment`, `billing`, `accounting`.
These own a state machine, so the entity is defined in `domain.py` independent
of the ORM, and the repository maps between them.

```python
class Booking:
    def confirm(self) -> None:
        if self.status not in (BookingStatus.DRAFT, BookingStatus.PENDING_PAYMENT):
            raise InvalidBookingTransition(self.status, BookingStatus.CONFIRMED)
        self.status = BookingStatus.CONFIRMED
```

The test: _can this thing be in a wrong state?_ A service with a bad price is
rejected at the edge. A booking that is `COMPLETED` without ever being
`CHECKED_IN` is a corrupted aggregate — that needs an entity.

## Tracing one request

`POST /api/v1/tenants/{tenant_id}/catalog/services`

1. `main.py` matched the route from `modules/registry.py`.
2. `catalog/router.py` validates the body into `CreateServiceRequest`.
3. `core/deps.py::get_tenant_context` reads `tenant_id` **from the path only**.
4. `catalog/dependencies.py` builds `CatalogService` with repositories already
   scoped to that tenant.
5. `catalog/service.py::create_service` calls `get_location` (proving the
   location belongs to this tenant), then the `domain.py` validators.
6. On a broken rule, `domain.py` raises `ValidationDomainError` — not an
   `HTTPException`. `core/error_handlers.py` turns it into a 422.
7. The repository adds the row; the service flushes.
8. The **router** commits. Services never commit, so one endpoint can compose
   several service calls atomically.

## Multi-tenancy

Every table except `tenants` carries `tenant_id` via `TenantOwnedMixin`, and
every repository for those tables extends `TenantScopedRepository`, which has
no unscoped query method to reach for by mistake.

`tenant_id` is fixed at repository construction from the URL path. It is never
read from a request body or query parameter.

Postgres Row-Level Security backs this up (migration `d4e5f6a7b8c9`): each
request sets `app.current_tenant_id` on its connection and every policy compares
against it, so a connection that never sets it sees nothing. It fails closed.
See `docs/decisions/0003-tenant-isolation-strategy.md`.

**The one exception is `discovery`** (ADR-0010). A customer searching for a
salon has no tenant yet, so the marketplace reads _across_ tenants through
`catalog`'s `PublicCatalogService` and a second RLS window,
`app.discovery_mode`. That window is narrower than it sounds: `FOR SELECT` only,
and matching only rows a business has published — active, listed, not deleted.
Nothing on that path can write across tenants, and an unlisted salon is
invisible to the database rather than merely filtered by the query.

A Postgres **superuser bypasses RLS entirely**, even with `FORCE`, and so does a
`BYPASSRLS` role. The API and worker therefore connect as `nova_app`, which is
neither (migration `e1f2a3b4c5d6`), and only migrations run as the schema owner
(`MIGRATION_DATABASE_URL`). A staging or production process connected as an
exempt role refuses to start (`app.db.session.enforce_rls_role`). The test suite
runs as `nova_app` too, so every run exercises the policies.

## Adding a module

1. Copy the file set above into `app/modules/<name>/`.
2. Write `__init__.py` first — naming the aggregates and the public surface
   forces the boundary decision before any code exists.
3. Use `TenantOwnedMixin` + `TenantScopedRepository` unless it is the tenant root.
4. Register it in `app/modules/registry.py` (models import + router).
5. `uv run alembic revision --autogenerate -m "..."`, then **read the migration**.
6. Add `tests/modules/<name>/` with `test_domain.py` (no DB), `test_repository.py`
   (tenant isolation), `test_router.py` (end-to-end).

## Cross-module calls

Modules talk through **services**, never through each other's repositories or
models. Booking needs a service's duration, so it calls
`CatalogService.get_service()` — it does not import `catalog.models.Service`
and query it.

For anything that is a reaction rather than a question, publish a domain event
instead: booking publishes `BookingConfirmed`; notification reacts. Booking must
not import notification.

## Payments (Moyasar)

Payments go through [Moyasar](https://docs.moyasar.com/), following its API
reference. The adapter is `app/integrations/payments/moyasar.py`; the rules
are in `modules/payment`.

**The flow**

1. `POST /tenants/{id}/payments/intents` opens a Moyasar **invoice**
   (`POST /v1/invoices`) for the booking's price, in halalas, so the server
   decides the amount.
2. With `MOYASAR_PUBLISHABLE_KEY` set, the response's `checkout` holds the
   options for Moyasar's
   [Payment Form](https://docs.moyasar.com/guides/card-payments/basic-integration)
   (`moyasar-payment-form`, `Moyasar.init`), bound to that invoice by
   `invoice_id`. The booking page renders it (`MoyasarForm.svelte`), offering
   mada, Visa and Mastercard cards. Card details go from the browser straight
   to Moyasar, and Moyasar refuses a form payment whose amount differs from the
   invoice's. Without the key, `redirect_url`, the invoice's hosted page, is
   the fallback. Apple Pay is not enabled in the form: it needs the domain
   verified with Moyasar and Apple's script allowed by the CSP.
3. After 3-D Secure, Moyasar sends the payer to the `return_url` the client
   gave, with `payment=<id>` added (and, from the form, Moyasar's own `id`,
   `status` and `message`, none of them trusted). The page calls
   `POST …/payments/{id}/sync`, which
   fetches the invoice and its payment from Moyasar and captures only if the
   status is `paid` and the amount, currency and invoice all match. The redirect
   itself proves nothing.
4. Moyasar also sends a `payment_paid` webhook to `POST /api/v1/webhooks/moyasar`.
   It is authenticated by the `secret_token` in its body, deduplicated by event
   id, and checked against Moyasar's record of the payment just like a sync.
   Either path confirms the booking; whichever arrives second changes nothing.

A declined card does not fail the payment while the checkout is still open,
because the payer can try another card. The payment fails once the invoice
expires (`MOYASAR_CHECKOUT_TTL_MINUTES`, default 30) or is cancelled.

**Setting it up**

1. In the [Moyasar dashboard](https://dashboard.moyasar.com), under Settings >
   API Keys, copy the **secret** key and the **publishable** key. Use the test
   pair (`sk_test_…`, `pk_test_…`) until go-live. The app refuses to start with
   a `pk_…` key as `MOYASAR_API_KEY` or an `sk_…` key as
   `MOYASAR_PUBLISHABLE_KEY`, with a test and a live key mixed, and with any
   test key when `ENV=production`.
2. Under Settings > Webhooks, add
   `https://<your public host>/api/v1/webhooks/moyasar` with a shared secret of
   your choosing (`openssl rand -hex 32`). Subscribe to at least
   `payment_paid` and `payment_failed`.
3. Set them in `infra/.env` and restart the stack (`make dev`):

   ```dotenv
   MOYASAR_API_KEY=sk_test_...
   MOYASAR_PUBLISHABLE_KEY=pk_test_...
   MOYASAR_WEBHOOK_SECRET=<the webhook's shared secret>
   ```

4. `PUBLIC_APP_URL` must be the customer app's origin. A `return_url`
   anywhere else is refused.

Without a key, payment routes answer 503 `integration_not_configured`, and the
rest of the app runs as normal. Locally, Moyasar cannot reach your webhook
unless you expose it (`make tunnel`). Payments still confirm through the sync
step when the payer returns. To test, pay with Moyasar's
[test cards](https://docs.moyasar.com/guides/card-payments/test-cards/).

A `live: false` (test-mode) webhook is ignored when `ENV=production`. Refunds
go through `POST …/payments/{id}/refund` (owners and managers). A refund made
in Moyasar's dashboard is not synced back to Nuvyra.

### Apple Pay

Apple Pay is offered in the same Payment Form, on the same invoice, so capture,
`/sync` and the webhook treat it like a card. Nuvyra's Moyasar account is the
merchant, so the sheet names Nuvyra, not the salon.

1. In the Moyasar dashboard (Settings > Apple Pay), add each domain the web app
   is served from and download its domain association file.
2. Put the file's contents in `APPLE_PAY_DOMAIN_ASSOCIATION` (infra/.env). The
   web app serves it at `/.well-known/apple-developer-merchantid-domain-association`;
   check that the URL answers over HTTPS on the public host, then press Verify
   in the dashboard.
3. Set `MOYASAR_APPLE_PAY_LABEL=Nuvyra` and recreate `backend`, `worker` and
   `frontend`.
4. Test in Safari on a Mac or iPhone with a card in Wallet. In test mode,
   Moyasar accepts Apple Pay without charging it. The button appears only in
   browsers that support Apple Pay; everywhere else the form shows cards only.

Apple Pay needs HTTPS: it never appears on `http://localhost`. Use the tunnel
(`make tunnel`) to try it locally.

### Tabby and Tamara (instalments)

ADR-0022. Both split the **full price** of a booking into instalments, on
Nuvyra's own merchant accounts like Moyasar, so payouts, commission and the
books need nothing new. The booking page offers each one only when
`GET …/payments/options` says it is available (keys set, amount within the
`*_MIN_AMOUNT`…`*_MAX_AMOUNT` range).

**Tabby** (docs.tabby.ai). There is one host for test and live
(`https://api.tabby.sa` for Saudi merchants); a `sk_test_…` key makes test
sessions.

1. Set `TABBY_SECRET_KEY` and `TABBY_MERCHANT_CODE`, both from Tabby's
   integration manager.
2. Choose a long random `TABBY_WEBHOOK_SECRET` and register the webhook with
   Tabby: `POST https://api.tabby.sa/api/v1/webhooks` with headers
   `Authorization: Bearer <secret key>` and `X-Merchant-Code: <code>`, and the
   body `{"url": "<public API>/api/v1/webhooks/tabby", "header": {"title":
   "X-Nuvyra-Webhook-Secret", "value": "<TABBY_WEBHOOK_SECRET>"}}`. Register
   it again with the live key at go-live.

**Tamara** (docs.tamara.co). The sandbox is `https://api-sandbox.tamara.co`,
the default; set `TAMARA_BASE_URL=https://api.tamara.co` for live.

1. Set `TAMARA_API_TOKEN` and `TAMARA_NOTIFICATION_TOKEN` from the Partners
   Portal.
2. In the Portal (Settings > Webhooks), add `<public API>/api/v1/webhooks/tamara`
   for Order events, with at least *Approved*.

In both cases the customer comes back to `/bookings?payment=<id>`, which calls
`/sync`. That reads the provider's order back, authorises it (Tamara),
captures it, and confirms the booking. The webhook does the same if the
customer never returns. Before go-live, confirm with each provider that
capture is manual on the account and what the real amount limits are, and with
Tabby that SAR is enabled for the merchant code.

## Telnyx (WhatsApp and phone calls)

One Telnyx account carries every WhatsApp message and Sara's calls (ADR-0025), through the
official SDK (`telnyx[webhooks]`, `app/integrations/telnyx.py`). Put the values in `infra/.env`
(git-ignored), never in `infra/.env.example`, and recreate `backend` and `worker`.

1. **Keys** (Mission Control → Keys & Credentials): `TELNYX_API_KEY`, and the account's
   **Public Key** as `TELNYX_PUBLIC_KEY`. Every Telnyx webhook is checked against it (Ed25519,
   five-minute window); without it every webhook is refused.
2. **WhatsApp**: link a WhatsApp Business Account to a Telnyx number and set
   `TELNYX_WHATSAPP_NUMBER` (E.164). `TELNYX_MESSAGING_PROFILE_ID` is needed only when that number
   is not SMS-enabled. Have Meta approve, in Arabic (`ar`) and English (`en`), every template the
   app sends: the `MessageTemplate` names in `app/modules/notification/domain.py`, plus
   `phone_verification` (`token`) and `call_verification_code` (`code`). Body variables are filled
   in the sorted order of their keys (`{{1}}` is the alphabetically first). Approve the two code
   templates as UTILITY: an AUTHENTICATION template also needs a copy-code button parameter, which
   the adapter does not send.
3. A send carries `Idempotency-Key: notification-{id}-{attempt}`, so an outbox retry after a crash
   does not message a customer twice. Delivery receipts (`message.finalized`) are not read yet.

## Sara on the phone (Telnyx Call Control)

Sara (`call_center_agent`, ADR-0017) answers a business's phone. Telnyx carries the call
(ADR-0025): it sends events (rang, answered, the caller's transcribed words, keys, hung up), and
Nuvyra answers each with a command. Nuvyra's own agent decides what she says. To connect a number:

1. Do the Telnyx steps above. Buy a Saudi number in Mission Control.
2. Set `VOICE_PUBLIC_BASE_URL` to the API's public HTTPS origin (the tunnel's, locally): Telnyx
   sends each call's events there and fetches Sara's audio from it. Set `VOICE_AI_BASE_URL` /
   `VOICE_AI_MODEL` / `VOICE_AI_API_KEY` to a fast vLLM server (on a GPU; unset, Sara uses the
   `llm` service). A caller cannot wait for the local CPU model; each turn times out after
   `VOICE_AI_REQUEST_TIMEOUT_SECONDS` (6), and the model and Sara's voice share
   `VOICE_TURN_BUDGET_SECONDS` (8).
3. Speech-to-text runs at Telnyx: `TELNYX_TRANSCRIPTION_ENGINE` is `Google` (default, final
   results only), `Humain` (a Saudi engine for Gulf Arabic) or `Telnyx` (Whisper). Try each on
   real Saudi callers. A transcript with a `confidence` under `VOICE_MIN_SPEECH_CONFIDENCE`
   (0.3, on Telnyx's 0–1 scale; 0 switches it off) is asked for again and never reaches the
   model; `nova_voice_unclear_speech_total` counts how often.
4. As a superuser, `POST /api/v1/tenants/{tenant_id}/call-center/lines` with `business_id` and
   `number_e164`. Create a **Call Control Application** for the number, set its webhook URL
   (API v2, POST) to the returned `answer_url`, and assign the number to it. The URL is the
   line's credential, on top of Telnyx's signature: `POST …/lines/{id}/rotate` replaces it.
5. The business needs a plan with `ai_call_center` (Studio or Chain).
6. The WhatsApp templates `call_verification_code` (one parameter, `code`) and `booking_received`
   (`business_name`, `customer_name`, `service_name`, `starts_at`, `ticket_url`) must be approved,
   or Sara cannot verify callers before reading their bookings, or tell them what she booked.
7. For Sara's own Saudi voice, serve Qwen3-TTS (see below) and set `VOICE_TTS_BASE_URL`. Telnyx
   plays each clip (`gather_using_audio`). Without it, or when a clip is not ready in time, or for
   English, Telnyx's own voice reads her replies: `TELNYX_VOICE_AR` (`Humain.sara-ar`, native
   Saudi dialect) and `TELNYX_VOICE_EN` (`Humain.sara-en`).
8. For reminder calls, set `TELNYX_CALL_CONTROL_APP_ID` to the Call Control Application they are
   dialled through. The worker rings customers with `voice_consent` about confirmed bookings 2–24
   hours ahead, 10:00–21:00 local time, from the business's own line.

### Sara's voice: Qwen3-TTS

Qwen3-TTS has no Arabic of its own, so the model is the Saudi fine-tune
[`vadimbelsky/qwen3-TTS-KSA`](https://huggingface.co/vadimbelsky/qwen3-TTS-KSA) (Apache-2.0, one
voice, `ksa_speaker`). Nuvyra calls any OpenAI-compatible `POST /v1/audio/speech` server; its own is
the compose `tts` service (`infra/tts`, ADR-0018), a small FastAPI app around the model's `qwen-tts`
package. Neither vLLM, which serves the text model, nor llama.cpp before it can serve this
checkpoint.

```bash
docker compose -f infra/docker-compose.yml -f infra/docker-compose.gpu.yml \
    --env-file infra/.env --profile tts up -d --build tts
```

Then set `VOICE_TTS_BASE_URL=http://tts:8091/v1` and recreate `backend` and `worker`. The first
start downloads the weights (about 4.5 GB) into the `tts_models` volume. The model speaks at
24 kHz; the service resamples every clip to the `sample_rate` Nuvyra asks for (8000 Hz, the phone
line's, `VOICE_TTS_SAMPLE_RATE`) and returns mono 16-bit PCM WAV. It generates one clip at a time.
Setting `VOICE_TTS_API_KEY` makes the service require it too. Without the GPU override, build it
for CPU with `TTS_TORCH_INDEX=https://download.pytorch.org/whl/cpu`: that works for listening to it,
but a CPU is far slower than `VOICE_TTS_TIMEOUT_SECONDS` allows, so on a call Telnyx's voice would
read nearly every reply.

Listen to the [demo](https://huggingface.co/spaces/vadimbelsky/saudi-tts-demo) before going live:
the authors call the model not production-ready, and whether `ksa_speaker` is a woman's voice, as
Sara's should be, is unconfirmed.

The Telnyx adapters follow the SDK's generated types and are tested against them with a mocked
transport (`tests/integrations/test_telnyx.py`), but have not run on a live account. Check before
go-live: Arabic recognition per engine on real calls, the keypad's 60 s wait, and the Call
Control Application's webhook timeout (events are answered at once either way).

## Accounting (a salon's own books)

`app/modules/accounting`, designed in docs/16 (ADR-0021). The files beside the
standard ones:

| File | What it holds |
| --- | --- |
| `chart.py` | The standard chart of accounts, seeded at setup (pure) |
| `posting.py` | Every posting rule: a fact in, balanced lines out (pure) |
| `reports.py` | Trial balance, P&L, balance sheet, cash flow, ledger, CSV (pure) |
| `invoicing.py` | Tax invoices, credit notes, tenders, the cash drawer (pure) |
| `zatca.py` | ZATCA Phase 1 QR, hash chain, numbering (pure) |
| `expenses.py`, `vat.py`, `commissions.py` | Expenses and input VAT, the VAT return, provider commission (pure) |
| `service.py` | Setup, the chart, `post` (every entry goes through it), periods |
| `automatic_service.py` | What payments, payouts and Nuvyra's invoices post |
| `sales_service.py` | Checkout, walk-in sales, payments, credit notes, the drawer |
| `expense_service.py`, `vat_service.py`, `commission_service.py`, `report_service.py` | The rest of the use cases |

Set a business up with `POST /api/v1/tenants/{tenant}/accounting/businesses/{business}/setup`
(or in the web app, Accounting). Until then nothing is posted for it.

## AI agents (local models)

The agents in `modules/ai_agents` run on a model server on your own machine,
through PydanticAI. The roster, tools and guardrails are in docs/10 and docs/13.
The server connection is in `runtime.py`, and nothing else in the app knows
which server is running.

**Where agents appear**

- `/app/ai` in the dashboard: the accountant, analyst and business manager
  agents, for the business being managed. The list shows only the agents this
  role's permissions allow. Charts and proposed actions come from the tools.
- The storefront (`/discover/<slug>`): an "Ask the assistant" button that opens
  the receptionist agent for signed-in customers.
- `/discover`: the marketplace assistant (`POST /discovery/ai/chat`, customers
  only). It searches every listed business, holds a time, and books at the one
  the customer picks, attributed to the marketplace.
- Both assistants **book for the customer in two turns** (ADR-0015). A hold tool
  offers a time; `book_held_slot` books it only in a later turn, after the
  customer presses its "Yes, book it" (`confirm_hold_token`), and returns the booking's **QR ticket** in `tickets`. The
  booking is a `draft` until the business confirms it. Customers see the QR in
  the chat and under My bookings ("Show ticket"). The business scans it at
  `/app/check-in`, by camera or by pasting the code.
- Both call `GET /tenants/{id}/ai/agents` first. Its `inference_available` is
  false when the model server does not answer. The storefront then hides the
  button, and `/app/ai` shows an "offline" panel.

**The model server: vLLM** (ADR-0019)

Every environment serves the model with vLLM, the compose `llm` service, which
`make dev` starts with the rest of the stack. The base compose file runs vLLM's
CPU build (`public.ecr.aws/q9t5s3a7/vllm-cpu-release-repo:v0.10.2`, which needs
AVX-512); `infra/docker-compose.gpu.yml` switches it to the CUDA build
(`vllm/vllm-openai:v0.10.2`):

```bash
docker compose -f infra/docker-compose.yml -f infra/docker-compose.gpu.yml \
    --env-file infra/.env up -d llm
```

On first start it downloads `LLM_MODEL` from Hugging Face into the `llm_models`
volume and answers as `LLM_ALIAS`. The default is Qwen3-4B (`Qwen/Qwen3-4B`, as
`qwen3-4b`), for a GPU. vLLM loads full-precision weights, about 8 GB for the
4B, so a CPU-only machine serves Qwen3-1.7B (about 3.4 GB) instead:

```dotenv
LLM_MODEL=Qwen/Qwen3-1.7B
LLM_ALIAS=qwen3-1.7b
AI_ROUTING_MODEL=qwen3-1.7b
AI_REASONING_MODEL=qwen3-1.7b
```

These are the backend's defaults, and what `infra/.env.example` sets:

```dotenv
AI_PROVIDER=vllm
AI_BASE_URL=http://llm:8000/v1
AI_ROUTING_MODEL=qwen3-4b            # the service's --served-model-name (LLM_ALIAS)
AI_REASONING_MODEL=qwen3-4b
AI_THINKING=false
```

The service parses Qwen3's tool calls (`--enable-auto-tool-choice
--tool-call-parser hermes`) and its thinking (`--reasoning-parser qwen3`, into
`reasoning_content`, never shown). Thinking is off two ways: every request sends
the chat template's `enable_thinking: false` (`runtime.py`, `_model_settings`),
and the instructions end in `/no_think`. Keep `qwen3` in the alias, or neither
is sent. It runs one sequence at a time (`LLM_PARALLEL`, vLLM's
`--max-num-seqs`) with an 8,192-token context (`LLM_CTX`); on a GPU raise the
first together with `AI_MAX_CONCURRENT_TURNS`. On the CPU build,
`LLM_CPU_KVCACHE_GIB` (2) is the RAM set aside for the KV cache. Nothing
publishes its port.

**Speed**

A turn sends the agent's instructions and tool schemas, typically 1,000 to 3,000
tokens, and may call the model several times. `AI_THINKING=false`, the default,
adds Qwen3's `/no_think` switch to the instructions. That cut a small
tool-calling turn from 319 s to 59 s with qwen3-8b. PydanticAI's
generic `thinking=False` (sent as `reasoning_effort`) did not finish that turn
within 10 minutes in testing, so it is not used.

vLLM on a CPU has not been measured here yet. For reference, on a CPU-only
laptop (i7-1185G7, 16 GB) with quantised GGUF weights (LM Studio and llama.cpp,
before 2026-10-28), in tokens per second:

| Model      | Reading the prompt | Generating |
| ---------- | ------------------ | ---------- |
| qwen3-8b   | ~2                 | ~1         |
| qwen3-4b   | ~4.5               | ~1.9       |
| qwen3-1.7b | ~10–27             | ~3–14      |

With qwen3-1.7b there, the accountant's "How much did we earn this month?" took
270 s over 3–4 model calls, with a real chart. vLLM's CPU build reads
full-precision weights for every token, so expect it no faster; that laptop runs
it with `AI_REQUEST_TIMEOUT_SECONDS=1800`. One sequence at a time keeps a turn's
follow-up calls on the prompt prefix vLLM already cached.

When the model is unreachable or times out, the turn hands off to a human. It
never fails the request, and the rest of the app is unaffected.

**Capacity, measurement and what is kept**

- **Turn limit.** `AI_MAX_CONCURRENT_TURNS` (default 1) turns run at once per API
  process and each caller gets one at a time; a further turn waits
  `AI_QUEUE_WAIT_SECONDS` (default 15), then gets `429 ai_busy`. A turn whose client
  disconnects (a reload, a new conversation) is cancelled and frees its slot
  (`app/core/disconnect.py`). Set the first to
  the server's: the `llm` service with `LLM_PARALLEL=N` runs N sequences at a time. With several API replicas, divide the slots among them.
- **Metrics.** `/metrics` (with `METRICS_TOKEN` set) carries
  `nova_ai_turns_total{agent,outcome}` (ok, handoff, degraded, busy, abandoned),
  `nova_ai_turn_duration_seconds`, `nova_ai_tool_calls_total{tool,outcome}` and
  `nova_ai_injection_total`, and `nova_ai_output_retries_total{agent,reason}`: replies sent back to
  the model as JSON, in the wrong language or with a figure no tool returned. A rising degraded or handoff rate means the model
  is down or struggling; a rising busy rate means more slots are needed.
- **Evaluation.** `make ai-eval` sends 14 fixed Arabic and English messages
  (injection, "refund me", "book me", a phone number, the price, a question in
  the other language than the app's) to the configured model and prints a
  pass/fail table; `AI_EVAL_MIN_PASS` (default 0.8) is the gate. A case the
  model did not answer fails, and the table counts them. It needs the model
  server and is skipped only when no case was answered. Run it
  before and after changing a model, a prompt or a guardrail. It checks what
  happened, not the wording.
- **Retention.** A conversation's recent turns are kept in Redis for
  `AI_HISTORY_TTL_SECONDS` (default 24 hours), at most `AI_HISTORY_MAX_TURNS`
  (10), keyed by tenant, caller, business and a hash of `session_id`. Phone
  numbers, emails and card numbers are masked before the model sees a message,
  but names and free text are kept as written. A signed-in person erases all of
  theirs at once, at every business and the marketplace, with
  `DELETE /api/v1/ai/conversations` (the chat window's "Forget chat"); the
  offered times kept beside the turns go too. It answers
  `503 ai_memory_unavailable` rather than "done" when Redis is unreachable.
  Deleted keys leave the dataset at once, but an append-only file keeps the old
  writes until Redis next rewrites it. State the 24 hours and the erase route
  in the privacy notice.

## Commands

```bash
make dev        # docker compose up
make migrate    # alembic upgrade head
make test       # pytest
make lint       # ruff check
make fmt        # ruff format
```
