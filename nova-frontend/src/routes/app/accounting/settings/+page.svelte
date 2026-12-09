<script>
	import { t, i18n } from '$lib/i18n/index.svelte.js';
	/**
	 * The books' settings: the legal and VAT details printed on invoices (the
	 * business name and the timezone come from the catalog, not from here), the
	 * front desk's discount limit, opening balances, and closing a period so
	 * nothing more can be posted in it (the owner's).
	 */
	import { tenantStore } from '$lib/stores/tenant.svelte.js';
	import { businessStore } from '$lib/stores/business.svelte.js';
	import { accessStore } from '$lib/stores/access.svelte.js';
	import { accountingStore } from '$lib/stores/accounting.svelte.js';
	import { toastStore } from '$lib/stores/toast.svelte.js';
	import {
		closePeriod,
		listPeriodCloses,
		postOpeningBalances,
		reopenPeriod,
		updateBooksSettings
	} from '$lib/api/accounting.js';
	import { formatMoney } from '$lib/utils/money.js';
	import { formatDate, formatDateTime } from '$lib/utils/datetime.js';
	import { amountOrNull, monthEnd } from '$lib/components/accounting/dates.js';

	import Badge from '$lib/components/ui/Badge.svelte';
	import Button from '$lib/components/ui/Button.svelte';
	import Card from '$lib/components/ui/Card.svelte';
	import Checkbox from '$lib/components/ui/Checkbox.svelte';
	import Input from '$lib/components/ui/Input.svelte';
	import Select from '$lib/components/ui/Select.svelte';
	import MoreFields from '$lib/components/accounting/MoreFields.svelte';

	let tenantId = $derived(/** @type {string} */ (tenantStore.activeTenantId));
	let businessId = $derived(/** @type {string} */ (businessStore.activeBusinessId));
	let settings = $derived(accountingStore.settings);
	let canKeep = $derived(accessStore.can('manage_bookkeeping'));
	let canClose = $derived(accessStore.can('close_books'));

	/**
	 * The editable copy of the settings, made afresh whenever they change (a
	 * save, a close). Deeply reactive, and with every blank as '' rather than
	 * null or missing: `Input` cannot bind to undefined.
	 * @param {Record<string, any>|null} from
	 */
	function formFrom(from) {
		const copy = $state(
			Object.fromEntries(Object.entries(from ?? {}).map(([key, value]) => [key, value ?? '']))
		);
		return copy;
	}
	let form = $derived(formFrom(settings));

	let saving = $state(false);
	async function save() {
		saving = true;
		try {
			const next = await updateBooksSettings(tenantId, businessId, {
				legal_name_en: form.legal_name_en?.trim() || null,
				legal_name_ar: form.legal_name_ar?.trim() || null,
				cr_number: form.cr_number || null,
				vat_registered: form.vat_registered,
				vat_number: form.vat_number || null,
				vat_effective_from: form.vat_effective_from || null,
				vat_filing_frequency: form.vat_filing_frequency,
				city: form.city || null,
				district: form.district || null,
				street: form.street || null,
				building_number: form.building_number || null,
				postal_code: form.postal_code || null,
				invoice_prefix: form.invoice_prefix,
				credit_note_prefix: form.credit_note_prefix,
				staff_discount_limit_pct: amountOrNull(form.staff_discount_limit_pct) ?? '0.00'
			});
			accountingStore.setSettings(next);
			toastStore.success(t('Settings saved.'));
		} catch (err) {
			toastStore.fromError(err);
		} finally {
			saving = false;
		}
	}

	// --- periods ----------------------------------------------------------------------

	/** @type {any[]} */
	let closes = $state([]);
	let through = $state(monthEnd(1));
	/** Null until "Reopen" is pressed, then the reason being typed. */
	let reopenReason = $state(/** @type {string|null} */ (null));

	async function loadCloses() {
		try {
			closes = (await listPeriodCloses(tenantId, businessId)).items;
		} catch {
			closes = [];
		}
	}
	$effect(() => {
		if (tenantId && businessId) loadCloses();
	});

	async function closeBooks() {
		saving = true;
		try {
			await closePeriod(tenantId, businessId, through);
			await accountingStore.load(tenantId, businessId, { full: true, force: true });
			await loadCloses();
			toastStore.success(t('The books are closed through {date}.', { date: formatDate(through) }));
		} catch (err) {
			toastStore.fromError(err);
		} finally {
			saving = false;
		}
	}

	async function reopen() {
		if (!reopenReason?.trim()) return;
		saving = true;
		try {
			accountingStore.setSettings(
				await reopenPeriod(tenantId, businessId, { to: null, reason: reopenReason.trim() })
			);
			reopenReason = null;
			await loadCloses();
			toastStore.success(t('The books are open again.'));
		} catch (err) {
			toastStore.fromError(err);
		} finally {
			saving = false;
		}
	}

	// --- opening balances ---------------------------------------------------------------

	const OPENING = [
		'cash',
		'bank',
		'receivables',
		'inventory',
		'equipment',
		'payables',
		'owner_capital'
	];
	/** Every key starts as '': `Input` cannot bind to a missing one. */
	const noOpening = () => Object.fromEntries(OPENING.map((key) => [key, '']));
	let opening = $state(/** @type {Record<string, string>} */ (noOpening()));

	async function saveOpening() {
		const lines = OPENING.flatMap((key) => {
			const account = accountingStore.account(key);
			const amount = amountOrNull(opening[key]);
			if (!account || !amount || Number(amount) === 0) return [];
			const debitSide = account.account_type === 'asset';
			return [{ account_id: account.id, ...(debitSide ? { debit: amount } : { credit: amount }) }];
		});
		if (!lines.length) return;
		saving = true;
		try {
			await postOpeningBalances(tenantId, businessId, lines);
			opening = noOpening();
			toastStore.success(t('Opening balances posted.'));
		} catch (err) {
			toastStore.fromError(err);
		} finally {
			saving = false;
		}
	}
</script>

{#if settings}
	<div class="flex flex-col gap-6">
		<Card padding="lg">
			<h2 class="text-sm font-medium text-fg">{t('On your invoices')}</h2>
			<p class="mt-1 text-sm text-fg-muted">
				{t('Invoices carry {name}, kept in step with your storefront.', {
					name: i18n.locale === 'ar' ? settings.seller_name_ar : settings.seller_name_en
				})}
			</p>
			<MoreFields label={t('Invoice details')} class="mt-4">
				<p class="text-sm text-fg-muted">
					{t('Fill in a legal name only if your commercial registration is under another one.')}
				</p>
				<div class="grid gap-4 sm:grid-cols-3">
					<Input
						label={t('Commercial registration (CR)')}
						bind:value={form.cr_number}
						disabled={!canKeep}
					/>
					<Input
						label={t('Legal name (English)')}
						bind:value={form.legal_name_en}
						placeholder={settings.seller_name_en}
						disabled={!canKeep}
					/>
					<Input
						label={t('Legal name (Arabic)')}
						bind:value={form.legal_name_ar}
						placeholder={settings.seller_name_ar}
						dir="rtl"
						disabled={!canKeep}
					/>
				</div>
				<p class="text-sm font-medium text-fg">{t('National address')}</p>
				<div class="grid gap-4 sm:grid-cols-3">
					<Input label={t('City')} bind:value={form.city} disabled={!canKeep} />
					<Input label={t('District')} bind:value={form.district} disabled={!canKeep} />
					<Input label={t('Street')} bind:value={form.street} disabled={!canKeep} />
					<Input
						label={t('Building number')}
						bind:value={form.building_number}
						disabled={!canKeep}
					/>
					<Input label={t('Postal code')} bind:value={form.postal_code} disabled={!canKeep} />
				</div>
				<p class="text-sm font-medium text-fg">{t('Numbering')}</p>
				<div class="grid gap-4 sm:grid-cols-3">
					<Input
						label={t('Invoice number prefix')}
						bind:value={form.invoice_prefix}
						disabled={!canKeep}
					/>
					<Input
						label={t('Credit note prefix')}
						bind:value={form.credit_note_prefix}
						disabled={!canKeep}
					/>
				</div>
			</MoreFields>

			<h2 class="mt-6 text-sm font-medium text-fg">{t('VAT')}</h2>
			<div class="mt-3 grid gap-4 sm:grid-cols-3">
				<Checkbox
					bind:checked={form.vat_registered}
					label={t('Registered for VAT')}
					disabled={!canKeep}
					class="sm:col-span-3"
				/>
				{#if form.vat_registered}
					<Input
						label={t('VAT number')}
						bind:value={form.vat_number}
						maxlength="15"
						disabled={!canKeep}
					/>
					<Input
						type="date"
						label={t('Registered from')}
						bind:value={form.vat_effective_from}
						disabled={!canKeep}
					/>
					<Select
						label={t('Returns are filed')}
						bind:value={form.vat_filing_frequency}
						disabled={!canKeep}
						options={[
							{ value: 'quarterly', label: t('Quarterly') },
							{ value: 'monthly', label: t('Monthly') }
						]}
					/>
				{/if}
			</div>

			<h2 class="mt-6 text-sm font-medium text-fg">{t('The front desk')}</h2>
			<div class="mt-3 grid gap-4 sm:grid-cols-3">
				<Input
					type="number"
					min="0"
					max="100"
					step="0.5"
					label={t('Largest discount without a manager (%)')}
					bind:value={form.staff_discount_limit_pct}
					disabled={!canKeep}
				/>
			</div>

			{#if canKeep}
				<div class="mt-6 flex justify-end">
					<Button loading={saving} onclick={save}>{t('Save settings')}</Button>
				</div>
			{/if}
		</Card>

		<Card padding="lg">
			<h2 class="text-sm font-medium text-fg">{t('Closing a period')}</h2>
			<p class="mt-1 text-sm text-fg-muted">
				{settings.lock_date
					? t('The books are closed through {date}. Nothing can be posted on or before it.', {
							date: formatDate(settings.lock_date)
						})
					: t(
							'No period is closed. Close a month once its figures are final, for example after filing VAT.'
						)}
			</p>
			{#if canClose}
				<div class="mt-4 flex flex-wrap items-end gap-2">
					<Input type="date" label={t('Close through')} bind:value={through} class="w-44" />
					<Button variant="outline" loading={saving} onclick={closeBooks}
						>{t('Close the books')}</Button
					>
				</div>
				{#if settings.lock_date}
					<div class="mt-4 flex flex-wrap items-end gap-2">
						{#if reopenReason === null}
							<Button variant="danger-ghost" onclick={() => (reopenReason = '')}>
								{t('Reopen')}
							</Button>
						{:else}
							<Input label={t('Reopen: why?')} bind:value={reopenReason} class="min-w-60 flex-1" />
							<Button variant="ghost" onclick={() => (reopenReason = null)}>{t('Cancel')}</Button>
							<Button
								variant="danger"
								loading={saving}
								disabled={!reopenReason.trim()}
								onclick={reopen}
							>
								{t('Reopen')}
							</Button>
						{/if}
					</div>
				{/if}
			{:else}
				<p class="mt-3 text-xs text-fg-muted">{t('Only the owner closes or reopens the books.')}</p>
			{/if}
			{#if closes.length}
				<ul class="mt-5 divide-y divide-line-subtle border-t border-line text-sm">
					{#each closes as close (close.id)}
						<li class="flex flex-wrap items-center justify-between gap-2 py-2">
							<span>
								{t('Through {date}', { date: formatDate(close.lock_date) })}
								<span class="block text-xs text-fg-muted">{formatDateTime(close.closed_at)}</span>
							</span>
							{#if close.reopened_at}
								<Badge tone="warning" size="sm"
									>{t('Reopened: {reason}', { reason: close.reopen_reason })}</Badge
								>
							{:else}
								<span class="text-xs text-fg-muted tabular-nums">
									{formatMoney(close.total_debit, settings.currency)}
								</span>
							{/if}
						</li>
					{/each}
				</ul>
			{/if}
		</Card>

		{#if canKeep}
			<MoreFields
				label={t('Opening balances')}
				hint={t('once, if the business ran before the books started')}
				class="bg-surface"
			>
				<p class="text-sm text-fg-muted">
					{t(
						'What the business had and owed on {date}, when the books start. The difference is the owner’s stake.',
						{
							date: formatDate(settings.books_start_date)
						}
					)}
				</p>
				<div class="grid gap-4 sm:grid-cols-3">
					{#each OPENING as key (key)}
						{@const account = accountingStore.account(key)}
						{#if account}
							<Input
								type="number"
								min="0"
								step="0.01"
								label={i18n.locale === 'ar' ? account.name_ar : account.name_en}
								bind:value={opening[key]}
							/>
						{/if}
					{/each}
				</div>
				<div class="flex justify-end">
					<Button variant="outline" loading={saving} onclick={saveOpening}
						>{t('Post opening balances')}</Button
					>
				</div>
			</MoreFields>
		{/if}
	</div>
{/if}
