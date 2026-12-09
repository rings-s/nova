import { expect, test } from '@playwright/test';

// "Get help" on a booking: the business's customer service assistant
// (`customer_service_agent`), at that booking's tenant, against a stubbed API.

const TENANT = 'tenant-help';
const cors = { 'access-control-allow-origin': '*' };

/** @param {object} value */
const base64url = (value) => Buffer.from(JSON.stringify(value)).toString('base64url');

const BOOKING = {
	id: 'booking-help',
	tenant_id: TENANT,
	business_id: 'business-help',
	location_id: 'location-help',
	service_id: 'service-help',
	provider_id: 'provider-help',
	customer_id: 'customer-help',
	starts_at: new Date(Date.now() + 2 * 86_400_000).toISOString(),
	ends_at: new Date(Date.now() + 2 * 86_400_000 + 3_600_000).toISOString(),
	price: '150.00',
	currency: 'SAR',
	status: 'confirmed',
	source: 'direct_link',
	cancellation_reason: null,
	notes: null
};

/** @param {object} fields */
const turn = (fields) => ({
	session_id: 's',
	agent: 'customer_service_agent',
	reply: '',
	suggested_actions: [],
	requires_human_handoff: false,
	related_booking_id: null,
	related_ticket_url: null,
	held_slots: [],
	queue_places: [],
	pending_cancellations: [],
	degraded: false,
	confidence: 1,
	metrics_used: [],
	charts: [],
	proposed_actions: [],
	tickets: [],
	...fields
});

/**
 * @param {import('@playwright/test').Page} page
 * @param {{ inference?: boolean, locale?: 'en'|'ar' }} [options]
 * @returns {Promise<{ path: string, agent: string|null, body: any }[]>} the chat requests
 */
async function openBookings(page, { inference = true, locale = 'en' } = {}) {
	const now = Math.floor(Date.now() / 1000);
	const token = [
		base64url({ alg: 'HS256', typ: 'JWT' }),
		base64url({ sub: 'user-1', kind: 'customer', iat: now, exp: now + 3600 }),
		'signature'
	].join('.');
	await page
		.context()
		.addCookies([{ name: 'nova_locale', value: locale, url: 'http://localhost:5173' }]);
	await page.addInitScript(
		([accessToken, tenant]) => {
			localStorage.setItem('nova.auth.v1', JSON.stringify({ accessToken, refreshToken: 'r' }));
			localStorage.setItem(
				'nova.customerTenants',
				JSON.stringify([{ tenantId: tenant, businessName: 'Help Spa' }])
			);
		},
		[token, TENANT]
	);

	/** @type {{ path: string, agent: string|null, body: any }[]} */ const chats = [];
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
		const url = new URL(request.url());
		const path = url.pathname.replace(/^.*\/api\/v1/, '');
		const json = (/** @type {object} */ value) => route.fulfill({ headers: cors, json: value });

		if (path === `/tenants/${TENANT}/bookings`) return json({ items: [BOOKING], total: 1 });
		if (path === `/tenants/${TENANT}/ai/agents`) {
			return json({
				inference_available: inference,
				available: ['customer_service_agent'],
				aliases: {},
				agents: [
					{
						name: 'customer_service_agent',
						audience: 'customer',
						goal: 'Resolve a problem with the caller’s own booking or payment, or hand off.',
						required_feature: null,
						required_permission: null,
						needs_business: false
					}
				]
			});
		}
		if (path === `/tenants/${TENANT}/ai/chat`) {
			chats.push({ path, agent: url.searchParams.get('agent'), body: request.postDataJSON() });
			return json(
				turn({
					reply: 'It can be cancelled free of charge. Confirm it in your bookings.',
					pending_cancellations: [
						{ booking_id: BOOKING.id, starts_at: BOOKING.starts_at, reason: null }
					],
					sources: [
						{ tool: 'list_my_bookings', date_from: null, date_to: null },
						{ tool: 'get_overview', date_from: '2026-10-01', date_to: '2026-10-31' },
						{ tool: 'a_tool_the_page_does_not_name', date_from: null, date_to: null }
					]
				})
			);
		}
		return json({ items: [], total: 0 });
	});

	await page.goto('/bookings');
	await expect(page.getByText('Help Spa')).toBeVisible();
	return chats;
}

test('Get help opens the business’s customer service chat about that booking', async ({ page }) => {
	const chats = await openBookings(page);

	await page.getByRole('button', { name: 'Get help' }).click();
	const dialog = page.getByRole('dialog', { name: 'Help with my booking' });
	await expect(dialog).toBeVisible();

	await dialog.getByRole('button', { name: /I want to cancel my booking on/ }).click();
	await expect(dialog.getByText('It can be cancelled free of charge.')).toBeVisible();
	// The assistant never cancels: the customer confirms from the list.
	await expect(dialog.getByText(/Confirm from your bookings list/)).toBeVisible();
	// The records the answer was read from, by name, with the dates they cover.
	await expect(
		dialog.getByText('From: Your bookings, Business overview (Oct 1, 2026 – Oct 31, 2026)')
	).toBeVisible();
	await expect(dialog.getByText('a_tool_the_page_does_not_name')).toHaveCount(0);

	expect(chats).toHaveLength(1);
	expect(chats[0].agent).toBe('customer_service_agent');
	expect(chats[0].path).toBe(`/tenants/${TENANT}/ai/chat`);
});

test('with the model offline, Get help says how to reach the business instead', async ({
	page
}) => {
	const chats = await openBookings(page, { inference: false });

	await page.getByRole('button', { name: 'Get help' }).click();
	await expect(page.getByText("The assistant isn't available right now.")).toBeVisible();
	await expect(page.getByPlaceholder('Type a message…')).toHaveCount(0);
	expect(chats).toHaveLength(0);
});

test('in Arabic, Get help and its chat are in Arabic', async ({ page }) => {
	await openBookings(page, { locale: 'ar' });

	await expect(page.locator('html')).toHaveAttribute('dir', 'rtl');
	await page.getByRole('button', { name: 'اطلب المساعدة' }).click();
	await expect(page.getByRole('dialog', { name: 'مساعدة في حجزي' })).toBeVisible();
	await expect(page.getByRole('button', { name: /أريد إلغاء حجزي في/ })).toBeVisible();
});
