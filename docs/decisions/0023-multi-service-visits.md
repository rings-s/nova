# 0023 — Multi-Service Visits

## Status

Accepted — 2026-12-09.

## Context

A salon customer rarely wants one thing: a cut and a colour, a manicure then a pedicure. Booking
them one at a time means two searches, two payments and two confirmations, and no guarantee the
second fits straight after the first. A premium booking flow books them as one visit.

## Decision

1. **A visit is a group of ordinary bookings.** `bookings.visit_id` (shared by the legs) and
   `visit_position` (0, 1, …), migration `5f6a7b8c9d0e`, with a check that both are set or
   neither. No new table: the overlap constraint, holds, commission, reviews, tickets and RLS keep
   working per leg, and a visit is 2 to 4 services at one branch.
2. **Back to back, any qualified provider.** `domain.chain_visit_slots` (pure) builds every start
   time at which each leg starts the moment the one before ends. For each leg it prefers the
   provider who did the previous one, so the customer can stay in one chair, then the lowest id,
   so answers are deterministic; a pinned provider per leg is honoured.
   `BookingService.availability_for_visit` feeds it per-leg availability, each leg's window shifted
   by the durations before it (same width, inside the horizon).
   `GET /discovery/businesses/{slug}/visits/availability?service_ids=…` is the public route, capped
   and rate-limited like single-service availability, with signed `slot_id`s per leg.
3. **Every leg or none.** `POST /tenants/{id}/bookings/visits` (idempotency-keyed) goes through
   `BookingService.create_visit`, which checks the legs follow without a gap (`invalid_visit`),
   locks every leg's provider calendar in a fixed order (no deadlock between two visits), and
   creates each leg through `create`, so each is checked like a single booking. The first leg
   decides the source (and spends any referral); the others share it. A failing leg raises, and the
   request's transaction takes the earlier legs with it. `GET …/visits/{id}` and
   `POST …/visits/{id}/cancel` read and cancel the whole visit.
4. **One payment.** An intent for any leg prices the whole visit: the deposit policy on the legs'
   total for card, the full total for Tabby and Tamara (ADR-0022), one instalment line per leg.
   `capture` confirms every waiting leg; `create_intent` moves every draft leg to
   `pending_payment`.
5. **One message.** `BookingConfirmed` carries `visit_id`/`visit_position`, and the WhatsApp
   confirmation is sent only for the first leg. Sara's reminder calls ring once per visit, for the
   first leg.
6. **Accounting: one invoice per leg, sharing the visit's payment.** The online payment sits on the
   first leg. `SalesService._deposits` reads payments across the visit's legs, so each leg's
   checkout applies what earlier legs left, never more than that invoice's balance. One tax invoice
   per visit would need a visit link on the append-only ZATCA tables (`tax_invoices.booking_id`
   is single, and line-level booking ids were removed); that is left for a later decision.

## Consequences

- New error code `invalid_visit` (422).
- The booking page has "Add to this visit": up to three more services at the same branch, the
  calendar then shows visit start times (named stylists in order), and one confirmation books
  every leg. Staff see a "Visit · part n" badge on each leg's card.
- Not yet: AI agents book single services only (docs/13); there are no visit holds (the web flow
  books with signed slots, as for one service); the staff calendar does not draw the legs as
  one block; a refund on a visit's payment reverses commission and credits an invoice on the
  first leg only.
