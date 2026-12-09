import { expect, test } from '@playwright/test';

// Checking a customer out from the day sheet, against a stubbed API: the
// shapes are `nova_backend/app/modules/accounting/schemas.py`.

const TENANT = 'tenant-desk';
const BUSINESS = 'business-desk';
const cors = { 'access-control-allow-origin': '*' };

/** @param {object} value */
const base64url = (value) => Buffer.from(JSON.stringify(value)).toString('base64url');

const now = new Date();
const starts = new Date(now.getTime() - 60 * 60 * 1000);

const BOOKING = {
	id: 'booking-1',
	tenant_id: TENANT,
	business_id: BUSINESS,
	location_id: 'loc-1',
	service_id: 'svc-1',
	provider_id: 'prov-1',
	customer_id: 'cus-1',
	starts_at: starts.toISOString(),
	ends_at: now.toISOString(),
	price: '172.50',
	currency: 'SAR',
	status: 'in_service',
	source: 'reception',
	cancellation_reason: null,
	notes: null,
	discount_amount: '0.00'
};

const LINE = {
	description_en: 'Colour (Sara)',
	description_ar: 'صبغة (سارة)',
	quantity: 1,
	unit_price: '172.50',
	discount: '17.25',
	net: '135.00',
	vat_rate: '0.1500',
	vat: '20.25',
	total: '155.25',
	service_id: 'svc-1',
	provider_id: 'prov-1'
};

/**
 * @param {import('@playwright/test').Page} page
 * @param {string[]} permissions
 */
async function openDaySheet(page, permissions) {
	const issuedAt = Math.floor(Date.now() / 1000);
	const token = [
		base64url({ alg: 'HS256', typ: 'JWT' }),
		base64url({
			sub: 'user-1',
			kind: 'staff',
			tenants: [TENANT],
			roles: ['receptionist'],
			iat: issuedAt,
			exp: issuedAt + 3600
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
		const body = request.postDataJSON();
		calls.push({ method: request.method(), path, body });
		const json = (/** @type {object} */ value, status = 200) =>
			route.fulfill({ status, headers: cors, json: value });

		if (path === `/tenants/${TENANT}/memberships/me`) {
			return json({ role: 'receptionist', permissions, manageable_roles: [] });
		}
		if (path === '/tenants')
			return json({ items: [{ id: TENANT, name_en: 'Desk', name_ar: 'مكتب' }] });
		if (path.endsWith('/locations')) {
			return json({ items: [{ id: 'loc-1', name_en: 'Main', name_ar: 'الرئيسي' }], total: 1 });
		}
		if (path.endsWith('/providers')) {
			return json({ items: [{ id: 'prov-1', name_en: 'Sara', name_ar: 'سارة' }], total: 1 });
		}
		if (path.includes('/bookings/calendar/')) return json({ items: [BOOKING] });
		if (path.endsWith('/books-status')) {
			return json({
				set_up: true,
				vat_registered: true,
				discount_limit_pct: '10.00',
				lock_date: null
			});
		}
		if (path.endsWith('/bookings/booking-1/checkout') && request.method() === 'GET') {
			return json({
				booking_id: 'booking-1',
				status: 'in_service',
				lines: [{ ...LINE, discount: '0.00', net: '150.00', vat: '22.50', total: '172.50' }],
				vat_applies: true,
				total: '172.50',
				deposits: '50.00',
				to_pay: '122.50',
				discount: '0.00',
				discount_limit_pct: '10.00',
				invoice_id: null
			});
		}
		if (path.endsWith('/bookings/booking-1/checkout')) {
			return json(
				{
					change_due: '74.75',
					invoice: {
						document: {
							id: 'doc-1',
							business_id: BUSINESS,
							doc_type: 'invoice',
							is_simplified_tax_invoice: true,
							number: 'INV-000001',
							icv: 1,
							uuid: '7f1c2c64-1f1a-4f0e-9d7b-2b8f5d1e0a11',
							issued_at: now.toISOString(),
							issue_date: now.toISOString().slice(0, 10),
							seller: {
								name_en: 'Rose Salon',
								name_ar: 'صالون الورد',
								vat_registered: true,
								vat_number: '310122393500003',
								cr_number: null,
								address: null
							},
							lines: [LINE],
							subtotal: '135.00',
							discount_total: '17.25',
							vat_total: '20.25',
							total: '155.25',
							currency: 'SAR',
							qr: 'AQxSb3Nl',
							invoice_hash: 'h',
							previous_invoice_hash: 'p',
							location_id: 'loc-1',
							booking_id: 'booking-1',
							customer_id: 'cus-1',
							customer_name: null,
							original_invoice_id: null,
							credit_reason: null
						},
						payments: [],
						tips: [{ id: 'tip-1', provider_id: 'prov-1', tender: 'cash', amount: '20.00' }],
						credit_notes: [],
						paid: '155.25',
						refunded: '0.00',
						credited: '0.00',
						tips_total: '20.00',
						balance: '0.00',
						outstanding: '0.00'
					}
				},
				201
			);
		}
		if (path.endsWith('/bookings/booking-1')) return json({ ...BOOKING, status: 'completed' });
		return json({ items: [], total: 0 });
	});

	await page.goto('/app/bookings');
	return calls;
}

test.use({ viewport: { width: 1280, height: 900 } });

test('the front desk checks a customer out, with deposit, discount, cash change and a tip', async ({
	page
}) => {
	const calls = await openDaySheet(page, ['view_customers', 'take_payments']);

	await page.getByRole('button', { name: 'Check out' }).click();
	const dialog = page.getByRole('dialog', { name: 'Check out' });
	await expect(dialog.getByText('Paid online already')).toBeVisible();

	await dialog.locator('summary', { hasText: 'Discount' }).click();
	await dialog.getByLabel('Discount, VAT included').fill('17.25');
	await dialog.getByLabel('Amount').fill('180.00');
	await dialog.getByLabel('Tip for the provider').fill('20.00');
	// 172.50 − 17.25 discount − 50.00 deposit = 105.25; 180.00 handed over.
	await expect(dialog.getByText('Change to give back: SAR 74.75')).toBeVisible();

	await dialog.getByRole('button', { name: 'Complete and check out' }).click();
	const done = page.getByRole('dialog', { name: 'Checked out' });
	await expect(done.getByText('Give back SAR 74.75')).toBeVisible();
	await expect(done.getByRole('article', { name: 'Receipt INV-000001' })).toContainText(
		'فاتورة ضريبية مبسطة'
	);

	const posted = calls.find((c) => c.method === 'POST' && c.path.endsWith('/checkout'));
	expect(posted?.body).toEqual({
		discount: '17.25',
		tenders: [{ tender: 'cash', amount: '180.00', reference: null }],
		tips: [{ tender: 'cash', amount: '20.00', provider_id: null }]
	});
});

test('without take_payments, the day sheet offers no checkout', async ({ page }) => {
	await openDaySheet(page, ['view_customers']);
	await expect(page.getByRole('button', { name: 'Complete' })).toBeVisible();
	await expect(page.getByRole('button', { name: 'Check out' })).toHaveCount(0);
});
