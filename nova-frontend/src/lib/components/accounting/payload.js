/**
 * Turns the counter's form rows into the API's tenders and tips, dropping
 * empty rows so a cashier can leave a line blank.
 */
import { amountOrNull } from './dates.js';

/**
 * @param {{ tender: import('$lib/api/accounting.js').CounterTender, amount: string, reference: string }[]} rows
 * @returns {import('$lib/api/accounting.js').TenderIn[]}
 */
export function tendersFrom(rows) {
	return rows.flatMap((row) => {
		const amount = amountOrNull(row.amount);
		if (!amount || Number(amount) === 0) return [];
		return [{ tender: row.tender, amount, reference: row.reference.trim() || null }];
	});
}

/**
 * @param {string} tip @param {import('$lib/api/accounting.js').CounterTender} tender
 * @param {string|null} [providerId]
 * @returns {import('$lib/api/accounting.js').TipIn[]}
 */
export function tipsFrom(tip, tender, providerId = null) {
	const amount = amountOrNull(tip);
	if (!amount || Number(amount) === 0) return [];
	return [{ tender, amount, provider_id: providerId }];
}
