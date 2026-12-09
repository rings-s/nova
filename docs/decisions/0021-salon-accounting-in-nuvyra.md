# 0021 — A Salon's Books Inside Nuvyra

## Status

Accepted — 2026-12-02. Design and behaviour: docs/16. Amends ADR-0009 (see its 2026-12-02
amendment), docs/11 §8, and docs/13 §4.3 (the accountant now reads the books).

## Context

The product owner asked for accounting complete enough that a salon does not hire an accountant
for the day-to-day. Nuvyra recorded only two kinds of money: online deposits through Moyasar
(`payment`) and what a salon owes Nuvyra (`billing`). Most of a salon's revenue, paid at the
counter, appeared nowhere; neither did expenses, VAT on the salon's own sales, tax invoices,
staff commission or any statement. The accountant agent could explain Nuvyra's invoices but not
whether the salon made a profit.

## Decision

1. **A new bounded context, `accounting`, owns the salon's books.** It depends on the booking,
   payment, billing and catalog services and nothing depends on it, so the money modules stay as
   they were and the books are a reader of their facts (domain events) plus the owner of the
   counter.
2. **Double-entry, append-only, balanced at three levels** (the domain, a deferred constraint
   trigger, and no UPDATE or DELETE for the app role). A correction is a reversal or a document
   that cancels another; nothing is edited.
3. **Money taken at the counter belongs to accounting, not `payment`.** `payments` means money
   that went through Nuvyra's Moyasar account: the payout, analytics' "collected" and gateway
   refunds depend on that meaning. A cash row there would be paid out by Nuvyra and refunded
   through Moyasar.
4. **Automatic postings are idempotent by the entry's source key**, and do nothing for a business
   that has not set up its books.
5. **ZATCA Phase 1 now, Phase 2 later, without a migration.** The invoice keeps UUID, ICV, PIH and
   its own hash; numbering is gapless under a row lock.
6. **Reports are SQL sums and pure arithmetic** (ADR-0020's rule), not pandas: the figures are
   exact decimals and every statement is testable without a database.
7. **Tips are a liability to the provider**, outside VAT; **deposits carry VAT when received**.

## Consequences

- Three permissions were added: `take_payments` (the receptionist holds it), `manage_bookkeeping`
  and `close_books`.
- Two defects outside accounting were found and fixed while building it: the outbox could not
  serialise a `date` (no monthly invoice or payout could ever commit), and the constraint-name
  mapping in `app/db/errors.py` read psycopg's attribute only, so under asyncpg every name-based
  mapping fell back to a generic code.
- The billing payout and invoice changed (ADR-0009 amendment): each commission line is collected
  once, refunds after payout are clawed back, and netted fees carry VAT on the monthly invoice.
- `bookings.discount_amount` is new; `BookingFact.price_minor` is the price after the discount.
- The admin console cannot edit the append-only tables (`admin/domain.READ_ONLY_TABLES`).
- Not built: ZATCA Phase 2, payroll, stock and cost of goods, bank reconciliation (docs/16 §14).

## Alternatives considered

**Integrate an external accounting product** (Qoyod, Zoho Books, Daftra) — rejected for v1: the
owner wanted no second system, and every fact is already in Nuvyra. An export remains possible:
every statement has a CSV.

**Post a sale's invoice when the booking completes** — rejected: the discount and the tenders are
known only at checkout, and an invoice cannot be edited once issued. The nightly sweep invoices
what nobody checked out.

**Single-entry cash book** — rejected: it cannot produce a balance sheet, track what customers and
suppliers owe, or reconcile Nuvyra's payouts, which net fees and commission against takings.
