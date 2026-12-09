/**
 * payment — nova_backend/app/modules/payment/router.py
 *
 * Deposits, captures and refunds. The Moyasar webhook has no frontend
 * counterpart — it is server-to-server and never called from the browser.
 */
import { http, tenantPath } from './client.js';
import { newIdempotencyKey } from '../utils/idempotency.js';

/**
 * @typedef {'pending'|'processing'|'captured'|'failed'|'refunded'|'partially_refunded'|'cancelled'} PaymentStatus
 */

/**
 * @typedef {Object} Payment
 * @property {string} id
 * @property {string|null} booking_id
 * @property {string} amount
 * @property {string} currency
 * @property {PaymentStatus} status
 * @property {string} gateway
 * @property {string|null} gateway_payment_id
 * @property {boolean} webhook_verified
 * @property {string} refunded_amount
 * @property {string|null} failure_code
 * @property {string|null} captured_at
 * @property {string} created_at
 */

/**
 * Options for Moyasar's Payment Form (`Moyasar.init`), all decided by the
 * server: the form pays exactly this invoice, for exactly this amount.
 * @typedef {Object} PaymentFormConfig
 * @property {string} publishable_api_key Public by design (`pk_…`).
 * @property {string} invoice_id
 * @property {number} amount Integer minor units (halalas for SAR).
 * @property {string} currency
 * @property {string} description
 * @property {string} callback_url Where Moyasar sends the payer afterwards.
 * @property {string|null} [apple_pay_label] Set when Apple Pay is offered: the merchant
 *   name on Apple's payment sheet.
 */

/**
 * @typedef {Object} PaymentIntent
 * @property {Payment} payment
 * @property {PaymentFormConfig|null} checkout The embedded form, when the
 *   deployment has a publishable key: the way to pay when set.
 * @property {string|null} redirect_url Moyasar's hosted page for the same
 *   invoice: the fallback when `checkout` is null.
 */

/**
 * Starts a payment. Idempotency-keyed automatically — a retried intent that
 * opens a second gateway payment is a customer charged twice.
 *
 * `amount`/`currency` are staff-only overrides: a customer must omit both and
 * let the booking's own price and the tenant's deposit policy decide.
 *
 * `method` `tabby` or `tamara` charges the full price in instalments and answers
 * with only `redirect_url`, the provider's page (ADR-0022); `locale` is that
 * page's language.
 * @param {string} tenantId
 * @param {{ bookingId: string, returnUrl: string, metadata?: Record<string, string>|null,
 *   amount?: string|number|null, currency?: string|null, method?: PaymentMethod,
 *   locale?: 'ar'|'en', idempotencyKey?: string }} params
 * @returns {Promise<PaymentIntent>}
 */
export function createPaymentIntent(
	tenantId,
	{
		bookingId,
		returnUrl,
		metadata = null,
		amount = null,
		currency = null,
		method = 'card',
		locale = 'ar',
		idempotencyKey = newIdempotencyKey()
	}
) {
	return http.post(
		tenantPath(tenantId, '/payments/intents'),
		{ booking_id: bookingId, return_url: returnUrl, metadata, amount, currency, method, locale },
		{ idempotencyKey }
	);
}

/**
 * @typedef {'card'|'tabby'|'tamara'} PaymentMethod
 */

/**
 * One way to pay a booking, and what it charges now: the deposit by card (and
 * Apple Pay), the full price in instalments with Tabby or Tamara.
 * @typedef {Object} PaymentOption
 * @property {PaymentMethod} method
 * @property {string} amount
 * @property {string} currency
 * @property {boolean} available False when the deployment has no keys for the
 *   provider, or the amount is outside its limits.
 */

/**
 * @param {string} tenantId @param {string} bookingId
 * @returns {Promise<PaymentOption[]>}
 */
export function listPaymentOptions(tenantId, bookingId) {
	return http.get(tenantPath(tenantId, '/payments/options'), { query: { booking_id: bookingId } });
}

/**
 * Visibility is inherited from the payment's booking.
 * @param {string} tenantId @param {string} paymentId @returns {Promise<Payment>}
 */
export function getPayment(tenantId, paymentId) {
	return http.get(tenantPath(tenantId, `/payments/${paymentId}`));
}

/**
 * Asks Moyasar where a payment stands and records it: what the page a payer
 * returns to from checkout calls. The redirect proves nothing by itself; the
 * server reads Moyasar's own record (status, amount, currency) before
 * confirming anything. Safe to repeat.
 * @param {string} tenantId @param {string} paymentId @returns {Promise<Payment>}
 */
export function syncPayment(tenantId, paymentId) {
	return http.post(tenantPath(tenantId, `/payments/${paymentId}/sync`));
}

/** @param {string} tenantId @param {string} bookingId @returns {Promise<{ items: Payment[], total: number }>} */
export function listPaymentsForBooking(tenantId, bookingId) {
	return http.get(tenantPath(tenantId, '/payments'), { query: { booking_id: bookingId } });
}

/**
 * Refunds a captured payment. Owners and managers only (`refund_payments`),
 * idempotency-keyed — a double-submitted refund is real money leaving twice.
 * @param {string} tenantId
 * @param {string} paymentId
 * @param {{ amount?: string|number|null, reason?: string|null, idempotencyKey?: string }} [params]
 *   Omit `amount` to refund everything still refundable.
 * @returns {Promise<Payment>}
 */
export function refundPayment(
	tenantId,
	paymentId,
	{ amount = null, reason = null, idempotencyKey = newIdempotencyKey() } = {}
) {
	return http.post(
		tenantPath(tenantId, `/payments/${paymentId}/refund`),
		{ amount, reason },
		{ idempotencyKey }
	);
}
