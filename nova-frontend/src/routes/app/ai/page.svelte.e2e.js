import { expect, test } from '@playwright/test';

// The staff AI workspace against a stubbed API: which agents a plan unlocks
// (`nova_backend/app/modules/billing/domain.py` PLANS, `ai_agents/agents.py`).

const TENANT = 'tenant-ai';
const BUSINESS = 'business-ai';
const cors = { 'access-control-allow-origin': '*' };
const INSIGHTS = 'ai_insights_agent';

/** @param {object} value */
const base64url = (value) => Buffer.from(JSON.stringify(value)).toString('base64url');

/** @param {string} tier @param {string[]} included_features */
const plan = (tier, included_features) => ({
	tier,
	monthly_price: { free: '0.00', solo: '700.00', studio: '900.00', chain: '1500.00' }[tier],
	annual_price: null,
	currency: 'SAR',
	new_client_commission_pct: '30.00',
	repeat_commission_pct: '0',
	processing_fee_pct: '2.5',
	included_features,
	priced_per_location: false,
	max_seats: null,
	max_locations: 1,
	whatsapp_reminders_per_month: null,
	contract_months: 0
});

const PLANS = [
	plan('free', ['ai_booking_agent', 'ai_support_agent']),
	plan('solo', ['ai_booking_agent', 'ai_support_agent']),
	plan('studio', ['ai_booking_agent', 'ai_support_agent', INSIGHTS]),
	plan('chain', ['ai_booking_agent', 'ai_support_agent', INSIGHTS])
];

/** @param {string} name @param {string|null} required_feature @param {string|null} permission */
const agent = (name, required_feature, permission) => ({
	name,
	audience: 'staff',
	goal: name,
	required_feature,
	required_permission: permission,
	needs_business: true
});

const CATALOG = {
	inference_available: true,
	available: [
		'accountant_agent',
		'analyst_agent',
		'business_manager_agent',
		'front_desk_agent',
		'catalog_coach_agent'
	],
	aliases: {},
	agents: [
		agent('accountant_agent', null, 'view_financials'),
		agent('analyst_agent', INSIGHTS, 'view_analytics'),
		agent('business_manager_agent', INSIGHTS, 'view_analytics'),
		// Any member: it reads only the calendar and the queue board.
		agent('front_desk_agent', null, null),
		agent('catalog_coach_agent', null, 'manage_catalog')
	]
};

/**
 * @param {import('@playwright/test').Page} page
 * @param {{ subscription: object|null, role?: 'owner'|'manager'|'receptionist' }} options
 */
async function openAi(page, { subscription, role = 'owner' }) {
	const permissions = {
		owner: ['view_financials', 'view_analytics', 'manage_subscription', 'manage_catalog'],
		manager: ['view_financials', 'view_analytics'],
		receptionist: ['view_customers']
	}[role];
	const now = Math.floor(Date.now() / 1000);
	const token = [
		base64url({ alg: 'HS256', typ: 'JWT' }),
		base64url({
			sub: 'user-1',
			kind: 'staff',
			tenants: [TENANT],
			roles: [role],
			iat: now,
			exp: now + 3600
		}),
		'signature'
	].join('.');
	await page.addInitScript(
		([accessToken, tenant, business]) => {
			localStorage.setItem('nova.auth.v1', JSON.stringify({ accessToken, refreshToken: 'r' }));
			localStorage.setItem('nova.activeTenantId', tenant);
			localStorage.setItem('nova.businessByTenant', JSON.stringify({ [tenant]: business }));
		},
		[token, TENANT, BUSINESS]
	);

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
		const json = (/** @type {object} */ value, status = 200) =>
			route.fulfill({ status, headers: cors, json: value });

		if (path === `/tenants/${TENANT}/memberships/me`) {
			return json({ role, permissions, manageable_roles: [] });
		}
		if (path === '/tenants') {
			return json({ items: [{ id: TENANT, name_en: 'AI Spa', name_ar: 'سبا' }] });
		}
		if (path.endsWith('/ai/agents')) return json(CATALOG);
		if (path.endsWith('/billing/plans')) return json({ items: PLANS, total: 3 });
		if (path.endsWith(`/billing/subscriptions/${BUSINESS}`)) {
			return subscription
				? json(subscription)
				: json({ error: { code: 'not_found', message: 'No subscription.' } }, 404);
		}
		return json({ items: [], total: 0 });
	});

	await page.goto('/app/ai');
	await expect(page.getByRole('button', { name: /Shift lead/ })).toBeVisible();
}

/** @param {string} tier @param {string} status */
const subscription = (tier, status = 'active') => ({
	id: 'sub-1',
	business_id: BUSINESS,
	tier,
	status
});

test.use({ viewport: { width: 1280, height: 900 } });

test('on Free, the insights agents are locked and point to the upgrade', async ({ page }) => {
	await openAi(page, { subscription: null });

	// The accountant comes with every plan: a chat, not a lock.
	await expect(page.getByPlaceholder('Type a message…')).toBeVisible();

	await page.getByRole('button', { name: /Analyst/ }).click();
	await expect(page.getByText('Analyst comes with Studio')).toBeVisible();
	await expect(page.getByPlaceholder('Type a message…')).toBeHidden();
	await expect(page.getByRole('link', { name: 'Upgrade to Studio' })).toHaveAttribute(
		'href',
		'/app/billing?plan=studio'
	);
});

test('a Studio plan waiting on its first payment is still Free here', async ({ page }) => {
	await openAi(page, { subscription: subscription('studio', 'pending_payment') });

	await page.getByRole('button', { name: /Business manager/ }).click();
	await expect(page.getByText('Business manager comes with Studio')).toBeVisible();
});

for (const tier of ['studio', 'chain']) {
	test(`on ${tier}, every agent opens a chat`, async ({ page }) => {
		await openAi(page, { subscription: subscription(tier) });

		for (const name of [/Accountant/, /Analyst/, /Business manager/]) {
			await page.getByRole('button', { name }).click();
			await expect(page.getByPlaceholder('Type a message…')).toBeVisible();
			await expect(page.getByText(/comes with/)).toBeHidden();
		}
	});
}

test('a manager is told to ask the owner, with no upgrade button', async ({ page }) => {
	await openAi(page, { subscription: null, role: 'manager' });

	await page.getByRole('button', { name: /Analyst/ }).click();
	await expect(page.getByText('Ask the business owner to upgrade.')).toBeVisible();
	await expect(page.getByRole('link', { name: /Upgrade/ })).toHaveCount(0);
});

test('a receptionist gets the shift lead, and none of the owner agents', async ({ page }) => {
	await openAi(page, { subscription: subscription('studio'), role: 'receptionist' });

	await expect(page.getByText('Your role has no AI agents in this business.')).toHaveCount(0);
	for (const name of [/Accountant/, /Analyst/, /Business manager/, /Catalog coach/]) {
		await expect(page.getByRole('button', { name })).toHaveCount(0);
	}
	await expect(page.getByPlaceholder('Type a message…')).toBeVisible();
	await expect(page.getByRole('button', { name: "Who's next?" })).toBeVisible();
});

test('the owner gets the catalog coach, with no plan to unlock', async ({ page }) => {
	await openAi(page, { subscription: subscription('solo') });

	await page.getByRole('button', { name: /Catalog coach/ }).click();
	await expect(page.getByPlaceholder('Type a message…')).toBeVisible();
	await expect(page.getByText(/comes with/)).toBeHidden();
	await expect(
		page.getByRole('button', { name: 'What should I fix in my listing?' })
	).toBeVisible();
});

// The reply is drawn by OpenUI (`lib/genui`) from the server's structured
// answer. The button on a held slot is the only thing that confirms a booking.
test('a reply renders through OpenUI, and a held slot books only on its button', async ({
	page
}) => {
	await openAi(page, { subscription: subscription('studio') });

	/** @type {Array<Record<string, unknown>>} */
	const sent = [];
	const reply = (/** @type {object} */ extra) => ({
		session_id: 's',
		agent: 'front_desk_agent',
		reply: 'There is a free gap at 3 pm.',
		suggested_actions: ['Who is next?'],
		requires_human_handoff: false,
		follow_up_opened: false,
		related_booking_id: null,
		related_ticket_url: null,
		held_slots: [],
		queue_places: [],
		pending_cancellations: [],
		degraded: false,
		confidence: 1,
		metrics_used: [],
		sources: [{ tool: 'get_day_schedule', date_from: null, date_to: null }],
		charts: [],
		proposed_actions: [],
		tickets: [],
		...extra
	});
	await page.route('**/api/v1/tenants/*/ai/chat*', (route) => {
		const body = route.request().postDataJSON();
		sent.push(body);
		const hold = {
			hold_token: 'hold-token-1',
			starts_at: '2030-01-01T12:00:00Z',
			expires_at: '2030-01-01T12:10:00Z'
		};
		return route.fulfill({
			headers: cors,
			json: body.confirm_hold_token ? reply({ reply: 'Booked.' }) : reply({ held_slots: [hold] })
		});
	});

	await page.getByRole('button', { name: /Shift lead/ }).click();
	await page.getByPlaceholder('Type a message…').fill('Any gaps?');
	await page.getByRole('button', { name: 'Send' }).click();

	await expect(page.getByText('There is a free gap at 3 pm.')).toBeVisible();
	await expect(page.getByText('From: Day schedule')).toBeVisible();
	await expect(page.getByRole('button', { name: 'Who is next?' })).toBeVisible();
	// Nothing books until the button is pressed.
	expect(sent).toHaveLength(1);
	expect(sent[0].confirm_hold_token).toBeNull();

	await page.getByRole('button', { name: 'Yes, book it' }).click();
	await expect(page.getByText('Booked.')).toBeVisible();
	expect(sent).toHaveLength(2);
	expect(sent[1].confirm_hold_token).toBe('hold-token-1');
	// An older offer cannot be pressed again.
	await expect(page.getByRole('button', { name: 'Yes, book it' })).toBeHidden();
});

test('a staff answer shows what the tools read as cards, and the reply stays short', async ({
	page
}) => {
	await openAi(page, { subscription: subscription('studio') });
	await page.route('**/api/v1/tenants/*/ai/chat*', (route) =>
		route.fulfill({
			headers: cors,
			json: {
				session_id: 's',
				agent: 'front_desk_agent',
				reply: 'Noura is next at 15:00.',
				suggested_actions: [],
				requires_human_handoff: false,
				follow_up_opened: false,
				related_booking_id: null,
				related_ticket_url: null,
				held_slots: [],
				queue_places: [],
				pending_cancellations: [],
				degraded: false,
				confidence: 1,
				metrics_used: [],
				sources: [],
				charts: [],
				proposed_actions: [],
				tickets: [],
				panels: [
					{
						kind: 'list',
						title: 'next_up',
						subject: 'Olaya',
						date_from: null,
						date_to: null,
						currency: null,
						stats: [],
						rows: [
							{ title: '15:00', detail: 'Haircut', meta: 'Noura', status: null },
							{ title: '16:30', detail: 'Blow dry', meta: 'Sara', status: null }
						],
						total: 4
					},
					{
						kind: 'stats',
						title: 'overview',
						subject: null,
						date_from: '2026-11-06',
						date_to: '2026-12-05',
						currency: 'SAR',
						stats: [
							{ key: 'bookings', value: '4', unit: 'count' },
							{ key: 'revenue', value: '250.00', unit: 'money' },
							{ key: 'completion_rate', value: '0.5', unit: 'ratio' }
						],
						rows: [],
						total: null
					}
				]
			}
		})
	);

	await page.getByRole('button', { name: /Shift lead/ }).click();
	await page.getByRole('button', { name: "Who's next?" }).click();

	await expect(page.getByText('Noura is next at 15:00.')).toBeVisible();
	const next = page.locator('section', { hasText: 'Next up' });
	await expect(next.getByText('Haircut')).toBeVisible();
	await expect(next.getByText('+2 more')).toBeVisible();
	const overview = page.locator('section', { hasText: 'Overview' });
	await expect(overview.getByText('Bookings')).toBeVisible();
	await expect(overview.getByText('50%')).toBeVisible();
	await expect(overview.getByText(/SAR\s?250/)).toBeVisible();
});
