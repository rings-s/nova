import { expect, test } from '@playwright/test';

// Forgot password and the emailed reset link, against a stubbed API.

const cors = {
	'access-control-allow-origin': new URL(process.env.E2E_BASE_URL ?? 'http://localhost:5173')
		.origin,
	'access-control-allow-credentials': 'true'
};

/**
 * @param {import('@playwright/test').Page} page
 * @param {(path: string, body: any) => { status: number, json?: object } | undefined} answer
 */
async function stubApi(page, answer) {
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
		const reply = answer(path, request.postDataJSON());
		if (reply) return route.fulfill({ headers: cors, status: reply.status, json: reply.json });
		return route.fulfill({ headers: cors, json: { items: [] } });
	});
}

test('the login form links to the reset page, which sends a link', async ({ page }) => {
	/** @type {any[]} */
	const asked = [];
	await stubApi(page, (path, body) => {
		if (path === '/auth/password/forgot') {
			asked.push(body);
			return { status: 202 };
		}
	});

	await page.goto('/login');
	await page.waitForLoadState('networkidle');
	await page.getByRole('link', { name: 'Forgot password?' }).click();
	await expect(page).toHaveURL(/\/forgot-password$/);
	await page.waitForLoadState('networkidle');

	await page.getByLabel('Email').fill('owner@example.com');
	await page.getByRole('button', { name: 'Send reset link' }).click();

	await expect(page.getByText('a reset link is on its way')).toBeVisible();
	expect(asked).toEqual([{ email: 'owner@example.com', locale: 'en' }]);
});

test('the emailed link sets a new password and hides its token', async ({ page }) => {
	/** @type {any[]} */
	const resets = [];
	await stubApi(page, (path, body) => {
		if (path === '/auth/password/reset') {
			resets.push(body);
			return { status: 204 };
		}
	});

	await page.goto('/reset-password?token=emailed-token');
	await page.waitForLoadState('networkidle');
	await expect(page).toHaveURL(/\/reset-password$/);

	await page
		.getByRole('textbox', { name: 'New password', exact: true })
		.fill('a-brand-new-password');
	await page.getByLabel('Confirm new password').fill('a-brand-new-password');
	await page.getByRole('button', { name: 'Set new password' }).click();

	await expect(page.getByText('every device was signed out')).toBeVisible();
	expect(resets).toEqual([
		{ token: 'emailed-token', password: 'a-brand-new-password', locale: 'en' }
	]);
});

test('a used link shows the API refusal', async ({ page }) => {
	await stubApi(page, (path) => {
		if (path === '/auth/password/reset') {
			return {
				status: 422,
				json: {
					error: {
						code: 'invalid_reset_token',
						message: 'That reset link is invalid or has expired. Ask for a new one.',
						field: null,
						retryable: false
					}
				}
			};
		}
	});

	await page.goto('/reset-password?token=used');
	await page.waitForLoadState('networkidle');
	await page
		.getByRole('textbox', { name: 'New password', exact: true })
		.fill('a-brand-new-password');
	await page.getByLabel('Confirm new password').fill('a-brand-new-password');
	await page.getByRole('button', { name: 'Set new password' }).click();

	await expect(page.getByText('invalid or has expired')).toBeVisible();
});
