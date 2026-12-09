<script>
	import { t, i18n } from '$lib/i18n/index.svelte.js';
	/**
	 * The VAT return: ZATCA's boxes for a period, worked out from the books, to
	 * enter on ZATCA's portal. Once filed there, the owner records it here,
	 * which keeps the figures, closes the period, and leaves the VAT owed to be
	 * paid. Filing is the owner's (`close_books`).
	 */
	import { tenantStore } from '$lib/stores/tenant.svelte.js';
	import { businessStore } from '$lib/stores/business.svelte.js';
	import { accessStore } from '$lib/stores/access.svelte.js';
	import { accountingStore } from '$lib/stores/accounting.svelte.js';
	import { toastStore } from '$lib/stores/toast.svelte.js';
	import {
		fileVatReturn,
		listVatReturns,
		payVatReturn,
		previewVatReturn
	} from '$lib/api/accounting.js';
	import { errorMessage } from '$lib/utils/errors.js';
	import { formatMoney } from '$lib/utils/money.js';
	import { formatDate } from '$lib/utils/datetime.js';
	import { today, vatPeriodStart } from '$lib/components/accounting/dates.js';

	import Alert from '$lib/components/ui/Alert.svelte';
	import Badge from '$lib/components/ui/Badge.svelte';
	import Button from '$lib/components/ui/Button.svelte';
	import Card from '$lib/components/ui/Card.svelte';
	import EmptyState from '$lib/components/ui/EmptyState.svelte';
	import Icon from '$lib/components/ui/Icon.svelte';
	import Input from '$lib/components/ui/Input.svelte';
	import Modal from '$lib/components/ui/Modal.svelte';
	import Select from '$lib/components/ui/Select.svelte';
	import Skeleton from '$lib/components/ui/Skeleton.svelte';

	let tenantId = $derived(/** @type {string} */ (tenantStore.activeTenantId));
	let businessId = $derived(/** @type {string} */ (businessStore.activeBusinessId));
	let settings = $derived(accountingStore.settings);
	let currency = $derived(settings?.currency ?? 'SAR');
	let frequency = $derived(settings?.vat_filing_frequency ?? 'quarterly');

	/** The period starts on offer: this one and the eight before it. */
	let periods = $derived.by(() => {
		const starts = [];
		let start = vatPeriodStart(today(), frequency);
		const step = frequency === 'quarterly' ? 3 : 1;
		for (let i = 0; i < 9; i++) {
			starts.push(start);
			const [y, m] = start.split('-').map(Number);
			const prev = new Date(y, m - 1 - step, 1);
			start = `${prev.getFullYear()}-${String(prev.getMonth() + 1).padStart(2, '0')}-01`;
		}
		return starts;
	});
	let periodStart = $state('');
	$effect(() => {
		if (!periodStart && periods.length) periodStart = periods[1] ?? periods[0];
	});

	let preview = $state(/** @type {import('$lib/api/accounting.js').VatPreview|null} */ (null));
	let returns = $state(/** @type {import('$lib/api/accounting.js').VatReturn[]} */ ([]));
	let loading = $state(false);
	let error = $state(/** @type {string|null} */ (null));

	async function load() {
		if (!periodStart) return;
		loading = true;
		error = null;
		try {
			[preview, returns] = await Promise.all([
				previewVatReturn(tenantId, businessId, periodStart),
				listVatReturns(tenantId, businessId).then((page) => page.items)
			]);
		} catch (err) {
			error = errorMessage(err);
		} finally {
			loading = false;
		}
	}

	$effect(() => {
		if (tenantId && businessId && settings?.vat_registered && periodStart) load();
	});

	let filed = $derived(returns.find((r) => r.period_start === periodStart) ?? null);
	let periodOver = $derived(preview ? preview.period_end < today() : false);

	let filing = $state(false);
	let confirmFile = $state(false);
	async function file() {
		filing = true;
		try {
			await fileVatReturn(tenantId, businessId, periodStart);
			confirmFile = false;
			toastStore.success(t('Return recorded as filed. The period is closed.'));
			await accountingStore.load(tenantId, businessId, { full: true, force: true });
			await load();
		} catch (err) {
			toastStore.fromError(err);
		} finally {
			filing = false;
		}
	}

	let paying = $state(/** @type {import('$lib/api/accounting.js').VatReturn|null} */ (null));
	let payFrom = $state('');
	let payOn = $state(today());
	async function pay() {
		if (!paying || !payFrom) return;
		filing = true;
		try {
			await payVatReturn(tenantId, paying.id, { paid_on: payOn, paid_from_account_id: payFrom });
			paying = null;
			toastStore.success(t('VAT payment recorded.'));
			await load();
		} catch (err) {
			toastStore.fromError(err);
		} finally {
			filing = false;
		}
	}

	/** @param {string} start */
	function periodLabel(start) {
		const [y, m] = start.split('-').map(Number);
		const fmt = new Intl.DateTimeFormat(
			i18n.locale === 'ar' ? 'ar-SA-u-nu-latn-ca-gregory' : 'en-GB',
			{
				month: 'short',
				year: 'numeric'
			}
		);
		const first = fmt.format(new Date(y, m - 1, 1));
		if (frequency !== 'quarterly') return first;
		return `${first} – ${fmt.format(new Date(y, m + 1, 1))}`;
	}
</script>

{#if !settings?.vat_registered}
	<EmptyState
		title={t('The business is not VAT registered')}
		description={t('Turn on VAT registration in Settings once ZATCA has registered you.')}
	>
		{#snippet icon()}<Icon name="shield-check" class="size-6" />{/snippet}
	</EmptyState>
{:else}
	<div class="mb-5 flex flex-wrap items-end gap-3">
		<Select
			label={t('Period')}
			bind:value={periodStart}
			options={periods.map((p) => ({ value: p, label: periodLabel(p) }))}
			class="w-64"
		/>
	</div>

	{#if error}
		<Alert tone="error">{error}</Alert>
	{:else if loading || !preview}
		<Skeleton class="h-72 rounded-card" />
	{:else}
		<div class="grid gap-6 lg:grid-cols-[1fr_20rem]">
			<div class="overflow-x-auto rounded-card border border-line bg-surface shadow-card">
				<table class="w-full min-w-[560px] text-sm">
					<thead>
						<tr class="border-b border-line bg-surface-sunken text-xs text-fg-muted">
							<th scope="col" class="w-12 px-5 py-2.5 text-start font-medium">#</th>
							<th scope="col" class="px-2 py-2.5 text-start font-medium">{t('Box')}</th>
							<th scope="col" class="px-4 py-2.5 text-end font-medium">{t('Amount')}</th>
							<th scope="col" class="px-4 py-2.5 text-end font-medium">{t('Adjustment')}</th>
							<th scope="col" class="px-5 py-2.5 text-end font-medium">{t('VAT')}</th>
						</tr>
					</thead>
					<tbody class="divide-y divide-line-subtle">
						{#each preview.boxes as box (box.number)}
							<tr class={[13, 16].includes(box.number) ? 'bg-surface-sunken font-medium' : ''}>
								<td class="px-5 py-2 text-fg-subtle tabular-nums">{box.number}</td>
								<td class="px-2 py-2">{i18n.locale === 'ar' ? box.label_ar : box.label_en}</td>
								<td class="px-4 py-2 text-end tabular-nums">
									{box.number <= 12 ? formatMoney(box.amount, currency) : ''}
								</td>
								<td class="px-4 py-2 text-end tabular-nums">
									{box.number <= 12 ? formatMoney(box.adjustment, currency) : ''}
								</td>
								<td class="px-5 py-2 text-end tabular-nums">{formatMoney(box.vat, currency)}</td>
							</tr>
						{/each}
					</tbody>
				</table>
			</div>

			<Card padding="md">
				<dl class="flex flex-col gap-3 text-sm">
					<div class="flex justify-between">
						<dt class="text-fg-muted">{t('Output VAT')}</dt>
						<dd class="tabular-nums">{formatMoney(preview.output_vat, currency)}</dd>
					</div>
					<div class="flex justify-between">
						<dt class="text-fg-muted">{t('Input VAT')}</dt>
						<dd class="tabular-nums">{formatMoney(preview.input_vat, currency)}</dd>
					</div>
					{#if Number(preview.credit_brought) > 0}
						<div class="flex justify-between">
							<dt class="text-fg-muted">{t('Credit from earlier returns')}</dt>
							<dd class="tabular-nums">{formatMoney(preview.credit_brought, currency)}</dd>
						</div>
					{/if}
					<div class="flex justify-between border-t border-line pt-3 text-base font-medium">
						<dt>{t('To pay ZATCA')}</dt>
						<dd class="tabular-nums">{formatMoney(preview.payable, currency)}</dd>
					</div>
					{#if Number(preview.carried_forward) > 0}
						<p class="text-xs text-fg-muted">
							{t('{amount} is refundable and carried to the next return.', {
								amount: formatMoney(preview.carried_forward, currency)
							})}
						</p>
					{/if}
				</dl>
				<div class="mt-5">
					{#if filed}
						<Badge tone={filed.status === 'paid' ? 'success' : 'warning'}>
							{filed.status === 'paid' ? t('Filed and paid') : t('Filed, not yet paid')}
						</Badge>
					{:else if !periodOver}
						<p class="text-xs text-fg-muted">
							{t('This period ends on {date}. File after that.', {
								date: formatDate(preview.period_end)
							})}
						</p>
					{:else if accessStore.can('close_books')}
						<Button fullWidth onclick={() => (confirmFile = true)}>
							{t('Record as filed')}
						</Button>
					{:else}
						<p class="text-xs text-fg-muted">{t('The owner records the return as filed.')}</p>
					{/if}
				</div>
			</Card>
		</div>

		<section class="mt-8">
			<h2 class="mb-3 text-sm font-medium text-fg">{t('Filed returns')}</h2>
			{#if returns.length === 0}
				<p class="rounded-control bg-surface-sunken px-4 py-3 text-sm text-fg-muted">
					{t('No return filed yet.')}
				</p>
			{:else}
				<ul
					class="divide-y divide-line-subtle rounded-card border border-line bg-surface shadow-card"
				>
					{#each returns as item (item.id)}
						<li class="flex flex-wrap items-center justify-between gap-3 px-5 py-3 text-sm">
							<span>
								<span class="font-medium">{periodLabel(item.period_start)}</span>
								<span class="block text-xs text-fg-muted">
									{t('Filed {date}', { date: formatDate(item.filed_at) })}
								</span>
							</span>
							<span class="flex items-center gap-3">
								<span class="tabular-nums">{formatMoney(item.payable, currency)}</span>
								{#if item.status === 'paid'}
									<Badge tone="success" size="sm">{t('Paid')}</Badge>
								{:else if accessStore.can('manage_bookkeeping')}
									<Button
										size="sm"
										variant="outline"
										onclick={() => {
											paying = item;
											payFrom = accountingStore.account('bank')?.id ?? '';
										}}
									>
										{t('Record payment')}
									</Button>
								{/if}
							</span>
						</li>
					{/each}
				</ul>
			{/if}
		</section>
	{/if}
{/if}

<Modal
	open={confirmFile}
	title={t('Record this return as filed?')}
	description={t(
		'Do this once you have submitted it on ZATCA’s portal. The figures are kept as they are and the period is closed: nothing can be posted in it afterwards without reopening it.'
	)}
	onclose={() => (confirmFile = false)}
>
	{#snippet footer()}
		<Button variant="ghost" onclick={() => (confirmFile = false)}>{t('Cancel')}</Button>
		<Button loading={filing} onclick={file}>{t('Record as filed')}</Button>
	{/snippet}
</Modal>

<Modal open={paying !== null} title={t('Record the VAT payment')} onclose={() => (paying = null)}>
	<div class="grid gap-4 sm:grid-cols-2">
		<Select
			label={t('Paid from')}
			bind:value={payFrom}
			options={accountingStore.cashAccounts.map((a) => ({
				value: a.id,
				label: i18n.locale === 'ar' ? a.name_ar : a.name_en
			}))}
		/>
		<Input type="date" label={t('Paid on')} bind:value={payOn} />
	</div>
	{#snippet footer()}
		<Button variant="ghost" onclick={() => (paying = null)}>{t('Cancel')}</Button>
		<Button loading={filing} onclick={pay}>{t('Record payment')}</Button>
	{/snippet}
</Modal>
