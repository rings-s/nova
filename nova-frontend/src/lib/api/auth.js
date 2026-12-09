/**
 * identity · AUTH — nova_backend/app/modules/identity/auth_router.py
 *
 * Unauthenticated by design, so every call here passes `skipAuth: true`: none
 * of them should attach a stale bearer token, and none should trigger the
 * client's automatic refresh-on-401 (a bad login is a 401 that means "wrong
 * password", not "token expired").
 */
import { http } from './client.js';

/**
 * @typedef {Object} TokenPair
 * @property {string} access_token
 * @property {string|null} refresh_token Always null here: the web app signs in with
 *   `refresh_cookie`, so the refresh token is an httpOnly cookie no script can read.
 * @property {string} token_type
 * @property {number} expires_in Access token lifetime, in seconds.
 */

/**
 * @typedef {Object} RegisteredUser
 * @property {string} id
 * @property {string} email
 * @property {string} full_name
 * @property {boolean} [is_superuser] A Nuvyra administrator; only `me` says so.
 * @property {boolean} [totp_enabled] Two-factor sign-in is on; only `me` says so.
 * @property {boolean} [mfa_required] It must be on before any business page works.
 */

/**
 * @param {{ email: string, password: string, fullName: string, phone?: string|null }} params
 *   `password` needs at least 12 characters (RegisterRequest).
 * @returns {Promise<RegisteredUser>}
 */
export function register({ email, password, fullName, phone = null }) {
	return http.post(
		'/auth/register',
		{ email, password, full_name: fullName, phone },
		{ skipAuth: true }
	);
}

/**
 * @typedef {Object} MfaRequired
 * @property {true} mfa_required
 * @property {string} mfa_token Trade it with a code at `loginWithTotp` within `expires_in` seconds.
 * @property {number} expires_in
 */

/**
 * @param {{ email: string, password: string }} params
 * @returns {Promise<TokenPair | MfaRequired>} A challenge when the account has two-factor sign-in.
 */
export function login({ email, password }) {
	return http.post('/auth/login', { email, password, refresh_cookie: true }, { skipAuth: true });
}

/**
 * A new token pair, from the refresh cookie `login` set. The new refresh token
 * replaces the cookie; it is never returned.
 * @returns {Promise<TokenPair>}
 */
export function refresh() {
	return http.post('/auth/refresh', {}, { skipAuth: true });
}

/** Deletes this browser's refresh cookie, which only the server can. */
export function logout() {
	return http.post('/auth/logout', undefined, { skipAuth: true });
}

/** Revokes every outstanding access/refresh token for the caller. */
export function logoutEverywhere() {
	return http.post('/auth/logout-everywhere');
}

/** Sends a short-lived, signed verification link to the account's own phone over WhatsApp. */
export function requestPhoneVerification() {
	return http.post('/auth/phone/verify/request');
}

/** @param {string} token The token WhatsApp delivered, not a typed-in code. */
export function confirmPhoneVerification(token) {
	return http.post('/auth/phone/verify/confirm', { token });
}

/**
 * The signed-in account, and whether it is a Nuvyra administrator. That flag only
 * decides which pages to show; every admin route checks it for itself.
 * @returns {Promise<RegisteredUser>}
 */
export function me() {
	return http.get('/auth/me');
}

/**
 * Emails a password reset link to `email`, if it has an account. The answer is
 * the same either way, so it says nothing about which addresses have one.
 * @param {{ email: string, locale: string }} params `locale` picks the email's language.
 */
export function forgotPassword({ email, locale }) {
	return http.post('/auth/password/forgot', { email, locale }, { skipAuth: true });
}

/**
 * Sets a new password with the token from the emailed link. Signs the account
 * out everywhere; sign in again afterwards.
 * @param {{ token: string, password: string, locale: string }} params
 */
export function resetPassword({ token, password, locale }) {
	return http.post('/auth/password/reset', { token, password, locale }, { skipAuth: true });
}

/**
 * The second step of a two-factor sign-in.
 * @param {{ mfaToken: string, code?: string|null, recoveryCode?: string|null }} params
 * @returns {Promise<TokenPair>}
 */
export function loginWithTotp({ mfaToken, code = null, recoveryCode = null }) {
	return http.post(
		'/auth/login/totp',
		{ mfa_token: mfaToken, code, recovery_code: recoveryCode, refresh_cookie: true },
		{ skipAuth: true }
	);
}

/**
 * @typedef {Object} TotpStatus
 * @property {boolean} enabled
 * @property {number} recovery_codes_left
 * @property {boolean} required This account must have it on to manage a business.
 */

/** @returns {Promise<TotpStatus>} */
export function totpStatus() {
	return http.get('/auth/totp');
}

/** @returns {Promise<{ secret: string, otpauth_uri: string }>} A new secret; nothing changes until `enableTotp`. */
export function setupTotp() {
	return http.post('/auth/totp/setup');
}

/**
 * Turns it on. Every earlier token is revoked; the answer carries new ones.
 * @param {string} code
 * @returns {Promise<{ recovery_codes: string[], tokens: TokenPair }>}
 */
export function enableTotp(code) {
	return http.post('/auth/totp/enable', { code, refresh_cookie: true });
}

/** @param {{ password: string, code?: string|null, recoveryCode?: string|null }} params */
export function disableTotp({ password, code = null, recoveryCode = null }) {
	return http.post('/auth/totp/disable', { password, code, recovery_code: recoveryCode });
}

/**
 * @param {string} code
 * @returns {Promise<{ recovery_codes: string[] }>}
 */
export function regenerateRecoveryCodes(code) {
	return http.post('/auth/totp/recovery-codes', { code, refresh_cookie: false });
}
