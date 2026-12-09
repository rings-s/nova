/**
 * Dates and amounts for the accounting pages. Dates are `YYYY-MM-DD` strings
 * in the browser's own day, which for a salon's owner is the salon's day.
 * Amounts stay strings for the API; `toCents`/`fromCents` exist only to add up
 * what a form shows (change due, a split payment), never to round money the
 * server will store.
 */

/** @param {Date} date */
export function isoDay(date) {
	const y = date.getFullYear();
	const m = String(date.getMonth() + 1).padStart(2, '0');
	const d = String(date.getDate()).padStart(2, '0');
	return `${y}-${m}-${d}`;
}

export function today() {
	return isoDay(new Date());
}

/** @param {number} [monthsBack] */
export function monthStart(monthsBack = 0) {
	const now = new Date();
	return isoDay(new Date(now.getFullYear(), now.getMonth() - monthsBack, 1));
}

/** @param {number} [monthsBack] */
export function monthEnd(monthsBack = 0) {
	const now = new Date();
	return isoDay(new Date(now.getFullYear(), now.getMonth() - monthsBack + 1, 0));
}

/** @param {string|number|null|undefined} value */
export function toCents(value) {
	const number = Number(value ?? 0);
	return Number.isFinite(number) ? Math.round(number * 100) : 0;
}

/** @param {number} cents */
export function fromCents(cents) {
	return (cents / 100).toFixed(2);
}

/** A form's amount as the API wants it, or null when empty or invalid. @param {string|number|null|undefined} value */
export function amountOrNull(value) {
	if (value === null || value === undefined || String(value).trim() === '') return null;
	const number = Number(value);
	return Number.isFinite(number) && number >= 0 ? number.toFixed(2) : null;
}

/** The first day of the VAT period containing `day`. @param {string} day @param {'monthly'|'quarterly'} frequency */
export function vatPeriodStart(day, frequency) {
	const [y, m] = day.split('-').map(Number);
	const month = frequency === 'quarterly' ? Math.floor((m - 1) / 3) * 3 + 1 : m;
	return `${y}-${String(month).padStart(2, '0')}-01`;
}
