<script>
	import { t, m } from '$lib/i18n/index.svelte.js';
	/**
	 * Sales: every invoice and credit note, newest number first, with the
	 * month's summary (net, VAT, tips, by tender) above.
	 */
	import { resolve } from '$app/paths';
	import { tenantStore } from '$lib/stores/tenant.svelte.js';
	import { businessStore } from '$lib/stores/business.svelte.js';
	import { accountingStore } from '$lib/stores/accounting.svelte.js';
	import { getSalesSummary, listSalesDocuments } from '$lib/api/accounting.js';
	import { errorMessage } from '$lib/utils/errors.js';
	import { formatMoney } from '$lib/utils/money.js';
	import { formatDate } from '$lib/utils/datetime.js';
	import { monthStart, today } from '$lib/components/accounting/dates.js';

	import Alert from '$lib/components/ui/Alert.svelte';
	import Badge from '$lib/components/ui/Badge.svelte';
	import EmptyState from '$lib/components/ui/EmptyState.svelte';
	import Icon from '$lib/components/ui/Icon.svelte';
	import Input from '$lib/components/ui/Input.svelte';
	import Pagination from '$lib/components/ui/Pagination.svelte';
	import Skeleton from '$lib/components/ui/Skeleton.svelte';
	import StatCard from '$lib/components/ui/StatCard.svelte';

	let tenantId = $derived(/** @type {string} */ (tenantStore.activeTenantId));
	let businessId = $derived(/** @type {string} */ (businessStore.activeBusinessId));
	let currency = $derived(accountingStore.settings?.currency ?? 'SAR');

	const limit = 25;
	let offset = $state(0);
	let dateFrom = $state(monthStart());
	let dateTo = $state(today());
	let loading = $state(true);
	let error = $state(/** @type {string|null} */ (null));
	let documents = $state(/** @type {import('$lib/api/accounting.js').SalesDocument[]} */ ([]));
	/** @type {any} */
	let summary = $state(null);

	$effect(() => {
		if (!tenantId || !businessId) return;
		const query = { date_from: dateFrom, date_to: dateTo };
		const page = { ...query, limit, offset };
		let cancelled = false;
		loading = true;
		error = null;
		Promise.all([
			listSalesDocuments(tenantId, businessId, page),
			getSalesSummary(tenantId, businessId, query)
		])
			.then(([docs, totals]) => {
				if (cancelled) return;
				documents = docs.items;
				summary = totals;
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

	/** @type {Record<string, string>} */
	const TENDERS = {
		cash: m('Cash'),
		card_terminal: m('Card'),
		bank_transfer: m('Bank transfer'),
		online: m('Online')
	};
</script>

<div class="mb-5 flex flex-wrap items-end gap-3">
	<Input type="date" label={t('From')} bind:value={dateFrom} class="w-44" />
	<Input type="date" label={t('To')} bind:value={dateTo} class="w-44" />
</div>

{#if error}
	<Alert tone="error">{error}</Alert>
{:else}
	<div class="mb-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
		<StatCard
			label={t('Net sales')}
			value={formatMoney(summary?.net_sales, currency)}
			hint={t('Without VAT, less credit notes')}
			{loading}
		/>
		<StatCard label={t('VAT charged')} value={formatMoney(summary?.vat, currency)} {loading} />
		<StatCard label={t('Tips')} value={formatMoney(summary?.tips, currency)} {loading} />
		<StatCard
			label={t('Invoices')}
			value={summary ? String(summary.invoices) : '—'}
			hint={summary
				? Object.entries(summary.by_tender)
						.map(
							([tender, amount]) =>
								`${t(TENDERS[tender] ?? tender)} ${formatMoney(String(amount), currency)}`
						)
						.join(' · ')
				: null}
			{loading}
		/>
	</div>

	{#if loading && documents.length === 0}
		<Skeleton class="h-64 rounded-card" />
	{:else if documents.length === 0}
		<EmptyState
			title={t('No sales in this period')}
			description={t('Invoices appear here as you check customers out.')}
		>
			{#snippet icon()}<Icon name="receipt" class="size-6" />{/snippet}
		</EmptyState>
	{:else}
		<div class="overflow-x-auto rounded-card border border-line bg-surface shadow-card">
			<table class="w-full min-w-[560px] text-sm">
				<thead>
					<tr class="border-b border-line bg-surface-sunken text-xs text-fg-muted">
						<th scope="col" class="px-5 py-2.5 text-start font-medium">{t('Number')}</th>
						<th scope="col" class="px-4 py-2.5 text-start font-medium">{t('Date')}</th>
						<th scope="col" class="px-4 py-2.5 text-start font-medium">{t('Customer')}</th>
						<th scope="col" class="px-4 py-2.5 text-end font-medium">{t('VAT')}</th>
						<th scope="col" class="px-5 py-2.5 text-end font-medium">{t('Total')}</th>
					</tr>
				</thead>
				<tbody class="divide-y divide-line-subtle">
					{#each documents as doc (doc.id)}
						<tr class="hover:bg-surface-sunken">
							<th scope="row" class="px-5 py-3 text-start font-medium">
								<a
									href={resolve('/app/accounting/sales/[id]', { id: doc.id })}
									class="rounded text-fg focus-ring hover:underline"
								>
									{doc.number}
								</a>
								{#if doc.doc_type === 'credit_note'}
									<Badge tone="warning" size="sm" class="ms-2">{t('Credit note')}</Badge>
								{/if}
							</th>
							<td class="px-4 py-3 text-fg-muted">{formatDate(doc.issue_date)}</td>
							<td class="px-4 py-3 text-fg-muted">{doc.customer_name ?? '—'}</td>
							<td class="px-4 py-3 text-end tabular-nums">{formatMoney(doc.vat_total, currency)}</td
							>
							<td class="px-5 py-3 text-end font-medium tabular-nums">
								{doc.doc_type === 'credit_note' ? '−' : ''}{formatMoney(doc.total, currency)}
							</td>
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
		<div class="mt-4">
			<Pagination
				{offset}
				{limit}
				itemCount={documents.length}
				hasNextPage={documents.length === limit}
				onchange={(next) => (offset = next)}
			/>
		</div>
	{/if}
{/if}
