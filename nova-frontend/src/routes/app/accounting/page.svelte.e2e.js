import { expect, test } from '@playwright/test';

// The accounting area against a stubbed API, in the shape the real endpoints
// return (`nova_backend/app/modules/accounting/schemas.py`).

const TENANT = 'tenant-books';
const BUSINESS = 'business-books';
// The web app fetches /auth/* with credentials, and a browser refuses a
// wildcard origin on a credentialed response, so echo the page's own.
const cors = {
	'access-control-allow-origin': 'http://localhost:5173',
	'access-control-allow-credentials': 'true'
};

/** @param {object} value */
const base64url = (value) => Buffer.from(JSON.stringify(value)).toString('base64url');

const SETTINGS = {
	id: 'settings-1',
	business_id: BUSINESS,
	books_start_date: '2026-01-01',
	currency: 'SAR',
	timezone: 'Asia/Riyadh',
	fiscal_year_start_month: 1,
	legal_name_en: null,
	legal_name_ar: null,
	seller_name_en: 'Rose Salon',
	seller_name_ar: 'صالون الورد',
	cr_number: null,
	vat_registered: true,
	vat_number: '310122393500003',
	vat_effective_from: '2026-01-01',
	vat_filing_frequency: 'quarterly',
	building_number: null,
	street: null,
	district: null,
	city: 'Riyadh',
	postal_code: null,
	additional_number: null,
	invoice_prefix: 'INV',
	credit_note_prefix: 'CN',
	lock_date: null,
	staff_discount_limit_pct: '10.00'
};

const ACCOUNTS = [
	{
		id: 'a-cash',
		code: '1110',
		system_key: 'cash',
		group: 'current_asset',
		account_type: 'asset',
		is_cash: true
	},
	{
		id: 'a-bank',
		code: '1120',
		system_key: 'bank',
		group: 'current_asset',
		account_type: 'asset',
		is_cash: true
	},
	{
		id: 'a-rev',
		code: '4100',
		system_key: 'service_revenue',
		group: 'revenue',
		account_type: 'revenue',
		is_cash: false
	}
].map((a) => ({
	...a,
	name_en: a.system_key,
	name_ar: a.system_key,
	is_system: true,
	is_active: true,
	description: null
}));

/** @param {string} key @param {string} total @param {object[]} [rows] */
const SECTION = (key, total, rows = []) => ({ key, title_en: key, title_ar: key, rows, total });

const SALE = {
	document: {
		id: 'doc-1',
		business_id: BUSINESS,
		doc_type: 'invoice',
		is_simplified_tax_invoice: true,
		number: 'INV-000001',
		icv: 1,
		uuid: '7f1c2c64-1f1a-4f0e-9d7b-2b8f5d1e0a11',
		issued_at: '2026-03-01T09:00:00Z',
		issue_date: '2026-03-01',
		seller: {
			name_en: 'Rose Salon',
			name_ar: 'صالون الورد',
			vat_registered: true,
			vat_number: '310122393500003',
			cr_number: null,
			address: 'Riyadh'
		},
		lines: [
			{
				description_en: 'Haircut (Sara)',
				description_ar: 'قص شعر (سارة)',
				quantity: 1,
				unit_price: '115.00',
				discount: '0.00',
				net: '100.00',
				vat_rate: '0.1500',
				vat: '15.00',
				total: '115.00',
				service_id: null,
				provider_id: null
			}
		],
		subtotal: '100.00',
		discount_total: '0.00',
		vat_total: '15.00',
		total: '115.00',
		currency: 'SAR',
		qr: 'AQxCb2JzIFJlY29yZHMCDzMxMDEyMjM5MzUwMDAwMwMUMjAyMi0wNC0yNVQxNTozMDowMFoEBzEwMDAuMDAFBjE1MC4wMA==',
		invoice_hash: 'h',
		previous_invoice_hash: 'p',
		location_id: null,
		booking_id: null,
		customer_id: null,
		customer_name: null,
		original_invoice_id: null,
		credit_reason: null
	},
	payments: [
		{
			id: 'p-1',
			invoice_id: 'doc-1',
			tender: 'cash',
			kind: 'payment',
			amount: '115.00',
			reference: null,
			received_at: '2026-03-01T09:00:00Z'
		}
	],
	tips: [],
	credit_notes: [],
	paid: '115.00',
	refunded: '0.00',
	credited: '0.00',
	tips_total: '0.00',
	balance: '0.00',
	outstanding: '0.00'
};

/**
 * @param {import('@playwright/test').Page} page
 * @param {{ setUp?: boolean, path: string }} options
 * @returns {Promise<{ method: string, path: string, body: any }[]>}
 */
async function open(page, { setUp = true, path }) {
	const now = Math.floor(Date.now() / 1000);
	const token = [
		base64url({ alg: 'HS256', typ: 'JWT' }),
		base64url({
			sub: 'user-1',
			kind: 'staff',
			tenants: [TENANT],
			roles: ['owner'],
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

	/** @type {{ method: string, path: string, body: any }[]} */ const calls = [];
	let books = setUp;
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
		const p = new URL(request.url()).pathname.replace(/^.*\/api\/v1/, '');
		const body = request.postDataJSON();
		calls.push({ method: request.method(), path: p, body });
		const json = (/** @type {object} */ value, status = 200) =>
			route.fulfill({ status, headers: cors, json: value });

		if (p === `/tenants/${TENANT}/memberships/me`) {
			return json({
				role: 'owner',
				permissions: [
					'view_financials',
					'manage_bookkeeping',
					'close_books',
					'take_payments',
					'refund_payments'
				],
				manageable_roles: []
			});
		}
		if (p === '/tenants')
			return json({ items: [{ id: TENANT, name_en: 'Rose', name_ar: 'الورد' }] });
		if (p.endsWith('/books-status')) {
			return json({
				set_up: books,
				vat_registered: true,
				discount_limit_pct: '10.00',
				lock_date: null
			});
		}
		if (p.endsWith('/setup')) {
			books = true;
			return json(SETTINGS, 201);
		}
		if (p.endsWith('/accounting/businesses/business-books/settings')) return json(SETTINGS);
		if (p.endsWith('/accounts')) return json({ items: ACCOUNTS, total: ACCOUNTS.length });
		if (p.endsWith('/accounting/accounts/a-rev') && request.method() === 'PATCH') {
			return json({ ...ACCOUNTS[2], ...body });
		}
		if (p.endsWith('/reports/profit-and-loss')) {
			return json({
				date_from: '2026-03-01',
				date_to: '2026-03-31',
				currency: 'SAR',
				revenue: SECTION('revenue', '2000.00'),
				cost_of_services: SECTION('cost_of_services', '0.00'),
				operating_expenses: SECTION('operating_expenses', '1500.00'),
				other_expenses: SECTION('other_expenses', '0.00'),
				net_revenue: '2000.00',
				gross_profit: '2000.00',
				operating_profit: '500.00',
				net_profit: '500.00'
			});
		}
		if (p.endsWith('/reports/trial-balance')) {
			return json({
				as_of: '2026-03-31',
				currency: 'SAR',
				rows: [
					{
						account_id: 'a-bank',
						code: '1120',
						name_en: 'bank',
						name_ar: 'bank',
						account_type: 'asset',
						debit: '800.00',
						credit: '0.00'
					},
					{
						account_id: 'a-cash',
						code: '1110',
						name_en: 'cash',
						name_ar: 'cash',
						account_type: 'asset',
						debit: '200.00',
						credit: '0.00'
					},
					{
						account_id: 'a-rev',
						code: '4100',
						name_en: 'rev',
						name_ar: 'rev',
						account_type: 'revenue',
						debit: '0.00',
						credit: '1000.00'
					}
				],
				total_debit: '1000.00',
				total_credit: '1000.00',
				balanced: true
			});
		}
		if (p.endsWith('/vat/threshold')) {
			return json({
				taxable_supplies: '2000.00',
				voluntary_threshold: '187500.00',
				mandatory_threshold: '375000.00',
				status: 'below',
				vat_registered: true
			});
		}
		if (p.endsWith('/invoices/unpaid')) return json({ items: [], total: 0 });
		if (p.endsWith('/invoices/doc-1')) return json(SALE);
		if (p.endsWith('/invoices/doc-1/credit-notes')) {
			return json(
				{
					...SALE,
					credited: '57.50',
					credit_notes: [
						{
							...SALE.document,
							id: 'doc-2',
							doc_type: 'credit_note',
							number: 'CN-000002',
							total: '57.50',
							credit_reason: body.reason
						}
					]
				},
				201
			);
		}
		return json({ items: [], total: 0 });
	});

	await page.goto(path);
	return calls;
}

test.use({ viewport: { width: 1280, height: 900 } });

test('the owner sets the books up, then sees the month at a glance', async ({ page }) => {
	const calls = await open(page, { setUp: false, path: '/app/accounting' });

	await expect(page.getByRole('heading', { name: 'Set up your books' })).toBeVisible();
	await page.getByLabel('The business is registered for VAT with ZATCA').check();
	await page.getByLabel('VAT number').fill('310122393500003');
	await page.getByRole('button', { name: 'Set up books' }).click();

	await expect(page.getByText('Profit this month')).toBeVisible();
	const setup = calls.find((c) => c.path.endsWith('/setup'));
	expect(setup?.body).toMatchObject({ vat_registered: true, vat_number: '310122393500003' });
	// Bank 800 and cash 200 add up on the cash card.
	await expect(page.getByText('SAR 1,000.00').first()).toBeVisible();
	await expect(page.getByText('SAR 500.00').first()).toBeVisible();
});

test('a sale prints as a simplified tax invoice, and a credit note never edits it', async ({
	page
}) => {
	const calls = await open(page, { path: '/app/accounting/sales/doc-1' });

	const receipt = page.getByRole('article', { name: 'Receipt INV-000001' });
	await expect(receipt).toContainText('فاتورة ضريبية مبسطة');
	await expect(receipt).toContainText('310122393500003');
	await expect(receipt.getByRole('img', { name: 'ZATCA QR code' })).toBeVisible();

	await page.getByRole('button', { name: 'Issue a credit note' }).click();
	const dialog = page.getByRole('dialog', { name: 'Issue a credit note' });
	await dialog.getByLabel('Amount to credit, VAT included').fill('57.50');
	await dialog.getByLabel('Reason').fill('Half the service');
	await dialog.getByRole('button', { name: 'Issue credit note' }).click();

	await expect(page.getByText('CN-000002')).toBeVisible();
	const credit = calls.find((c) => c.path.endsWith('/credit-notes'));
	expect(credit?.body).toMatchObject({
		amount: '57.50',
		reason: 'Half the service',
		refund_tender: 'cash'
	});
});

test('the chart of accounts shows balances, finds an account and renames it in place', async ({
	page
}) => {
	const calls = await open(page, { setUp: true, path: '/app/accounting/accounts' });

	// Bank 800 + cash 200 = assets 1,000; revenue's credit balance shows as earned.
	const equation = page.getByRole('region', { name: 'The accounting equation' });
	await expect(equation).toContainText('SAR 1,000.00');
	await expect(equation).toContainText('The books balance');
	const bank = page.getByRole('row', { name: /^1120/ });
	await expect(bank).toContainText('SAR 800.00');
	await expect(bank.getByRole('link', { name: 'SAR 800.00' })).toHaveAttribute(
		'href',
		/report=general-ledger&account=a-bank/
	);

	await page.getByRole('searchbox', { name: 'Search accounts' }).fill('41');
	await expect(page.getByRole('row', { name: /^1120/ })).toHaveCount(0);
	const revenue = page.getByRole('row', { name: /^4100/ });
	await expect(revenue).toContainText('SAR 1,000.00');

	await page.getByRole('button', { name: 'Edit service_revenue' }).click();
	const form = page.getByRole('form', { name: 'Edit account 4100' });
	await expect(form.getByLabel('Code')).toBeDisabled();
	await form.getByLabel('Name (English)').fill('Hair and beauty services');
	await form.getByRole('button', { name: 'Save' }).click();

	await expect(page.getByText('Account saved.')).toBeVisible();
	const patch = calls.find((c) => c.method === 'PATCH');
	// A standard account is renamed only: no code, group or status in the patch.
	expect(patch?.body).toEqual({ name_en: 'Hair and beauty services', name_ar: 'service_revenue' });
});

test('the settings page opens without an error, its details folded away', async ({ page }) => {
	/** @type {string[]} */
	const problems = [];
	page.on('pageerror', (err) => problems.push(err.message));
	page.on('console', (msg) => msg.type() === 'error' && problems.push(msg.text()));
	await open(page, { setUp: true, path: '/app/accounting/settings' });

	await expect(page.getByRole('heading', { name: 'On your invoices' })).toBeVisible();
	await expect(page.getByLabel('Commercial registration (CR)')).toBeHidden();
	await page.locator('summary', { hasText: 'Invoice details' }).click();
	await expect(page.getByLabel('Legal name (English)')).toHaveAttribute(
		'placeholder',
		'Rose Salon'
	);
	// The form is live: the VAT number goes and comes back with its tick.
	await expect(page.getByLabel('VAT number')).toBeVisible();
	await page.getByLabel('Registered for VAT').uncheck();
	await expect(page.getByLabel('VAT number')).toBeHidden();
	await page.getByLabel('Registered for VAT').check();
	await expect(page.getByLabel('VAT number')).toBeVisible();
	expect(problems).toEqual([]);

	// The CSP refuses inline handlers, so the server's HTML must carry none
	// (Svelte writes onload/onerror on a <link> or <img> with spread attributes).
	const html = await (await page.request.get('/app/accounting/settings')).text();
	expect(html.match(/<[a-z]+\s[^>]*\bon[a-z]+="[^"]*"/gi) ?? []).toEqual([]);
});
