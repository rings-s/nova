# 0022 — Buy Now, Pay Later: Tabby and Tamara

## Status

Accepted — 2026-12-09. Builds on ADR-0009 (money) and the Moyasar invoice checkout.

## Context

Saudi customers expect to split a larger bill (a bridal package, a course of treatments) into
instalments, and Tabby and Tamara are how they do it. Nuvyra already takes card payments as the
merchant of record on its own Moyasar account, and pays salons out daily with commission netted
(ADR-0009 amendment). Adding instalments must not create a second money path for payouts,
commission or the books.

## Decision

1. **Nuvyra's own merchant accounts.** Tabby and Tamara contract with Nuvyra, exactly as Moyasar
   does. A BNPL payment is an ordinary `payments` row with `gateway` `tabby` or `tamara`, so the
   daily payout, commission netting, refund claw-back and the accounting postings
   (`PaymentCaptured`, `PaymentRefunded`) work unchanged. The providers' merchant fees stay a
   follow-up for accounting.
2. **The full price, not the deposit.** Instalments make sense only for the whole bill, so
   `create_intent(method=tabby|tamara)` charges the booking's price less its discount. Card and
   Apple Pay keep charging the deposit policy's amount. A customer still cannot name the amount
   (`refuse_customer_amount`).
3. **One adapter shape** (`integrations/payments/bnpl.py::BnplGateway`): `create_checkout`,
   `fetch_order`, `authorise`, `capture`, `refund`, `verify_webhook`. Each provider's statuses
   map to `BnplStatus`. `PaymentService` dispatches by `payment.gateway` in `reconcile`, `refund`
   and the webhook path; Moyasar's code is untouched.
4. **Captured immediately, after reading the provider's record.** On `/sync` or a webhook, the
   service fetches the order from the provider and checks reference, amount and currency against
   the payment row (a notification is never proof, as with Moyasar). An approved Tamara order is
   authorised; an authorised order is captured at once, because the service is booked, not
   shipped, and the salon is owed nothing until the capture. Only then does `capture` confirm the
   booking. A rejected, expired or cancelled order fails the payment.
5. **Webhooks** (`POST /webhooks/tabby`, `/webhooks/tamara`, in `PUBLIC_ROUTES`) follow
   Moyasar's order: verify, `bypass_tenant_scope`, record and de-duplicate in `webhook_events`,
   find the tenant from the order id, `set_tenant_scope`, apply. Neither provider sends an event
   id, so the de-duplication key is what the delivery means (Tabby: payment, status, number of
   captures and refunds; Tamara: order and event type). A claim the provider's record does not
   show yet answers 503, rolling the record back so the retry is applied.
   - Tabby signs nothing: the webhook is registered with a header title and value of Nuvyra's
     choosing (`TABBY_WEBHOOK_HEADER`, `TABBY_WEBHOOK_SECRET`), compared in constant time.
   - Tamara sends a JWT (`tamaraToken` query parameter and `Authorization: Bearer`), HS256 with
     the notification token; `tamara.verify_hs256` checks the signature, the algorithm and `exp`.
6. **Offered only where it can work.** `GET …/payments/options?booking_id=` lists card, Tabby and
   Tamara with what each charges now and whether it is available: keys set, and the amount within
   `TABBY_MIN_AMOUNT`…`TABBY_MAX_AMOUNT` (and Tamara's). The booking page shows a method picker
   only when an instalment option is available.

## Consequences

- Error codes `bnpl_amount_out_of_range` and `bnpl_rejected` (422); a provider without keys is
  the usual 503 `integration_not_configured`.
- Both adapters were written against the vendors' docs as read on 2026-12-09 (docs.tabby.ai,
  docs.tamara.co); the docstrings list what to confirm before go-live: SAR enabled for Tabby's
  merchant code, manual capture on both accounts, the providers' real amount limits (Tabby
  advises against hard-coded ones; ours only hide the option), and Tamara's nested
  `risk_assessment` fields.
- Tabby has no sandbox host: a `sk_test_` key makes test sessions on `api.tabby.sa`. Tamara's
  sandbox is `api-sandbox.tamara.co`, the default `TAMARA_BASE_URL`.
- The agents still take card deposits only; a BNPL checkout is started from the booking page.
