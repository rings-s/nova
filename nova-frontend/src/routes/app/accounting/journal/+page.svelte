<script>
	import { t, m, i18n } from '$lib/i18n/index.svelte.js';
	/**
	 * The journal: every entry the books hold, newest first, most of them
	 * posted by Nuvyra as you work. A manual entry is for what Nuvyra cannot
	 * see (the owner putting money in, a loan, depreciation); debits must equal
	 * credits. Only manual and opening entries are reversed here; the rest are
	 * corrected through their documents.
	 */
	import { tenantStore } from '$lib/stores/tenant.svelte.js';
	import { businessStore } from '$lib/stores/business.svelte.js';
	import { accessStore } from '$lib/stores/access.svelte.js';
	import { accountingStore } from '$lib/stores/accounting.svelte.js';
	import { toastStore } from '$lib/stores/toast.svelte.js';
	import { listJournal, postJournalEntry, reverseJournalEntry } from '$lib/api/accounting.js';
	import { errorMessage } from '$lib/utils/errors.js';
	import { formatMoney } from '$lib/utils/money.js';
	import { formatDate } from '$lib/utils/datetime.js';
	import { amountOrNull, fromCents, toCents, today } from '$lib/components/accounting/dates.js';

	import Alert from '$lib/components/ui/Alert.svelte';
	import Badge from '$lib/components/ui/Badge.svelte';
	import Button from '$lib/components/ui/Button.svelte';
	import Icon from '$lib/components/ui/Icon.svelte';
	import Input from '$lib/components/ui/Input.svelte';
	import Modal from '$lib/components/ui/Modal.svelte';
	import Pagination from '$lib/components/ui/Pagination.svelte';
	import Select from '$lib/components/ui/Select.svelte';
	import Skeleton from '$lib/components/ui/Skeleton.svelte';
	import MoreFields from '$lib/components/accounting/MoreFields.svelte';

	let tenantId = $derived(/** @type {string} */ (tenantStore.activeTenantId));
	let businessId = $derived(/** @type {string} */ (businessStore.activeBusinessId));
	let currency = $derived(accountingStore.settings?.currency ?? 'SAR');
	let canKeep = $derived(accessStore.can('manage_bookkeeping'));

	/** @type {Record<string, string>} */
	const SOURCES = {
		manual: m('Manual entry'),
		opening_balance: m('Opening balances'),
		reversal: m('Reversal'),
		sale: m('Sale'),
		credit_note: m('Credit note'),
		sale_payment: m('Payment received'),
		online_payment: m('Online payment'),
		online_refund: m('Online refund'),
		nuvyra_payout: m('Nuvyra payout'),
		nuvyra_invoice: m('Nuvyra invoice'),
		nuvyra_invoice_paid: m('Nuvyra invoice paid'),
		subscription_checkout: m('Nuvyra plan'),
		expense: m('Expense'),
		expense_payment: m('Bill paid'),
		provider_commission: m('Provider commission'),
		provider_payout: m('Provider payout'),
		cash_drawer: m('Cash drawer'),
		transfer: m('Transfer'),
		vat_settlement: m('VAT return')
	};

	const limit = 30;
	let offset = $state(0);
	let source = $state('');
	let loading = $state(true);
	let error = $state(/** @type {string|null} */ (null));
	let entries = $state(/** @type {import('$lib/api/accounting.js').JournalEntry[]} */ ([]));

	async function load() {
		loading = true;
		error = null;
		try {
			entries = (
				await listJournal(tenantId, businessId, { source_type: source || undefined, limit, offset })
			).items;
		} catch (err) {
			error = errorMessage(err);
		} finally {
			loading = false;
		}
	}

	$effect(() => {
		if (tenantId && businessId) {
			void source;
			void offset;
			load();
		}
	});

	/** @param {string} id */
	const account = (id) => accountingStore.accounts.find((a) => a.id === id);
	/** @param {string} id */
	const accountLabel = (id) => {
		const found = account(id);
		return found ? `${found.code} · ${i18n.locale === 'ar' ? found.name_ar : found.name_en}` : id;
	};
	let accountOptions = $derived(
		accountingStore.accounts
			.filter((a) => a.is_active)
			.map((a) => ({ value: a.id, label: accountLabel(a.id) }))
	);

	// --- manual entry -----------------------------------------------------------------

	let adding = $state(false);
	let saving = $state(false);
	let entryDate = $state(today());
	let memo = $state('');
	let activity = $state('operating');
	let lines = $state(/** @type {{ account_id: string, debit: string, credit: string }[]} */ ([]));

	function openNew() {
		entryDate = today();
		memo = '';
		activity = 'operating';
		lines = [
			{ account_id: '', debit: '', credit: '' },
			{ account_id: '', debit: '', credit: '' }
		];
		adding = true;
	}

	let debits = $derived(lines.reduce((sum, line) => sum + toCents(line.debit), 0));
	let credits = $derived(lines.reduce((sum, line) => sum + toCents(line.credit), 0));
	let balanced = $derived(debits > 0 && debits === credits);

	async function save() {
		if (!balanced || !memo.trim()) return;
		saving = true;
		try {
			await postJournalEntry(tenantId, businessId, {
				posting_date: entryDate,
				memo: memo.trim(),
				cash_flow_activity: activity,
				lines: lines
					.filter((line) => line.account_id && (toCents(line.debit) || toCents(line.credit)))
					.map((line) => ({
						account_id: line.account_id,
						debit: amountOrNull(line.debit) ?? '0.00',
						credit: amountOrNull(line.credit) ?? '0.00'
					}))
			});
			adding = false;
			toastStore.success(t('Entry posted.'));
			offset = 0;
			await load();
		} catch (err) {
			toastStore.fromError(err);
		} finally {
			saving = false;
		}
	}

	/** @param {import('$lib/api/accounting.js').JournalEntry} entry */
	async function reverse(entry) {
		try {
			await reverseJournalEntry(tenantId, entry.id);
			toastStore.success(t('Entry reversed.'));
			await load();
		} catch (err) {
			toastStore.fromError(err);
		}
	}
</script>

<div class="mb-4 flex flex-wrap items-end justify-between gap-3">
	<Select
		label={t('Source')}
		bind:value={source}
		options={[
			{ value: '', label: t('Everything') },
			...Object.entries(SOURCES).map(([value, label]) => ({ value, label: t(label) }))
		]}
		class="w-56"
	/>
	{#if canKeep}
		<Button onclick={openNew}><Icon name="plus" class="size-4" />{t('Manual entry')}</Button>
	{/if}
</div>

{#if error}
	<Alert tone="error">{error}</Alert>
{:else if loading && entries.length === 0}
	<Skeleton class="h-64 rounded-card" />
{:else if entries.length === 0}
	<p class="rounded-control bg-surface-sunken px-4 py-3 text-sm text-fg-muted">
		{t('No entries yet.')}
	</p>
{:else}
	<ul class="flex flex-col gap-3">
		{#each entries as entry (entry.id)}
			<li class="rounded-card border border-line bg-surface shadow-card">
				<div class="flex flex-wrap items-start justify-between gap-3 px-5 pt-4">
					<div>
						<p class="text-sm font-medium text-fg">
							{entry.memo ?? t(SOURCES[entry.source_type] ?? entry.source_type)}
						</p>
						<p class="text-xs text-fg-muted">
							{formatDate(entry.posting_date)} · {t(
								SOURCES[entry.source_type] ?? entry.source_type
							)}
							{#if entry.source_date && entry.source_date !== entry.posting_date}
								· {t('dated {date}, moved past the closed period', {
									date: formatDate(entry.source_date)
								})}
							{/if}
						</p>
					</div>
					<div class="flex items-center gap-2">
						{#if entry.reversed}<Badge tone="neutral" size="sm">{t('Reversed')}</Badge>{/if}
						{#if canKeep && !entry.reversed && ['manual', 'opening_balance'].includes(entry.source_type)}
							<Button size="sm" variant="ghost" onclick={() => reverse(entry)}
								>{t('Reverse')}</Button
							>
						{/if}
					</div>
				</div>
				<table class="mt-2 w-full text-sm">
					<tbody class="divide-y divide-line-subtle">
						{#each entry.lines as line, index (index)}
							<tr>
								<td
									class={[
										'py-1.5 pe-2 text-fg-secondary',
										Number(line.credit) ? 'ps-10' : 'ps-5'
									].join(' ')}
								>
									{accountLabel(line.account_id)}
									{#if line.memo}<span class="text-xs text-fg-subtle"> · {line.memo}</span>{/if}
								</td>
								<td class="w-32 px-2 py-1.5 text-end tabular-nums">
									{Number(line.debit) ? formatMoney(line.debit, currency) : ''}
								</td>
								<td class="w-32 py-1.5 ps-2 pe-5 text-end tabular-nums">
									{Number(line.credit) ? formatMoney(line.credit, currency) : ''}
								</td>
							</tr>
						{/each}
					</tbody>
				</table>
				<div class="h-2"></div>
			</li>
		{/each}
	</ul>
	<div class="mt-4">
		<Pagination
			{offset}
			{limit}
			itemCount={entries.length}
			hasNextPage={entries.length === limit}
			onchange={(next) => (offset = next)}
		/>
	</div>
{/if}

<Modal open={adding} title={t('Manual entry')} size="lg" onclose={() => (adding = false)}>
	<div class="flex flex-col gap-4">
		<Input label={t('Description')} bind:value={memo} required />
		<MoreFields>
			<div class="grid gap-4 sm:grid-cols-2">
				<Input type="date" label={t('Date')} bind:value={entryDate} />
				<Select
					label={t('Cash flow')}
					bind:value={activity}
					options={[
						{ value: 'operating', label: t('Running the business') },
						{ value: 'investing', label: t('Buying or selling equipment') },
						{ value: 'financing', label: t('Owner money or loans') },
						{ value: 'none', label: t('No cash moved') }
					]}
				/>
			</div>
		</MoreFields>
		{#each lines as line, index (index)}
			<div class="flex flex-wrap items-end gap-2">
				<Select
					label={index === 0 ? t('Account') : null}
					bind:value={line.account_id}
					options={[{ value: '', label: t('Choose an account') }, ...accountOptions]}
					class="min-w-56 flex-1"
				/>
				<Input
					label={index === 0 ? t('Debit') : null}
					type="number"
					min="0"
					step="0.01"
					bind:value={line.debit}
					class="w-28"
				/>
				<Input
					label={index === 0 ? t('Credit') : null}
					type="number"
					min="0"
					step="0.01"
					bind:value={line.credit}
					class="w-28"
				/>
				{#if lines.length > 2}
					<Button
						variant="ghost"
						size="icon-sm"
						aria-label={t('Remove line')}
						onclick={() => (lines = lines.filter((_, i) => i !== index))}
					>
						<Icon name="x" class="size-4" />
					</Button>
				{/if}
			</div>
		{/each}
		<div class="flex flex-wrap items-center justify-between gap-3">
			<Button
				variant="ghost"
				size="sm"
				onclick={() => (lines = [...lines, { account_id: '', debit: '', credit: '' }])}
			>
				<Icon name="plus" class="size-4" />{t('Add line')}
			</Button>
			<p
				class={[
					'text-sm tabular-nums',
					balanced ? 'text-fg-muted' : 'text-red-600 dark:text-red-400'
				].join(' ')}
			>
				{t('Debits {debit} · Credits {credit}', {
					debit: formatMoney(fromCents(debits), currency),
					credit: formatMoney(fromCents(credits), currency)
				})}
			</p>
		</div>
	</div>
	{#snippet footer()}
		<Button variant="ghost" onclick={() => (adding = false)}>{t('Cancel')}</Button>
		<Button loading={saving} disabled={!balanced || !memo.trim()} onclick={save}
			>{t('Post entry')}</Button
		>
	{/snippet}
</Modal>
