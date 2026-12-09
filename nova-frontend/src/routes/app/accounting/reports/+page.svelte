<script>
	import { t, i18n } from '$lib/i18n/index.svelte.js';
	/**
	 * The financial statements: profit and loss, balance sheet, cash flow,
	 * trial balance and one account's general ledger, each exportable as CSV
	 * (in the app's language) for an accountant or the bank.
	 */
	import { page } from '$app/state';
	import { tenantStore } from '$lib/stores/tenant.svelte.js';
	import { businessStore } from '$lib/stores/business.svelte.js';
	import { accountingStore } from '$lib/stores/accounting.svelte.js';
	import { toastStore } from '$lib/stores/toast.svelte.js';
	import { downloadReport, getReport } from '$lib/api/accounting.js';
	import { errorMessage } from '$lib/utils/errors.js';
	import { formatMoney } from '$lib/utils/money.js';
	import { formatDate } from '$lib/utils/datetime.js';
	import { monthStart, today } from '$lib/components/accounting/dates.js';

	import ReportSection from '$lib/components/accounting/ReportSection.svelte';
	import Alert from '$lib/components/ui/Alert.svelte';
	import Badge from '$lib/components/ui/Badge.svelte';
	import Button from '$lib/components/ui/Button.svelte';
	import Icon from '$lib/components/ui/Icon.svelte';
	import Input from '$lib/components/ui/Input.svelte';
	import Select from '$lib/components/ui/Select.svelte';
	import Skeleton from '$lib/components/ui/Skeleton.svelte';
	import Tabs from '$lib/components/ui/Tabs.svelte';

	/** @typedef {import('$lib/api/accounting.js').ReportName} ReportName */

	let tenantId = $derived(/** @type {string} */ (tenantStore.activeTenantId));
	let businessId = $derived(/** @type {string} */ (businessStore.activeBusinessId));
	let currency = $derived(accountingStore.settings?.currency ?? 'SAR');

	// A link may open a report directly: `?report=general-ledger&account=<id>`
	// (the chart of accounts does, for each account's ledger).
	const REPORTS = [
		'profit-and-loss',
		'balance-sheet',
		'cash-flow',
		'trial-balance',
		'general-ledger'
	];
	const requested = page.url.searchParams.get('report') ?? '';
	let report = $state(
		/** @type {ReportName} */ (REPORTS.includes(requested) ? requested : 'profit-and-loss')
	);
	let dateFrom = $state(
		requested === 'general-ledger'
			? (accountingStore.settings?.books_start_date ?? monthStart())
			: monthStart()
	);
	let dateTo = $state(today());
	let asOf = $state(today());
	let accountId = $state(page.url.searchParams.get('account') ?? '');

	let usesRange = $derived(report !== 'trial-balance' && report !== 'balance-sheet');
	let query = $derived(
		/** @type {Record<string, string|undefined>} */ (
			usesRange
				? {
						date_from: dateFrom,
						date_to: dateTo,
						account_id: report === 'general-ledger' ? accountId : undefined
					}
				: { as_of: asOf }
		)
	);

	let loading = $state(false);
	let error = $state(/** @type {string|null} */ (null));
	/** @type {any} */
	let data = $state(null);
	let exporting = $state(false);

	$effect(() => {
		if (!tenantId || !businessId) return;
		if (report === 'general-ledger' && !accountId) {
			data = null;
			return;
		}
		const name = report;
		const params = query;
		let cancelled = false;
		loading = true;
		error = null;
		getReport(tenantId, businessId, name, params)
			.then((result) => {
				if (!cancelled) data = { name, result };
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

	async function exportCsv() {
		exporting = true;
		try {
			await downloadReport(tenantId, businessId, report, { ...query, locale: i18n.locale });
		} catch (err) {
			toastStore.fromError(err);
		} finally {
			exporting = false;
		}
	}

	/** @param {string|number} amount */
	function figure(amount) {
		const value = Number(amount);
		const text = formatMoney(Math.abs(value), currency);
		return value < 0 ? `(${text})` : text;
	}

	let accountOptions = $derived([
		{ value: '', label: t('Choose an account') },
		...accountingStore.accounts.map((a) => ({
			value: a.id,
			label: `${a.code} · ${i18n.locale === 'ar' ? a.name_ar : a.name_en}`
		}))
	]);
</script>

<div class="mb-4 overflow-x-auto">
	<Tabs
		tabs={[
			{ id: 'profit-and-loss', label: t('Profit and loss') },
			{ id: 'balance-sheet', label: t('Balance sheet') },
			{ id: 'cash-flow', label: t('Cash flow') },
			{ id: 'trial-balance', label: t('Trial balance') },
			{ id: 'general-ledger', label: t('General ledger') }
		]}
		bind:active={report}
	/>
</div>

<div class="mb-5 flex flex-wrap items-end gap-3">
	{#if usesRange}
		<Input type="date" label={t('From')} bind:value={dateFrom} class="w-44" />
		<Input type="date" label={t('To')} bind:value={dateTo} class="w-44" />
	{:else}
		<Input type="date" label={t('As of')} bind:value={asOf} class="w-44" />
	{/if}
	{#if report === 'general-ledger'}
		<Select label={t('Account')} bind:value={accountId} options={accountOptions} class="w-72" />
	{/if}
	<Button
		variant="outline"
		onclick={exportCsv}
		loading={exporting}
		disabled={!data || (report === 'general-ledger' && !accountId)}
	>
		<Icon name="arrow-down" class="size-4" />
		{t('Export CSV')}
	</Button>
</div>

{#if error}
	<Alert tone="error">{error}</Alert>
{:else if report === 'general-ledger' && !accountId}
	<p class="rounded-control bg-surface-sunken px-4 py-3 text-sm text-fg-muted">
		{t('Choose an account to see its entries.')}
	</p>
{:else if loading || !data || data.name !== report}
	<Skeleton class="h-72 rounded-card" />
{:else}
	{@const r = data.result}
	<div class="overflow-x-auto rounded-card border border-line bg-surface shadow-card">
		{#if report === 'profit-and-loss'}
			<table class="w-full min-w-[480px] text-sm">
				<ReportSection section={r.revenue} {currency} />
				<ReportSection section={r.cost_of_services} {currency} />
				<tbody>
					<tr class="border-t-2 border-line">
						<td class="w-20"></td>
						<th scope="row" class="px-2 py-3 text-start font-medium text-fg">{t('Gross profit')}</th
						>
						<td class="px-5 py-3 text-end font-medium tabular-nums">{figure(r.gross_profit)}</td>
					</tr>
				</tbody>
				<ReportSection section={r.operating_expenses} {currency} />
				<ReportSection section={r.other_expenses} {currency} />
				<tbody>
					<tr class="border-t-2 border-line bg-surface-sunken">
						<td></td>
						<th scope="row" class="px-2 py-3 text-start text-base font-medium text-fg">
							{t('Net profit')}
						</th>
						<td class="px-5 py-3 text-end text-base font-medium tabular-nums">
							{figure(r.net_profit)}
						</td>
					</tr>
				</tbody>
			</table>
		{:else if report === 'balance-sheet'}
			<table class="w-full min-w-[480px] text-sm">
				<ReportSection section={r.current_assets} {currency} />
				<ReportSection section={r.non_current_assets} {currency} />
				<tbody>
					<tr class="border-t-2 border-line">
						<td class="w-20"></td>
						<th scope="row" class="px-2 py-3 text-start font-medium">{t('Total assets')}</th>
						<td class="px-5 py-3 text-end font-medium tabular-nums">{figure(r.total_assets)}</td>
					</tr>
				</tbody>
				<ReportSection section={r.current_liabilities} {currency} />
				<ReportSection section={r.non_current_liabilities} {currency} />
				<ReportSection section={r.equity} {currency} />
				<tbody>
					<tr class="border-t border-line-subtle">
						<td></td>
						<td class="px-2 py-2 text-fg">{t('Earlier years’ profit')}</td>
						<td class="px-5 py-2 text-end tabular-nums">{figure(r.retained_earnings)}</td>
					</tr>
					<tr class="border-t border-line-subtle">
						<td></td>
						<td class="px-2 py-2 text-fg">{t('This year’s profit')}</td>
						<td class="px-5 py-2 text-end tabular-nums">{figure(r.current_year_earnings)}</td>
					</tr>
					<tr class="border-t-2 border-line bg-surface-sunken">
						<td></td>
						<th scope="row" class="px-2 py-3 text-start font-medium">
							{t('Total liabilities and equity')}
						</th>
						<td class="px-5 py-3 text-end font-medium tabular-nums">
							{figure(String(Number(r.total_liabilities) + Number(r.total_equity)))}
						</td>
					</tr>
				</tbody>
			</table>
			<p class="border-t border-line px-5 py-3 text-xs">
				{#if r.balanced}
					<Badge tone="success" size="sm">{t('Balanced')}</Badge>
				{:else}
					<Badge tone="error" size="sm">{t('Does not balance: contact support')}</Badge>
				{/if}
			</p>
		{:else if report === 'cash-flow'}
			<table class="w-full min-w-[560px] text-sm">
				<thead>
					<tr class="border-b border-line bg-surface-sunken text-xs text-fg-muted">
						<th scope="col" class="px-5 py-2.5 text-start font-medium">{t('Item')}</th>
						<th scope="col" class="px-4 py-2.5 text-end font-medium">{t('In')}</th>
						<th scope="col" class="px-4 py-2.5 text-end font-medium">{t('Out')}</th>
						<th scope="col" class="px-5 py-2.5 text-end font-medium">{t('Net')}</th>
					</tr>
				</thead>
				<tbody>
					<tr>
						<td class="px-5 py-2.5 font-medium">{t('Opening cash')}</td>
						<td></td>
						<td></td>
						<td class="px-5 py-2.5 text-end tabular-nums">{figure(r.opening_cash)}</td>
					</tr>
				</tbody>
				{#each r.sections as section (section.activity)}
					<tbody>
						<tr class="border-t border-line">
							<th
								colspan="4"
								scope="colgroup"
								class="px-5 pt-4 pb-1 text-start text-xs font-medium text-fg-muted uppercase"
							>
								{i18n.locale === 'ar' ? section.title_ar : section.title_en}
							</th>
						</tr>
						{#each section.lines as line, index (index)}
							<tr>
								<td class="px-5 py-2">{i18n.locale === 'ar' ? line.label_ar : line.label_en}</td>
								<td class="px-4 py-2 text-end tabular-nums">{figure(line.inflow)}</td>
								<td class="px-4 py-2 text-end tabular-nums">{figure(line.outflow)}</td>
								<td class="px-5 py-2 text-end tabular-nums">{figure(line.net)}</td>
							</tr>
						{/each}
						<tr class="border-t border-line-subtle">
							<td class="px-5 py-2 font-medium">{t('Net')}</td>
							<td></td>
							<td></td>
							<td class="px-5 py-2 text-end font-medium tabular-nums">{figure(section.net)}</td>
						</tr>
					</tbody>
				{/each}
				<tbody>
					<tr class="border-t-2 border-line bg-surface-sunken">
						<th scope="row" class="px-5 py-3 text-start font-medium">{t('Closing cash')}</th>
						<td></td>
						<td></td>
						<td class="px-5 py-3 text-end font-medium tabular-nums">{figure(r.closing_cash)}</td>
					</tr>
				</tbody>
			</table>
		{:else if report === 'trial-balance'}
			<table class="w-full min-w-[520px] text-sm">
				<thead>
					<tr class="border-b border-line bg-surface-sunken text-xs text-fg-muted">
						<th scope="col" class="w-20 px-5 py-2.5 text-start font-medium">{t('Code')}</th>
						<th scope="col" class="px-2 py-2.5 text-start font-medium">{t('Account')}</th>
						<th scope="col" class="px-4 py-2.5 text-end font-medium">{t('Debit')}</th>
						<th scope="col" class="px-5 py-2.5 text-end font-medium">{t('Credit')}</th>
					</tr>
				</thead>
				<tbody class="divide-y divide-line-subtle">
					{#each r.rows as row (row.account_id)}
						<tr>
							<td class="px-5 py-2 text-xs text-fg-subtle tabular-nums">{row.code}</td>
							<td class="px-2 py-2">{i18n.locale === 'ar' ? row.name_ar : row.name_en}</td>
							<td class="px-4 py-2 text-end tabular-nums">
								{Number(row.debit) ? formatMoney(row.debit, currency) : ''}
							</td>
							<td class="px-5 py-2 text-end tabular-nums">
								{Number(row.credit) ? formatMoney(row.credit, currency) : ''}
							</td>
						</tr>
					{/each}
					<tr class="border-t-2 border-line bg-surface-sunken font-medium">
						<td></td>
						<td class="px-2 py-3">{t('Total')}</td>
						<td class="px-4 py-3 text-end tabular-nums">{formatMoney(r.total_debit, currency)}</td>
						<td class="px-5 py-3 text-end tabular-nums">{formatMoney(r.total_credit, currency)}</td>
					</tr>
				</tbody>
			</table>
		{:else if report === 'general-ledger'}
			<table class="w-full min-w-[640px] text-sm">
				<thead>
					<tr class="border-b border-line bg-surface-sunken text-xs text-fg-muted">
						<th scope="col" class="px-5 py-2.5 text-start font-medium">{t('Date')}</th>
						<th scope="col" class="px-2 py-2.5 text-start font-medium">{t('Description')}</th>
						<th scope="col" class="px-4 py-2.5 text-end font-medium">{t('Debit')}</th>
						<th scope="col" class="px-4 py-2.5 text-end font-medium">{t('Credit')}</th>
						<th scope="col" class="px-5 py-2.5 text-end font-medium">{t('Balance')}</th>
					</tr>
				</thead>
				<tbody class="divide-y divide-line-subtle">
					<tr>
						<td class="px-5 py-2 text-fg-muted">{formatDate(r.date_from)}</td>
						<td class="px-2 py-2 text-fg-muted">{t('Opening balance')}</td>
						<td></td>
						<td></td>
						<td class="px-5 py-2 text-end tabular-nums">{figure(r.opening_balance)}</td>
					</tr>
					{#each r.lines as line, index (index)}
						<tr>
							<td class="px-5 py-2 whitespace-nowrap">{formatDate(line.posting_date)}</td>
							<td class="px-2 py-2">{line.memo ?? line.kind}</td>
							<td class="px-4 py-2 text-end tabular-nums">
								{Number(line.debit) ? formatMoney(line.debit, currency) : ''}
							</td>
							<td class="px-4 py-2 text-end tabular-nums">
								{Number(line.credit) ? formatMoney(line.credit, currency) : ''}
							</td>
							<td class="px-5 py-2 text-end tabular-nums">{figure(line.running_balance)}</td>
						</tr>
					{/each}
					<tr class="border-t-2 border-line bg-surface-sunken font-medium">
						<td class="px-5 py-3">{formatDate(r.date_to)}</td>
						<td class="px-2 py-3">{t('Closing balance')}</td>
						<td></td>
						<td></td>
						<td class="px-5 py-3 text-end tabular-nums">{figure(r.closing_balance)}</td>
					</tr>
				</tbody>
			</table>
			{#if r.truncated}
				<p class="border-t border-line px-5 py-3 text-xs text-fg-muted">
					{t('Showing the first 2,000 lines. Export the CSV for all of them.')}
				</p>
			{/if}
		{/if}
	</div>
{/if}
