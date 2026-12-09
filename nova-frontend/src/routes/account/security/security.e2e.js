import { expect, test } from '@playwright/test';

// Two-factor sign-in (ADR-0024), against a stubbed API: the code step at sign
// in, an owner sent to set it up, and setting it up.

const TENANT = 'tenant-mfa';
const cors = {
	'access-control-allow-origin': new URL(process.env.E2E_BASE_URL ?? 'http://localhost:5173')
		.origin,
	'access-control-allow-credentials': 'true'
};

/** @param {object} value */
const base64url = (value) => Buffer.from(JSON.stringify(value)).toString('base64url');

function ownerToken() {
	const now = Math.floor(Date.now() / 1000);
	return [
		base64url({ alg: 'HS256', typ: 'JWT' }),
		base64url({
			sub: 'user-owner',
			kind: 'staff',
			tenants: [TENANT],
			roles: ['owner'],
			iat: now,
			exp: now + 3600
		}),
		'signature'
	].join('.');
}

const tokens = () => ({
	access_token: ownerToken(),
	refresh_token: null,
	token_type: 'bearer',
	expires_in: 900
});

/**
 * @param {import('@playwright/test').Page} page
 * @param {{ enabled?: boolean, mfaAtLogin?: boolean, calls?: { path: string, body: any }[] }} state
 */
async function stubApi(page, state) {
	await page.route('**/api/v1/**', (route) => {
		const request = route.request();
		if (request.method() === 'OPTIONS') {
			return route.fulfill({
				status: 204,
				headers: {
					...cors,
					'access-control-allow-headers': '*',
					'access-control-allow-methods': '*'
				}
			});
		}
		const path = new URL(request.url()).pathname.replace(/^.*\/api\/v1/, '');
		const body = request.postData() ? request.postDataJSON() : null;
		state.calls?.push({ path, body });
		/** @param {object} json */
		const reply = (json) => route.fulfill({ headers: cors, json });

		if (path === '/auth/login') {
			return reply(
				state.mfaAtLogin
					? { mfa_required: true, mfa_token: 'challenge', expires_in: 300 }
					: tokens()
			);
		}
		if (path === '/auth/login/totp') return reply(tokens());
		if (path === '/auth/totp') {
			return reply({ enabled: !!state.enabled, recovery_codes_left: 10, required: true });
		}
		if (path === '/auth/totp/setup') {
			return reply({
				secret: 'JBSWY3DPEHPK3PXP',
				otpauth_uri: 'otpauth://totp/Nuvyra:owner%40example.com?secret=JBSWY3DPEHPK3PXP'
			});
		}
		if (path === '/auth/totp/enable') {
			state.enabled = true;
			return reply({ recovery_codes: ['abcde-fghjk', 'mnpqr-stuvw'], tokens: tokens() });
		}
		if (path === `/tenants/${TENANT}/memberships/me`) {
			return reply({ role: 'owner', permissions: [], manageable_roles: [] });
		}
		if (path === '/tenants') return reply({ items: [{ id: TENANT, name_en: 'Salon' }] });
		return reply({ items: [] });
	});
}

/** @param {import('@playwright/test').Page} page */
async function signIn(page) {
	await page.goto('/login');
	await page.waitForLoadState('networkidle');
	await page.getByLabel('Email').fill('owner@example.com');
	await page.getByLabel('Password').fill('a-long-password-123');
	await page.getByRole('button', { name: 'Sign in' }).last().click();
}

test.use({ viewport: { width: 1280, height: 900 } });

test('an account with two-factor sign-in is asked for a code', async ({ page }) => {
	/** @type {{ path: string, body: any }[]} */
	const calls = [];
	await stubApi(page, { enabled: true, mfaAtLogin: true, calls });
	await signIn(page);

	const code = page.getByRole('textbox', { name: 'Authentication code' });
	await expect(code).toBeVisible();
	await code.fill('123456');
	await page.getByRole('button', { name: 'Verify and sign in' }).click();

	await expect(page).toHaveURL(/\/app/);
	expect(calls.find((call) => call.path === '/auth/login/totp')?.body).toEqual({
		mfa_token: 'challenge',
		code: '123456',
		recovery_code: null,
		refresh_cookie: true
	});
});

test('a recovery code can stand in for the app', async ({ page }) => {
	/** @type {{ path: string, body: any }[]} */
	const calls = [];
	await stubApi(page, { enabled: true, mfaAtLogin: true, calls });
	await signIn(page);

	await page.getByRole('button', { name: 'Use a recovery code' }).click();
	await page.getByRole('textbox', { name: 'Recovery code' }).fill('abcde-fghjk');
	await page.getByRole('button', { name: 'Verify and sign in' }).click();

	await expect(page).toHaveURL(/\/app/);
	expect(calls.find((call) => call.path === '/auth/login/totp')?.body.recovery_code).toBe(
		'abcde-fghjk'
	);
});

test('an owner without it is sent to set it up, then sees recovery codes', async ({ page }) => {
	await stubApi(page, { enabled: false });
	await signIn(page);

	await expect(page).toHaveURL(/\/account\/security\?next=/);
	await expect(page.getByText('Owners and managers must turn on two-factor sign-in')).toBeVisible();

	await page.getByRole('button', { name: 'Set up two-factor sign-in' }).click();
	await expect(page.getByRole('img', { name: 'QR code for your authenticator app' })).toBeVisible();
	await expect(page.getByText('JBSWY3DPEHPK3PXP')).toBeVisible();

	await page.getByRole('textbox', { name: 'Authentication code' }).fill('654321');
	await page.getByRole('button', { name: 'Turn on' }).click();

	await expect(page.getByText('Save your recovery codes')).toBeVisible();
	await expect(page.getByText('abcde-fghjk')).toBeVisible();

	await page.getByRole('button', { name: "I've saved them, continue" }).click();
	await expect(page).toHaveURL(/\/app/);
});
