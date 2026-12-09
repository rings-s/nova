/**
 * The books of the business the dashboard is managing (docs/16): whether they
 * are set up, their settings, and the chart of accounts, loaded once per
 * business and shared by every accounting page.
 *
 * `status` (`GET …/books-status`) is readable by anyone who takes payment, so
 * the counter can decide whether to offer checkout. Settings and accounts need
 * `view_financials`; they stay null for a receptionist.
 */
import { getBooksSettings, getBooksStatus, listAccounts } from '../api/accounting.js';

/** @type {import('../api/accounting.js').BooksStatus|null} */
let status = $state(null);
/** @type {import('../api/accounting.js').BooksSettings|null} */
let settings = $state(null);
/** @type {import('../api/accounting.js').LedgerAccount[]} */
let accounts = $state([]);
/** @type {string|null} */
let loadedFor = $state(null);
let loading = $state(false);

export const accountingStore = {
	get status() {
		return status;
	},
	get settings() {
		return settings;
	},
	get accounts() {
		return accounts;
	},
	get loading() {
		return loading;
	},
	get setUp() {
		return status?.set_up ?? false;
	},
	/** @param {string} key */
	account(key) {
		return accounts.find((a) => a.system_key === key) ?? null;
	},
	/** Cash and bank accounts, the ones money is paid from. */
	get cashAccounts() {
		return accounts.filter((a) => a.is_cash && a.is_active);
	},
	/**
	 * @param {string} tenantId @param {string} businessId
	 * @param {{ full?: boolean, force?: boolean }} [options] `full` also loads
	 *   settings and the chart, which need `view_financials`.
	 */
	async load(tenantId, businessId, { full = false, force = false } = {}) {
		const key = `${tenantId}:${businessId}:${full}`;
		if (!force && loadedFor === key && status) return;
		loading = true;
		try {
			status = await getBooksStatus(tenantId, businessId);
			if (full && status.set_up) {
				[settings, accounts] = await Promise.all([
					getBooksSettings(tenantId, businessId),
					listAccounts(tenantId, businessId).then((page) => page.items)
				]);
			} else if (!status.set_up) {
				settings = null;
				accounts = [];
			}
			loadedFor = key;
		} finally {
			loading = false;
		}
	},
	/** @param {import('../api/accounting.js').BooksSettings} next */
	setSettings(next) {
		settings = next;
		if (status) status = { ...status, lock_date: next.lock_date };
	},
	reset() {
		status = null;
		settings = null;
		accounts = [];
		loadedFor = null;
	}
};
