---
title: Accounting — A Salon's Own Books
created: 2026-12-02
project: Nuvyra
type: domain
status: current
tags: [accounting, ledger, vat, zatca, invoices, cash-drawer, expenses]
related_code:
  - nova_backend/app/modules/accounting/__init__.py
  - nova_backend/app/modules/accounting/domain.py
  - nova_backend/app/modules/accounting/chart.py
  - nova_backend/app/modules/accounting/posting.py
  - nova_backend/app/modules/accounting/reports.py
  - nova_backend/app/modules/accounting/invoicing.py
  - nova_backend/app/modules/accounting/zatca.py
  - nova_backend/app/modules/accounting/expenses.py
  - nova_backend/app/modules/accounting/vat.py
  - nova_backend/app/modules/accounting/commissions.py
---

# Accounting — A Salon's Own Books

> [!important] Goal
> A salon on Nuvyra keeps its books in Nuvyra, so the owner does not need an accountant for the
> day-to-day: every sale, payment, expense, payout and Nuvyra charge lands in a double-entry
> ledger by itself, the counter issues ZATCA-compliant simplified tax invoices, and the owner can
> read a profit and loss, a balance sheet, a cash flow statement and the VAT return at any time.

> [!info] Status
> Implemented on 2026-12-02 (ADR-0021). The decisions taken with the product owner are in §1;
> what is not built yet is in §14. Tests: `nova_backend/tests/modules/accounting/`.

Not to be confused with `billing` (docs/11): billing is what a salon owes **Nuvyra**. Accounting
is the salon's own books, in which Nuvyra's charges appear as one more expense.

---

## 1. Scope and decisions

Taken on 2026-12-02:

| Question                        | Decision                                                                                           |
| ------------------------------- | -------------------------------------------------------------------------------------------------- |
| Whose books                     | Each business's own (tenant-owned, per business).                                                  |
| What v1 covers                  | Ledger and statements; sales and cash at the counter; expenses and bills; VAT and tax invoices.    |
| ZATCA                           | Phase 1 (generation) now: TLV QR, gapless numbering, credit notes. Data kept Phase-2-ready.        |
| Staff pay                       | Provider commission per service, with tips. No payroll, GOSI or WPS.                               |
| Nuvyra's netted fees            | Listed on Nuvyra's monthly invoice with VAT, then deducted as already settled (ADR-0009 amendment). |
| Plans                           | The books on every plan; the counter (checkout, cash drawer) needs `pos_and_product_sales`.         |
| Refund after a payout           | Clawed back from the next payouts, the shortfall carried forward.                                  |

Accounting is **opt-in per business**: until `POST …/businesses/{id}/setup`, nothing is posted
for it, and every automatic handler does nothing.

**Setup asks for two things**: the start date and whether the business is VAT-registered. The
books store only what the rest of Nuvyra does not already hold (`accounting_settings`):

- The **seller's name** on invoices is `businesses.name_*`. `legal_name_*` is an optional
  override for a commercial registration under another name. A rename on the storefront
  reaches the next invoice; each issued invoice keeps its own snapshot of the seller, as ZATCA
  requires.
- The **day boundary** (posting dates, "today", the nightly invoicing) is the branches'
  timezone, `locations.timezone`, that of the first branch if they differ, so a branch outside
  Riyadh posts on its own calendar day.
- The **currency** is riyals (`domain.BOOKS_CURRENCY`), like every catalog price.
- The **discount** is the booking's (`bookings.discount_amount`), and an invoice names its
  booking once (`tax_invoices.booking_id`), not on each line.

`AccountingService.find_settings` fills in the name and timezone from the catalog. Migration
`3d4e5f6a7b8c` removed the copies the first version kept.

## 2. The ledger

- **Chart of accounts** (`chart.py`): seeded at setup, Saudi (SOCPA-style) numbering, bilingual.
  Every standard account has a `system_key` that the posting rules use, so renaming an account
  never redirects an automatic entry. Standard accounts can be renamed but not regrouped,
  renumbered or turned off (`system_account_protected`). Expense categories are expense accounts.
- **Journal entries** (`domain.JournalEntry`): at least two lines, debits equal to credits, each
  line a debit or a credit in halalas. Three guards: the domain, a deferred constraint trigger
  (`ck_journal_entries_balanced`, migration `d9e0f1a2b3c4`), and `nova_app` having no UPDATE or
  DELETE on the journal. A correction is a reversal entry.
- **Identity.** `(business, source_type, source_id, kind)` is unique: a redelivered event finds
  the entry it already posted. A reversal's identity is `(reversal, original id, reversal)`, so an
  entry is reversed once. Only manual and opening-balance entries are reversed by hand; the rest
  are corrected through their document (a credit note, a voided expense).
- **Closed periods.** `accounting_settings.lock_date`. A person posting on or before it is refused
  (`period_locked`); an automatic posting moves to the first open day and keeps its real date in
  `source_date`. Closing and reopening are the owner's (`close_books`), and each is recorded in
  `accounting_period_closes` with the trial balance totals at the time and the reason for a reopen.
- **No closing entries.** The balance sheet computes the current year's profit and the earlier
  years' retained earnings from `fiscal_year_start_month`.
- **Opening balances**: one entry on the start date, the difference to 3900 opening balance
  equity. Reverse it to post new figures.

## 3. What posts by itself

Rules are pure functions in `posting.py`, each tested for balance (`test_posting.py`). Handlers
in `app/worker/handlers.py` call `AutomaticPostingService` (`automatic_service.py`).

| Fact                                   | Debit                                              | Credit                                      |
| -------------------------------------- | -------------------------------------------------- | ------------------------------------------- |
| Online deposit captured (Moyasar)      | 1140 Due from Nuvyra                               | 2300 Deposits (net), 2200 Output VAT        |
| Deposit refunded before any sale       | 2300, 2200                                         | 1140                                        |
| Tax invoice issued                     | 1150 Receivables (paid price), 4900 Discounts      | 4100 Revenue (before discount), 2200        |
| Deposit applied to the invoice         | 2300, 2200 (negative adjustment)                   | 1150                                        |
| Cash / card terminal / transfer        | 1110 / 1130 / 1120                                 | 1150                                        |
| Tip                                    | 1110 / 1130                                        | 2410 Tips payable (provider)                |
| Credit note (and its refund)           | 4910 Returns, 2200 (then 1150)                     | 1150 (then cash, card, bank or 1140)        |
| Provider commission                    | 5100 Provider commissions                          | 2400 Commissions payable (provider)         |
| Nuvyra daily payout                    | 1120 Bank, 6320 Fee, 6310 Commission netted        | 1140, 6310 (commission credited back)       |
| Nuvyra monthly invoice                 | 6300, 6310, 6320, 1200 Input VAT                   | 2110 Due to Nuvyra                          |
| Plan paid on Moyasar                   | 6300 (one month) or 1300 Prepaid, 1200             | 1120; a year is released monthly            |
| Expense / bill / bill paid             | Expense or asset, 1200 (when reclaimable)          | Cash, bank, owner, or 2100 Payables         |
| Cash drawer over / short               | 1110 / 7100                                        | 7100 / 1110                                 |
| Cash drop to the bank                  | 1120                                               | 1110                                        |
| VAT return filed / paid                | 2200 / 2220                                        | 1200, 2220 or 1210 / bank                   |

**Tax point.** VAT on a deposit is due when it is received, so it is output VAT at capture; the
invoice takes the deposit's share back off and charges VAT on the whole price.

**Tips** belong to the provider: a liability, never revenue, outside the invoice's VAT totals and
its QR code, paid out with the provider's statement.

## 4. Selling at the counter

`POST /accounting/bookings/{id}/checkout` ends the visit in one transaction: the discount (up to
`staff_discount_limit_pct` for the front desk; more needs `manage_bookkeeping`), completion (which
accrues Nuvyra's commission net of the discount), the invoice, any online deposit, the tenders and
the tips. Cash needs the branch's drawer open; cash over the bill is returned as `change_due`.

- A booking completed without a checkout is invoiced by the nightly
  `invoice_uncollected_completions` (00:30 Riyadh), owed until someone takes payment
  (`POST /accounting/invoices/{id}/payments`).
- A walk-in without a booking is `POST …/businesses/{id}/sales`, at catalog prices.
- `bookings.discount_amount` holds the discount; `BookingFact.price_minor` is now the price after
  it, so analytics revenue nets discounts too.

## 5. Tax invoices and ZATCA Phase 1

`invoicing.py`, `zatca.py`. A document is issued once and never changed (no UPDATE for `nova_app`
on `tax_invoices`, `tax_invoice_lines`, `sale_payments`, `sale_tips`).

- A VAT-registered seller issues a **simplified tax invoice** (B2C) with ZATCA's QR: base64 of
  TLV tags 1–5 (seller name, VAT number, UTC timestamp, total with VAT, VAT). The encoder is
  checked against ZATCA's published sample. A seller that is not registered issues a receipt
  with no VAT and no QR.
- **Numbering** is gapless per business across invoices and credit notes: `document_sequences`
  is locked `FOR UPDATE` while a document is issued, so a rolled-back issue gives its number back.
- **Phase 2 readiness.** Each document keeps a UUID, the counter (ICV), the previous document's
  hash (PIH, starting from ZATCA's seed) and its own hash (`hash_basis = canonical_json_v1`), plus
  empty `zatca_status`, `zatca_xml` and `egs_unit_id`. `series` on the sequence leaves room for a
  counter per invoicing device.
- **Credit notes** have their own number and QR, credit part or all of an invoice (spread over
  its lines, adding up exactly), and optionally hand the money back. An online refund on an
  invoiced booking issues one automatically and refunds through 1140.
- VAT on each line is what is left of its price once the net is rounded, so a line's net and VAT
  always add up to what the customer paid.

## 6. The cash drawer

One open session per branch. Expected cash = float + cash taken + cash tips − cash refunds +
pay-ins − paid-outs − drops to the bank. Closing counts the till (an amount, or SAR notes and
coins) and posts any difference to 7100 cash over and short. A paid-out is posted to the expense
account chosen; a pay-in comes from the owner's capital unless another account is chosen.

## 7. Expenses and bills

`expenses.py`, `expense_service.py`. An expense goes to the account it belongs in (an expense, or
an asset it buys, such as equipment, which is an investing cash flow). It is paid at once from
cash, the bank or the owner, or owed to the supplier (2100) as a bill and paid later.

**Input VAT** is reclaimed only when ZATCA allows it: the business is VAT registered on the
expense's date, the supplier has a VAT number, and the supplier's invoice number is given.
Otherwise the VAT is part of the cost.

Receipt photos are re-encoded and stored like business photos (ADR-0013) and read with the bearer
token. Recurring expenses (monthly, quarterly, yearly) are posted by the daily
`post_recurring_expenses` (02:30 UTC), each occurrence once. A bill with payments cannot be voided.

## 8. The VAT return

`vat.py`, `vat_service.py`. Every posting rule tags the lines the return reads: `tax_code` and
`tax_role` (`base` or `tax`). The return sums them for a period: sales on revenue and liability
accounts (a deposit is a sale in advance), purchases on expense and asset accounts; credit notes
and reversals are the adjustments. The boxes follow ZATCA's form (1–16; the zero-rated, exempt,
export and import boxes stay at zero for a salon).

Filing (owner only) keeps the boxes as a snapshot, posts the settlement into 2220 VAT payable or
1210 VAT refundable, and closes the books through the period's end. A credit carried in 1210 is
used by the next return. `GET …/vat/threshold` compares the last 12 months' revenue with SAR
187,500 (voluntary) and 375,000 (mandatory).

## 9. Provider commission

`commissions.py`, `commission_service.py`. Rules per provider (a percent of the line's net, or a
fixed amount per service), with per-service overrides and an effective date, so each sale is
priced by the rule in force on its day. Commission accrues as each invoice is issued; a credit
note gives back the same share of what it credits. A payout pays everything owed through a date,
commission and tips, and each item is paid once (unique indexes on the payout's items).

## 10. Statements

`reports.py` (pure) over SQL sums in `repository.ReportRepository` (ADR-0020: numbers from SQL):
trial balance, profit and loss (optionally one branch), balance sheet (asserts it balances), cash
flow by the direct method (per entry, so moving cash between the business's own accounts nets to
zero), general ledger with a running balance, expenses by category, sales summary, provider
commissions. Each statement has a CSV export, UTF-8 with a byte-order mark so Excel shows Arabic.

## 11. Who may do what

| Permission           | Roles                          | What it opens                                                      |
| -------------------- | ------------------------------ | ------------------------------------------------------------------ |
| `take_payments`      | owner, manager, receptionist   | Checkout, payments, the cash drawer, one invoice at a time         |
| `refund_payments`    | owner, manager                 | Credit notes                                                       |
| `view_financials`    | owner, manager                 | Every report, the journal, expenses, invoices, VAT                 |
| `manage_bookkeeping` | owner, manager                 | Setup, settings, accounts, journal, expenses, suppliers, commission |
| `close_books`        | owner                          | Closing and reopening periods, filing a VAT return                 |

`tests/test_route_guards.py` pins each accounting route's permission; `tests/test_role_permissions.py`
drives a sample of them as each role.

## 12. The accountant agent

The Accountant (docs/13 §4.3) reads the books through seven read-only tools in
`ai_agents/tools/accountant.py`: profit and loss, balance sheet, cash position, VAT return,
expenses by category, sales summary and provider commissions. It never posts; an expense the owner
describes goes into `suggested_actions`. A business without books answers `not_set_up`.

## 13. In the web app

- **`/app/accounting`** (`view_financials`): setup until the books exist (the start date and
  VAT, with the CR, a legal name and the national address folded away as optional), then the
  everyday tabs: overview, sales (with the printable receipt and its QR), expenses, staff pay
  (commissions), reports with CSV export, and VAT once the business is registered (until then
  the overview shows the registration threshold). The journal, the chart of accounts and the
  settings sit apart, "For your accountant" (`components/accounting/AccountingNav.svelte`,
  `routes/app/accounting/`).
- **Forms ask only what they cannot guess** (`components/accounting/MoreFields.svelte` folds
  the rest away with its default): an expense is an amount, what for, a category and where it
  was paid from ("not paid yet" makes it a bill), with the date, supplier, invoice number and VAT
  folded; a supplier is one name (the server uses it in both languages); checkout folds the
  discount and a card's approval code; closing the drawer takes one counted amount, notes and
  coins optional, and asks why only when the count differs; voiding and reopening ask for the
  reason only once pressed.
- **`/app/cash-drawer`** (`take_payments`): open, move cash, count and close.
- **The bookings day sheet** offers "Check out" (`components/accounting/CheckoutModal.svelte`)
  to anyone with `take_payments` once the books are set up, and "Payment and receipt" on a
  completed visit.

## 14. Not built yet, and open questions

- **ZATCA Phase 2** (integration): CSID onboarding, UBL 2.1 XML, the cryptographic stamp and
  reporting to ZATCA's API. A business already notified for an integration wave is not compliant
  with Phase 1 alone.
- **To confirm with a Saudi accountant:** the tax point on deposits (§3), tips outside VAT (§3),
  and `billing.commission_base` dividing by 1.15 for a seller who is not VAT registered.
- **Not in v1:** payroll and GOSI, retail stock and cost of goods, depreciation schedules, bank
  feeds and reconciliation, multi-currency, a backfill of history before the books' start date,
  and the opening-balance suggestion from Nuvyra's own records.
- **Partial online refunds** of a deposit later applied can leave a halala of rounding on 2300.
