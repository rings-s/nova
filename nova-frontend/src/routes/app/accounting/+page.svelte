<script>
	import { t } from '$lib/i18n/index.svelte.js';
	/**
	 * Accounting at a glance: this month's revenue and profit, the money on
	 * hand, what customers and suppliers owe, and VAT: what is building up once
	 * the business is registered, the registration threshold until then.
	 */
	import { resolve } from '$app/paths';
	import { tenantStore } from '$lib/stores/tenant.svelte.js';
	import { businessStore } from '$lib/stores/business.svelte.js';
	import { accountingStore } from '$lib/stores/accounting.svelte.js';
	import { getReport, getVatThreshold, listUnpaidInvoices } from '$lib/api/accounting.js';
	import { errorMessage } from '$lib/utils/errors.js';
	import { formatMoney } from '$lib/utils/money.js';
	import { formatDate } from '$lib/utils/datetime.js';
	import { monthStart, today, toCents, fromCents } from '$lib/components/accounting/dates.js';

	import Alert from '$lib/components/ui/Alert.svelte';
	import Badge from '$lib/components/ui/Badge.svelte';
	import Button from '$lib/components/ui/Button.svelte';
	import Card from '$lib/components/ui/Card.svelte';
	import StatCard from '$lib/components/ui/StatCard.svelte';

	let tenantId = $derived(/** @type {string} */ (tenantStore.activeTenantId));
	let businessId = $derived(/** @type {string} */ (businessStore.activeBusinessId));
	let currency = $derived(accountingStore.settings?.currency ?? 'SAR');

	let loading = $state(true);
	let error = $state(/** @type {string|null} */ (null));
	/** @type {any} */
	let pnl = $state(null);
	/** @type {Record<string, number>} */
	let balances = $state({});
	/** @type {import('$lib/api/accounting.js').InvoiceView[]} */
	let unpaid = $state([]);
	let threshold = $state(/** @type {Awaited<ReturnType<typeof getVatThreshold>>|null} */ (null));

	$effect(() => {
		if (!tenantId || !businessId) return;
		let cancelled = false;
		loading = true;
		error = null;
		Promise.all([
			getReport(tenantId, businessId, 'profit-and-loss', {
				date_from: monthStart(),
				date_to: today()
			}),
			getReport(tenantId, businessId, 'trial-balance', { as_of: today() }),
			listUnpaidInvoices(tenantId, businessId),
			getVatThreshold(tenantId, businessId)
		])
			.then(([profit, trial, open, vat]) => {
				if (cancelled) return;
				pnl = profit;
				const keys = Object.fromEntries(
					accountingStore.accounts.map((a) => [a.id, a.system_key ?? a.code])
				);
				/** @type {Record<string, number>} */
				const next = {};
				for (const row of trial.rows) {
					next[keys[row.account_id] ?? row.code] = toCents(row.debit) - toCents(row.credit);
				}
				balances = next;
				unpaid = open.items;
				threshold = vat;
			})
			.catch((err) => {
				if (!cancelled) error = errorMessage(err);
			})
			.finally(() => {
				if (!cancelled) loading = false;
			});
		return () => {
			cancelled = true;
		};
	});

	/** @param {...string} keys */
	const sum = (...keys) => fromCents(keys.reduce((total, key) => total + (balances[key] ?? 0), 0));
	/** Credit balances (owed by the business) read as positive. @param {...string} keys */
	const owed = (...keys) =>
		fromCents(-keys.reduce((total, key) => total + (balances[key] ?? 0), 0));

	let thresholdShare = $derived(
		threshold
			? Math.min(Number(threshold.taxable_supplies) / Number(threshold.mandatory_threshold), 1)
			: 0
	);
</script>

{#if error}
	<Alert tone="error">{error}</Alert>
{:else}
	<div class="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
		<StatCard
			label={t('Revenue this month')}
			value={formatMoney(pnl?.net_revenue, currency)}
			hint={t('Without VAT, after discounts')}
			icon="trending-up"
			{loading}
			href={resolve('/app/accounting/reports')}
		/>
		<StatCard
			label={t('Profit this month')}
			value={formatMoney(pnl?.net_profit, currency)}
			hint={t('Revenue less costs and expenses')}
			icon="chart-bar"
			{loading}
		/>
		<StatCard
			label={t('Cash and bank')}
			value={formatMoney(sum('cash', 'bank'), currency)}
			hint={t('{amount} on the card terminal, {nuvyra} with Nuvyra', {
				amount: formatMoney(sum('card_clearing'), currency),
				nuvyra: formatMoney(sum('due_from_nuvyra'), currency)
			})}
			icon="credit-card"
			{loading}
		/>
		<StatCard
			label={t('Customers owe you')}
			value={formatMoney(sum('receivables'), currency)}
			hint={t('Invoices not yet paid')}
			icon="receipt"
			{loading}
			href={resolve('/app/accounting/sales')}
		/>
		<StatCard
			label={t('You owe suppliers')}
			value={formatMoney(owed('payables'), currency)}
			hint={t('Bills not yet paid')}
			icon="inbox"
			{loading}
			href={resolve('/app/accounting/expenses')}
		/>
		{#if accountingStore.settings?.vat_registered}
			<StatCard
				label={t('VAT building up')}
				value={formatMoney(owed('output_vat', 'input_vat', 'vat_payable'), currency)}
				hint={t('Output VAT less input VAT, not yet paid')}
				icon="shield-check"
				{loading}
				href={resolve('/app/accounting/vat')}
			/>
		{/if}
	</div>

	{#if threshold && !threshold.vat_registered}
		<Card padding="md" class="mt-6">
			<div class="flex flex-wrap items-center justify-between gap-3">
				<div>
					<h2 class="text-sm font-medium text-fg">{t('VAT registration threshold')}</h2>
					<p class="mt-1 text-sm text-fg-muted">
						{t('{amount} of sales in the last 12 months. Registration is required above {limit}.', {
							amount: formatMoney(threshold.taxable_supplies, currency),
							limit: formatMoney(threshold.mandatory_threshold, currency)
						})}
					</p>
				</div>
				{#if threshold.status === 'mandatory'}
					<Badge tone="error">{t('Register for VAT now')}</Badge>
				{:else if threshold.status === 'voluntary'}
					<Badge tone="warning">{t('You may register voluntarily')}</Badge>
				{/if}
			</div>
			<div class="mt-3 h-2 overflow-hidden rounded-full bg-surface-sunken" aria-hidden="true">
				<div
					class={[
						'h-full rounded-full',
						threshold.status === 'mandatory' ? 'bg-red-500' : 'bg-brand-600'
					].join(' ')}
					style:width={`${thresholdShare * 100}%`}
				></div>
			</div>
		</Card>
	{/if}

	<section class="mt-8">
		<div class="mb-3 flex items-baseline justify-between">
			<h2 class="text-sm font-medium text-fg">{t('Unpaid invoices')}</h2>
			<Button size="sm" variant="ghost" href={resolve('/app/accounting/sales')}>
				{t('All sales')}
			</Button>
		</div>
		{#if !loading && unpaid.length === 0}
			<p class="rounded-control bg-surface-sunken px-4 py-3 text-sm text-fg-muted">
				{t('Every invoice is paid.')}
			</p>
		{:else}
			<ul
				class="divide-y divide-line-subtle rounded-card border border-line bg-surface shadow-card"
			>
				{#each unpaid.slice(0, 6) as view (view.document.id)}
					<li>
						<a
							href={resolve('/app/accounting/sales/[id]', { id: view.document.id })}
							class="flex items-center justify-between gap-3 px-5 py-3 focus-ring hover:bg-surface-sunken"
						>
							<span class="min-w-0">
								<span class="block text-sm font-medium text-fg">{view.document.number}</span>
								<span class="block text-xs text-fg-muted">
									{formatDate(view.document.issue_date)}
								</span>
							</span>
							<span class="text-sm font-medium text-fg tabular-nums">
								{formatMoney(view.outstanding, currency)}
							</span>
						</a>
					</li>
				{/each}
			</ul>
		{/if}
	</section>
{/if}
