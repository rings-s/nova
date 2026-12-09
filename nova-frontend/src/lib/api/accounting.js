/**
 * A salon's own books — nova_backend/app/modules/accounting (docs/16).
 *
 * Amounts are decimal strings on the wire; format them with `utils/money.js`
 * and never do arithmetic on them beyond display. Retryable creates send an
 * idempotency key, so a double tap posts once.
 */
import { http, tenantPath } from './client.js';
import { newIdempotencyKey } from '../utils/idempotency.js';

/** @param {string} tenantId @param {string} businessId @param {string} [suffix] */
const books = (tenantId, businessId, suffix = '') =>
	tenantPath(tenantId, `/accounting/businesses/${businessId}${suffix}`);
/** @param {string} tenantId @param {string} suffix */
const acc = (tenantId, suffix) => tenantPath(tenantId, `/accounting${suffix}`);

/**
 * @typedef {Object} BooksSettings
 * @property {string} id
 * @property {string} business_id
 * @property {string} books_start_date
 * @property {string} currency
 * @property {string} timezone
 * @property {number} fiscal_year_start_month
 * @property {string|null} legal_name_en Only when the registered name differs from the business's.
 * @property {string|null} legal_name_ar
 * @property {string} seller_name_en The name invoices carry: the legal name, else the business's.
 * @property {string} seller_name_ar
 * @property {string|null} cr_number
 * @property {boolean} vat_registered
 * @property {string|null} vat_number
 * @property {string|null} vat_effective_from
 * @property {'monthly'|'quarterly'} vat_filing_frequency
 * @property {string|null} building_number
 * @property {string|null} street
 * @property {string|null} district
 * @property {string|null} city
 * @property {string|null} postal_code
 * @property {string|null} additional_number
 * @property {string} invoice_prefix
 * @property {string} credit_note_prefix
 * @property {string|null} lock_date
 * @property {string} staff_discount_limit_pct
 */

/**
 * @typedef {Object} BooksStatus
 * @property {boolean} set_up
 * @property {boolean} vat_registered
 * @property {string|null} discount_limit_pct
 * @property {string|null} lock_date
 */

/**
 * @typedef {'current_asset'|'non_current_asset'|'current_liability'|'non_current_liability'|'equity'|'revenue'|'contra_revenue'|'cost_of_services'|'operating_expense'|'other_expense'} AccountGroup
 * @typedef {Object} LedgerAccount
 * @property {string} id
 * @property {string} code
 * @property {string} name_en
 * @property {string} name_ar
 * @property {AccountGroup} group
 * @property {'asset'|'liability'|'equity'|'revenue'|'expense'} account_type
 * @property {string|null} system_key
 * @property {boolean} is_system
 * @property {boolean} is_cash
 * @property {boolean} is_active
 * @property {string|null} description
 */

/**
 * @typedef {Object} JournalLine
 * @property {string} account_id
 * @property {string} debit
 * @property {string} credit
 * @property {string|null} memo
 * @property {string|null} [tax_code]
 * @property {string|null} [tax_role]
 * @typedef {Object} JournalEntry
 * @property {string} id
 * @property {string} posting_date
 * @property {string|null} source_date
 * @property {string} source_type
 * @property {string} kind
 * @property {string|null} memo
 * @property {string} currency
 * @property {string} cash_flow_activity
 * @property {string|null} reverses_entry_id
 * @property {boolean} reversed
 * @property {string} total
 * @property {string} created_at
 * @property {JournalLine[]} lines
 */

/**
 * @typedef {Object} ReportRow
 * @property {string} account_id
 * @property {string} code
 * @property {string} name_en
 * @property {string} name_ar
 * @property {string} amount
 * @typedef {Object} ReportSection
 * @property {string} key
 * @property {string} title_en
 * @property {string} title_ar
 * @property {ReportRow[]} rows
 * @property {string} total
 */

/**
 * @typedef {Object} InvoiceLine
 * @property {string} description_en
 * @property {string} description_ar
 * @property {number} quantity
 * @property {string} unit_price
 * @property {string} discount
 * @property {string} net
 * @property {string} vat_rate
 * @property {string} vat
 * @property {string} total
 * @property {string|null} provider_id
 * @typedef {Object} SalesDocument
 * @property {string} id
 * @property {'invoice'|'credit_note'} doc_type
 * @property {boolean} is_simplified_tax_invoice
 * @property {string} number
 * @property {number} icv
 * @property {string} uuid
 * @property {string} issued_at
 * @property {string} issue_date
 * @property {{ name_en: string, name_ar: string, vat_registered: boolean, vat_number: string|null, cr_number: string|null, address: string|null }} seller
 * @property {InvoiceLine[]} lines
 * @property {string} subtotal
 * @property {string} discount_total
 * @property {string} vat_total
 * @property {string} total
 * @property {string} currency
 * @property {string|null} qr
 * @property {string|null} booking_id
 * @property {string|null} customer_name
 * @property {string|null} original_invoice_id
 * @property {string|null} credit_reason
 * @typedef {Object} InvoiceView
 * @property {SalesDocument} document
 * @property {{ id: string, tender: string, kind: string, amount: string, reference: string|null, received_at: string }[]} payments
 * @property {{ id: string, provider_id: string|null, tender: string, amount: string }[]} tips
 * @property {SalesDocument[]} credit_notes
 * @property {string} paid
 * @property {string} refunded
 * @property {string} credited
 * @property {string} tips_total
 * @property {string} balance
 * @property {string} outstanding
 */

/**
 * @typedef {'cash'|'card_terminal'|'bank_transfer'} CounterTender
 * @typedef {{ tender: CounterTender, amount: string, reference?: string|null }} TenderIn
 * @typedef {{ tender: CounterTender, amount: string, provider_id?: string|null }} TipIn
 * @typedef {Object} CheckoutQuote
 * @property {string} booking_id
 * @property {string} status
 * @property {InvoiceLine[]} lines
 * @property {boolean} vat_applies
 * @property {string} total
 * @property {string} deposits
 * @property {string} to_pay
 * @property {string} discount
 * @property {string} discount_limit_pct
 * @property {string|null} invoice_id
 * @typedef {{ invoice: InvoiceView, change_due: string }} CheckoutResult
 */

/**
 * @typedef {Object} CashDrawer
 * @property {string} id
 * @property {string} location_id
 * @property {'open'|'closed'} status
 * @property {string} opened_at
 * @property {string} opening_float
 * @property {string} expected
 * @property {string|null} counted_amount
 * @property {string|null} difference
 * @property {string|null} closed_at
 * @property {string|null} note
 * @property {Record<string, string>} totals
 * @property {{ id: string, kind: string, amount: string, memo: string|null, moved_at: string }[]} movements
 */

/**
 * @typedef {Object} Supplier
 * @property {string} id
 * @property {string} name_en
 * @property {string} name_ar
 * @property {string|null} vat_number
 * @property {string|null} cr_number
 * @property {string|null} phone
 * @property {string|null} email
 * @property {boolean} is_active
 * @property {boolean} vat_registered
 * @typedef {Object} Expense
 * @property {string} id
 * @property {string} expense_date
 * @property {string} account_id
 * @property {string} description
 * @property {string} total
 * @property {string} vat
 * @property {boolean} vat_reclaimable
 * @property {string} net
 * @property {string|null} supplier_id
 * @property {string|null} supplier_invoice_number
 * @property {string|null} due_date
 * @property {string|null} paid_from_account_id
 * @property {'recorded'|'voided'} status
 * @property {string|null} recurring_id
 * @property {string|null} void_reason
 * @property {string} unpaid
 * @typedef {Expense & { payments: { id: string, amount: string, paid_on: string, reference: string|null }[], receipts: { id: string, width: number, height: number }[] }} ExpenseDetail
 * @typedef {Object} RecurringExpense
 * @property {string} id
 * @property {string} account_id
 * @property {string} description
 * @property {string} total
 * @property {'monthly'|'quarterly'|'yearly'} frequency
 * @property {string} next_run_on
 * @property {string|null} end_on
 * @property {boolean} active
 */

/**
 * @typedef {{ number: number, label_en: string, label_ar: string, amount: string, adjustment: string, vat: string }} VatBox
 * @typedef {Object} VatPreview
 * @property {string} period_start
 * @property {string} period_end
 * @property {VatBox[]} boxes
 * @property {string} output_vat
 * @property {string} input_vat
 * @property {string} net_vat
 * @property {string} credit_brought
 * @property {string} payable
 * @property {string} carried_forward
 * @typedef {Object} VatReturn
 * @property {string} id
 * @property {string} period_start
 * @property {string} period_end
 * @property {'filed'|'paid'} status
 * @property {string} payable
 * @property {string} carried_forward
 * @property {string} filed_at
 * @property {string|null} paid_at
 */

// --- setup and settings ---------------------------------------------------------

/** @param {string} tenantId @param {string} businessId @returns {Promise<BooksStatus>} */
export function getBooksStatus(tenantId, businessId) {
	return http.get(books(tenantId, businessId, '/books-status'));
}
/** @param {string} tenantId @param {string} businessId @returns {Promise<BooksSettings>} */
export function getBooksSettings(tenantId, businessId) {
	return http.get(books(tenantId, businessId, '/settings'));
}
/** @param {string} tenantId @param {string} businessId @param {Partial<BooksSettings>} body @returns {Promise<BooksSettings>} */
export function setUpBooks(tenantId, businessId, body) {
	return http.post(books(tenantId, businessId, '/setup'), body);
}
/** @param {string} tenantId @param {string} businessId @param {Partial<BooksSettings>} body @returns {Promise<BooksSettings>} */
export function updateBooksSettings(tenantId, businessId, body) {
	return http.patch(books(tenantId, businessId, '/settings'), body);
}

// --- chart and journal ----------------------------------------------------------

/** @param {string} tenantId @param {string} businessId @returns {Promise<{ items: LedgerAccount[] }>} */
export function listAccounts(tenantId, businessId) {
	return http.get(books(tenantId, businessId, '/accounts'));
}
/** @param {string} tenantId @param {string} businessId @param {{ code: string, name_en: string, name_ar: string, group: AccountGroup, is_cash?: boolean }} body @returns {Promise<LedgerAccount>} */
export function createAccount(tenantId, businessId, body) {
	return http.post(books(tenantId, businessId, '/accounts'), body);
}
/** @param {string} tenantId @param {string} accountId @param {Partial<LedgerAccount>} body @returns {Promise<LedgerAccount>} */
export function updateAccount(tenantId, accountId, body) {
	return http.patch(acc(tenantId, `/accounts/${accountId}`), body);
}
/**
 * @param {string} tenantId @param {string} businessId
 * @param {{ date_from?: string, date_to?: string, source_type?: string, account_id?: string, limit?: number, offset?: number }} [query]
 * @returns {Promise<{ items: JournalEntry[] }>}
 */
export function listJournal(tenantId, businessId, query = {}) {
	return http.get(books(tenantId, businessId, '/journal-entries'), { query });
}
/**
 * @param {string} tenantId @param {string} businessId
 * @param {{ posting_date: string, memo: string, cash_flow_activity?: string, lines: { account_id: string, debit?: string, credit?: string, memo?: string|null }[] }} body
 * @returns {Promise<JournalEntry>}
 */
export function postJournalEntry(tenantId, businessId, body) {
	return http.post(books(tenantId, businessId, '/journal-entries'), body, {
		idempotencyKey: newIdempotencyKey()
	});
}
/** @param {string} tenantId @param {string} entryId @param {{ posting_date?: string|null, memo?: string|null }} [body] @returns {Promise<JournalEntry>} */
export function reverseJournalEntry(tenantId, entryId, body = {}) {
	return http.post(acc(tenantId, `/journal-entries/${entryId}/reverse`), body);
}
/** @param {string} tenantId @param {string} businessId @param {{ account_id: string, debit?: string, credit?: string }[]} lines @returns {Promise<JournalEntry>} */
export function postOpeningBalances(tenantId, businessId, lines) {
	return http.post(
		books(tenantId, businessId, '/opening-balances'),
		{ lines },
		{ idempotencyKey: newIdempotencyKey() }
	);
}

// --- periods --------------------------------------------------------------------

/** @param {string} tenantId @param {string} businessId */
export function listPeriodCloses(tenantId, businessId) {
	return http.get(books(tenantId, businessId, '/periods'));
}
/** @param {string} tenantId @param {string} businessId @param {string} through */
export function closePeriod(tenantId, businessId, through) {
	return http.post(books(tenantId, businessId, '/periods/close'), { through });
}
/** @param {string} tenantId @param {string} businessId @param {{ to: string|null, reason: string }} body @returns {Promise<BooksSettings>} */
export function reopenPeriod(tenantId, businessId, body) {
	return http.post(books(tenantId, businessId, '/periods/reopen'), body);
}

// --- reports --------------------------------------------------------------------

/**
 * @typedef {'trial-balance'|'profit-and-loss'|'balance-sheet'|'cash-flow'|'general-ledger'} ReportName
 * @param {string} tenantId @param {string} businessId @param {ReportName} report
 * @param {Record<string, string|undefined>} query
 * @returns {Promise<any>}
 */
export function getReport(tenantId, businessId, report, query) {
	return http.get(books(tenantId, businessId, `/reports/${report}`), { query });
}
/**
 * The report as CSV, saved by the browser.
 * @param {string} tenantId @param {string} businessId @param {ReportName} report
 * @param {Record<string, string|undefined>} query
 */
export async function downloadReport(tenantId, businessId, report, query) {
	const { blob, filename } = await http.download(
		books(tenantId, businessId, `/reports/${report}/export`),
		{ query }
	);
	const url = URL.createObjectURL(blob);
	const link = document.createElement('a');
	link.href = url;
	link.download = filename ?? `${report}.csv`;
	link.click();
	setTimeout(() => URL.revokeObjectURL(url), 1000);
}
/** @param {string} tenantId @param {string} businessId @param {{ date_from: string, date_to: string }} query */
export function getSalesSummary(tenantId, businessId, query) {
	return http.get(books(tenantId, businessId, '/reports/sales-summary'), { query });
}
/** @param {string} tenantId @param {string} businessId @param {{ date_from: string, date_to: string }} query */
export function getExpensesByCategory(tenantId, businessId, query) {
	return http.get(books(tenantId, businessId, '/reports/expenses-by-category'), { query });
}

// --- the counter ----------------------------------------------------------------

/** @param {string} tenantId @param {string} bookingId @returns {Promise<CheckoutQuote>} */
export function getCheckoutQuote(tenantId, bookingId) {
	return http.get(acc(tenantId, `/bookings/${bookingId}/checkout`));
}
/**
 * @param {string} tenantId @param {string} bookingId
 * @param {{ discount?: string, tenders?: TenderIn[], tips?: TipIn[] }} body
 * @returns {Promise<CheckoutResult>}
 */
export function checkOutBooking(tenantId, bookingId, body) {
	return http.post(acc(tenantId, `/bookings/${bookingId}/checkout`), body, {
		idempotencyKey: newIdempotencyKey()
	});
}
/** @param {string} tenantId @param {string} documentId @param {{ tenders: TenderIn[], tips?: TipIn[] }} body @returns {Promise<CheckoutResult>} */
export function takeInvoicePayment(tenantId, documentId, body) {
	return http.post(acc(tenantId, `/invoices/${documentId}/payments`), body, {
		idempotencyKey: newIdempotencyKey()
	});
}
/** @param {string} tenantId @param {string} documentId @returns {Promise<InvoiceView>} */
export function getSalesDocument(tenantId, documentId) {
	return http.get(acc(tenantId, `/invoices/${documentId}`));
}
/**
 * @param {string} tenantId @param {string} documentId
 * @param {{ amount: string, reason: string, refund_tender?: CounterTender|null }} body
 * @returns {Promise<InvoiceView>}
 */
export function issueCreditNote(tenantId, documentId, body) {
	return http.post(acc(tenantId, `/invoices/${documentId}/credit-notes`), body, {
		idempotencyKey: newIdempotencyKey()
	});
}
/**
 * @param {string} tenantId @param {string} businessId
 * @param {{ date_from?: string, date_to?: string, doc_type?: 'invoice'|'credit_note', limit?: number, offset?: number }} [query]
 * @returns {Promise<{ items: SalesDocument[] }>}
 */
export function listSalesDocuments(tenantId, businessId, query = {}) {
	return http.get(books(tenantId, businessId, '/invoices'), { query });
}
/** @param {string} tenantId @param {string} businessId @returns {Promise<{ items: InvoiceView[] }>} */
export function listUnpaidInvoices(tenantId, businessId) {
	return http.get(books(tenantId, businessId, '/invoices/unpaid'));
}

// --- the cash drawer --------------------------------------------------------------

/** @param {string} tenantId @param {string} businessId @param {string} locationId @returns {Promise<CashDrawer|null>} */
export function getCurrentDrawer(tenantId, businessId, locationId) {
	return http.get(books(tenantId, businessId, '/cash-drawers/current'), {
		query: { location_id: locationId }
	});
}
/** @param {string} tenantId @param {string} businessId @param {{ location_id: string, opening_float: string }} body @returns {Promise<CashDrawer>} */
export function openDrawer(tenantId, businessId, body) {
	return http.post(books(tenantId, businessId, '/cash-drawers'), body);
}
/**
 * @param {string} tenantId @param {string} drawerId
 * @param {{ kind: 'drop_to_bank'|'paid_out'|'pay_in', amount: string, account_id?: string|null, memo?: string|null }} body
 * @returns {Promise<CashDrawer>}
 */
export function moveDrawerCash(tenantId, drawerId, body) {
	return http.post(acc(tenantId, `/cash-drawers/${drawerId}/movements`), body);
}
/** @param {string} tenantId @param {string} drawerId @param {{ counted?: string|null, denominations?: Record<string, number>|null, note?: string|null }} body @returns {Promise<CashDrawer>} */
export function closeDrawer(tenantId, drawerId, body) {
	return http.post(acc(tenantId, `/cash-drawers/${drawerId}/close`), body);
}
/** @param {string} tenantId @param {string} businessId @returns {Promise<{ items: CashDrawer[] }>} */
export function listDrawers(tenantId, businessId) {
	return http.get(books(tenantId, businessId, '/cash-drawers'));
}

// --- expenses -------------------------------------------------------------------

/** @param {string} tenantId @param {string} businessId @returns {Promise<{ items: Supplier[] }>} */
export function listSuppliers(tenantId, businessId) {
	return http.get(books(tenantId, businessId, '/suppliers'));
}
/** @param {string} tenantId @param {string} businessId @param {Partial<Supplier>} body @returns {Promise<Supplier>} */
export function createSupplier(tenantId, businessId, body) {
	return http.post(books(tenantId, businessId, '/suppliers'), body);
}
/** @param {string} tenantId @param {string} businessId @param {{ unpaid_only?: boolean, date_from?: string, date_to?: string, limit?: number, offset?: number }} [query] @returns {Promise<{ items: Expense[] }>} */
export function listExpenses(tenantId, businessId, query = {}) {
	return http.get(books(tenantId, businessId, '/expenses'), { query });
}
/** @param {string} tenantId @param {string} businessId @param {Record<string, unknown>} body @returns {Promise<ExpenseDetail>} */
export function recordExpense(tenantId, businessId, body) {
	return http.post(books(tenantId, businessId, '/expenses'), body, {
		idempotencyKey: newIdempotencyKey()
	});
}
/** @param {string} tenantId @param {string} expenseId @returns {Promise<ExpenseDetail>} */
export function getExpense(tenantId, expenseId) {
	return http.get(acc(tenantId, `/expenses/${expenseId}`));
}
/** @param {string} tenantId @param {string} expenseId @param {{ amount: string, paid_from_account_id: string, paid_on: string, reference?: string|null }} body @returns {Promise<ExpenseDetail>} */
export function payExpense(tenantId, expenseId, body) {
	return http.post(acc(tenantId, `/expenses/${expenseId}/payments`), body, {
		idempotencyKey: newIdempotencyKey()
	});
}
/** @param {string} tenantId @param {string} expenseId @param {string} reason @returns {Promise<ExpenseDetail>} */
export function voidExpense(tenantId, expenseId, reason) {
	return http.post(acc(tenantId, `/expenses/${expenseId}/void`), { reason });
}
/** @param {string} tenantId @param {string} expenseId @param {File} file */
export function uploadExpenseReceipt(tenantId, expenseId, file) {
	return http.post(acc(tenantId, `/expenses/${expenseId}/receipts`), file);
}
/** @param {string} tenantId @param {string} receiptId @param {'large'|'thumb'} variant @returns {Promise<string>} An object URL. */
export async function receiptImageUrl(tenantId, receiptId, variant = 'thumb') {
	const { blob } = await http.download(acc(tenantId, `/expense-receipts/${receiptId}/${variant}`));
	return URL.createObjectURL(blob);
}
/** @param {string} tenantId @param {string} businessId @returns {Promise<{ items: RecurringExpense[] }>} */
export function listRecurringExpenses(tenantId, businessId) {
	return http.get(books(tenantId, businessId, '/recurring-expenses'));
}
/** @param {string} tenantId @param {string} businessId @param {Record<string, unknown>} body @returns {Promise<RecurringExpense>} */
export function createRecurringExpense(tenantId, businessId, body) {
	return http.post(books(tenantId, businessId, '/recurring-expenses'), body);
}
/** @param {string} tenantId @param {string} recurringId @param {{ active?: boolean, total?: string, end_on?: string|null }} body @returns {Promise<RecurringExpense>} */
export function updateRecurringExpense(tenantId, recurringId, body) {
	return http.patch(acc(tenantId, `/recurring-expenses/${recurringId}`), body);
}

// --- VAT ------------------------------------------------------------------------

/** @param {string} tenantId @param {string} businessId @param {string} periodStart @returns {Promise<VatPreview>} */
export function previewVatReturn(tenantId, businessId, periodStart) {
	return http.get(books(tenantId, businessId, '/vat/returns/preview'), {
		query: { period_start: periodStart }
	});
}
/** @param {string} tenantId @param {string} businessId @returns {Promise<{ items: VatReturn[] }>} */
export function listVatReturns(tenantId, businessId) {
	return http.get(books(tenantId, businessId, '/vat/returns'));
}
/** @param {string} tenantId @param {string} businessId @param {string} periodStart @returns {Promise<VatReturn>} */
export function fileVatReturn(tenantId, businessId, periodStart) {
	return http.post(books(tenantId, businessId, '/vat/returns'), { period_start: periodStart });
}
/** @param {string} tenantId @param {string} returnId @param {{ paid_on: string, paid_from_account_id: string }} body @returns {Promise<VatReturn>} */
export function payVatReturn(tenantId, returnId, body) {
	return http.post(acc(tenantId, `/vat/returns/${returnId}/payment`), body);
}
/** @param {string} tenantId @param {string} businessId @returns {Promise<{ taxable_supplies: string, voluntary_threshold: string, mandatory_threshold: string, status: 'below'|'voluntary'|'mandatory', vat_registered: boolean }>} */
export function getVatThreshold(tenantId, businessId) {
	return http.get(books(tenantId, businessId, '/vat/threshold'));
}

// --- provider commission ------------------------------------------------------------

/** @param {string} tenantId @param {string} businessId @param {string} providerId */
export function listCommissionRules(tenantId, businessId, providerId) {
	return http.get(books(tenantId, businessId, `/providers/${providerId}/commission-rules`));
}
/**
 * @param {string} tenantId @param {string} businessId @param {string} providerId
 * @param {{ effective_from: string, rules: { basis: 'percent_of_net'|'fixed_per_service', service_id?: string|null, rate_pct?: string|null, fixed_amount?: string|null }[] }} body
 */
export function setCommissionRules(tenantId, businessId, providerId, body) {
	return http.put(books(tenantId, businessId, `/providers/${providerId}/commission-rules`), body);
}
/** @param {string} tenantId @param {string} businessId @param {string} providerId @param {string} through */
export function getProviderStatement(tenantId, businessId, providerId, through) {
	return http.get(books(tenantId, businessId, '/provider-statements'), {
		query: { provider_id: providerId, through }
	});
}
/** @param {string} tenantId @param {string} businessId @param {{ provider_id: string, through: string, paid_from_account_id: string, paid_on: string }} body */
export function payProvider(tenantId, businessId, body) {
	return http.post(books(tenantId, businessId, '/provider-payouts'), body, {
		idempotencyKey: newIdempotencyKey()
	});
}
/** @param {string} tenantId @param {string} businessId */
export function listProviderPayouts(tenantId, businessId) {
	return http.get(books(tenantId, businessId, '/provider-payouts'));
}
