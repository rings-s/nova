/**
 * Session state: the access token, and the principal decoded from it for UI
 * purposes (see `$lib/utils/jwt.js` — never treat that decode as verification).
 *
 * The refresh token is not here. It is an httpOnly cookie the API sets at
 * sign-in, so script on the page, including anything injected into it, cannot
 * read it. Only the 15-minute access token is kept in localStorage.
 *
 * A Svelte 5 "universal reactive module": top-level `$state`/`$derived` in a
 * `.svelte.js` file is a singleton store importable from anywhere, no context
 * or provider needed. This is the one place that calls `configureAuth`, so
 * `$lib/api/client.js` can retry a 401 with a refreshed token without ever
 * importing this file back (that would be circular).
 */
import { browser } from '$app/environment';
import { configureAuth } from '../api/client.js';
import * as authApi from '../api/auth.js';
import { decodeJwtPayload } from '../utils/jwt.js';

const STORAGE_KEY = 'nova.auth.v1';

function loadPersisted() {
	if (!browser) return null;
	try {
		const raw = localStorage.getItem(STORAGE_KEY);
		return raw ? JSON.parse(raw) : null;
	} catch {
		return null;
	}
}

/** @param {{ accessToken: string }|null} value */
function persist(value) {
	if (!browser) return;
	try {
		if (value) localStorage.setItem(STORAGE_KEY, JSON.stringify(value));
		else localStorage.removeItem(STORAGE_KEY);
	} catch {
		// Storage unavailable (private mode, quota). The session still works
		// in-memory for the rest of this tab's lifetime.
	}
}

const persisted = loadPersisted();
// A session saved before the refresh token moved to a cookie: forget the
// token rather than keep it in storage. Signing in again sets the cookie.
if (persisted?.refreshToken)
	persist(persisted.accessToken ? { accessToken: persisted.accessToken } : null);

let accessToken = $state(persisted?.accessToken ?? null);
/** @type {'anonymous'|'authenticating'|'authenticated'} */
let status = $state(persisted?.accessToken ? 'authenticated' : 'anonymous');

let principal = $derived(accessToken ? decodeJwtPayload(accessToken) : null);

function save() {
	persist(accessToken ? { accessToken } : null);
}

function clear() {
	accessToken = null;
	status = 'anonymous';
	save();
}

/** @param {import('../api/auth.js').TokenPair} tokens */
function applyTokens(tokens) {
	accessToken = tokens.access_token;
	status = 'authenticated';
	save();
}

/** @type {Promise<string>|null} */
let refreshPromise = null;

async function refresh() {
	if (!refreshPromise) {
		refreshPromise = authApi
			.refresh()
			.then((tokens) => {
				applyTokens(tokens);
				return accessToken;
			})
			.finally(() => {
				refreshPromise = null;
			});
	}
	return refreshPromise;
}

configureAuth({
	getAccessToken: () => accessToken,
	refresh,
	onUnauthorized: clear
});

export const authStore = {
	get accessToken() {
		return accessToken;
	},
	get status() {
		return status;
	},
	get isAuthenticated() {
		return status === 'authenticated';
	},
	/** Decoded token claims: `{ sub, kind, tenants, roles, exp, iat }`. Display only. */
	get principal() {
		return principal;
	},
	get isStaff() {
		return principal?.kind === 'staff' || principal?.kind === 'service';
	},
	/** A signed-in customer account: no business pages (pricing) for them. Display only. */
	get isCustomer() {
		return principal?.kind === 'customer';
	},
	/**
	 * Whether the API treats this account as a customer at a business: always
	 * for a customer, and for staff anywhere but where they work (ADR-0016).
	 * With no tenant (the marketplace), any customer or staff account.
	 * @param {string|null} [tenantId]
	 */
	isCustomerAt(tenantId = null) {
		if (principal?.kind === 'customer') return true;
		if (principal?.kind !== 'staff') return false;
		return !tenantId || !this.tenantIds.includes(tenantId);
	},
	/** Tenant ids baked into the current access token at login. */
	get tenantIds() {
		return /** @type {string[]} */ (principal?.tenants ?? []);
	},
	/** Roles flattened across every tenant the user belongs to — never use this
	 *  for a per-tenant permission check; the server settles those from the
	 *  tenant's own membership row regardless of what this claims. */
	get roles() {
		return /** @type {string[]} */ (principal?.roles ?? []);
	},

	/**
	 * Signs in. An account with two-factor sign-in answers with a challenge
	 * instead of tokens: finish with `completeTotpLogin`.
	 * @param {{ email: string, password: string }} credentials
	 * @returns {Promise<{ mfaToken: string } | null>} The challenge, or null when signed in.
	 */
	async login(credentials) {
		status = 'authenticating';
		try {
			const answer = await authApi.login(credentials);
			if ('mfa_required' in answer && answer.mfa_required) {
				status = 'anonymous';
				return { mfaToken: answer.mfa_token };
			}
			applyTokens(/** @type {import('../api/auth.js').TokenPair} */ (answer));
			return null;
		} catch (err) {
			status = 'anonymous';
			throw err;
		}
	},

	/**
	 * The second step of a two-factor sign-in.
	 * @param {{ mfaToken: string, code?: string|null, recoveryCode?: string|null }} params
	 */
	async completeTotpLogin(params) {
		status = 'authenticating';
		try {
			applyTokens(await authApi.loginWithTotp(params));
		} catch (err) {
			status = 'anonymous';
			throw err;
		}
	},

	/**
	 * Takes the token pair `enableTotp` returns: turning it on revokes every
	 * earlier token, this tab's included.
	 * @param {import('../api/auth.js').TokenPair} tokens
	 */
	adoptTokens(tokens) {
		applyTokens(tokens);
	},

	/** @param {{ email: string, password: string, fullName: string, phone?: string|null }} params */
	register(params) {
		return authApi.register(params);
	},

	/**
	 * Re-mints the token pair from the current refresh token — `_issue_pair`
	 * re-reads `memberships` fresh, so this is what picks up a tenant just
	 * created (`createTenant`'s own docs: "refresh your token before you can
	 * use the tenant-scoped endpoints").
	 */
	refreshSession() {
		return refresh();
	},

	/** Ends every outstanding token for this account, everywhere, then clears locally. */
	async logoutEverywhere() {
		if (accessToken) {
			await authApi.logoutEverywhere().catch(() => {});
		}
		clear();
	},

	/** Signs this browser out: the server deletes the refresh cookie. Other devices stay signed in. */
	logout() {
		authApi.logout().catch(() => {});
		clear();
	},

	requestPhoneVerification() {
		return authApi.requestPhoneVerification();
	},

	/** @param {string} token */
	confirmPhoneVerification(token) {
		return authApi.confirmPhoneVerification(token);
	}
};
