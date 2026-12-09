<script>
	import { t, m, i18n } from '$lib/i18n/index.svelte.js';
	/**
	 * What the business spends: expenses paid on the spot, bills to pay later,
	 * the ones that repeat (rent), and the suppliers. VAT is reclaimed when the
	 * business and the supplier are both registered and the supplier's invoice
	 * number is given; the form says which before it is saved.
	 *
	 * Each form asks only what it cannot guess: an expense is an amount, what it
	 * was for and where the money came from. The date, supplier, invoice number
	 * and VAT default sensibly and wait under "More details".
	 */
	import { tenantStore } from '$lib/stores/tenant.svelte.js';
	import { businessStore } from '$lib/stores/business.svelte.js';
	import { accessStore } from '$lib/stores/access.svelte.js';
	import { accountingStore } from '$lib/stores/accounting.svelte.js';
	import { toastStore } from '$lib/stores/toast.svelte.js';
	import {
		createRecurringExpense,
		createSupplier,
		getExpense,
		listExpenses,
		listRecurringExpenses,
		listSuppliers,
		payExpense,
		receiptImageUrl,
		recordExpense,
		updateRecurringExpense,
		uploadExpenseReceipt,
		voidExpense
	} from '$lib/api/accounting.js';
	import { errorMessage } from '$lib/utils/errors.js';
	import { formatMoney } from '$lib/utils/money.js';
	import { formatDate } from '$lib/utils/datetime.js';
	import { amountOrNull, today } from '$lib/components/accounting/dates.js';

	import Alert from '$lib/components/ui/Alert.svelte';
	import Badge from '$lib/components/ui/Badge.svelte';
	import Button from '$lib/components/ui/Button.svelte';
	import EmptyState from '$lib/components/ui/EmptyState.svelte';
	import Icon from '$lib/components/ui/Icon.svelte';
	import Input from '$lib/components/ui/Input.svelte';
	import Modal from '$lib/components/ui/Modal.svelte';
	import Select from '$lib/components/ui/Select.svelte';
	import Skeleton from '$lib/components/ui/Skeleton.svelte';
	import Tabs from '$lib/components/ui/Tabs.svelte';
	import MoreFields from '$lib/components/accounting/MoreFields.svelte';

	let tenantId = $derived(/** @type {string} */ (tenantStore.activeTenantId));
	let businessId = $derived(/** @type {string} */ (businessStore.activeBusinessId));
	let currency = $derived(accountingStore.settings?.currency ?? 'SAR');
	let canKeep = $derived(accessStore.can('manage_bookkeeping'));
	let vatRegistered = $derived(accountingStore.settings?.vat_registered ?? false);

	let tab = $state('expenses');
	let loading = $state(true);
	let error = $state(/** @type {string|null} */ (null));
	let expenses = $state(/** @type {import('$lib/api/accounting.js').Expense[]} */ ([]));
	let suppliers = $state(/** @type {import('$lib/api/accounting.js').Supplier[]} */ ([]));
	let recurring = $state(/** @type {import('$lib/api/accounting.js').RecurringExpense[]} */ ([]));

	async function load() {
		loading = true;
		error = null;
		try {
			const [expensePage, supplierPage, recurringPage] = await Promise.all([
				listExpenses(tenantId, businessId, { unpaid_only: tab === 'bills', limit: 100 }),
				listSuppliers(tenantId, businessId),
				listRecurringExpenses(tenantId, businessId)
			]);
			expenses = expensePage.items;
			suppliers = supplierPage.items;
			recurring = recurringPage.items;
		} catch (err) {
			error = errorMessage(err);
		} finally {
			loading = false;
		}
	}

	$effect(() => {
		if (tenantId && businessId) {
			void tab;
			load();
		}
	});

	/** @param {import('$lib/api/accounting.js').LedgerAccount} account */
	const accountLabel = (account) =>
		`${account.code} · ${i18n.locale === 'ar' ? account.name_ar : account.name_en}`;

	let categoryOptions = $derived(
		accountingStore.accounts
			.filter(
				(a) =>
					a.is_active &&
					(a.account_type === 'expense' || (a.account_type === 'asset' && !a.is_cash)) &&
					!['due_from_nuvyra', 'receivables', 'input_vat', 'vat_refundable'].includes(
						a.system_key ?? ''
					) &&
					!(a.system_key ?? '').startsWith('nuvyra')
			)
			.map((a) => ({ value: a.id, label: accountLabel(a) }))
	);
	let payFromOptions = $derived(
		accountingStore.accounts
			.filter((a) => a.is_active && (a.is_cash || a.system_key === 'owner_capital'))
			.map((a) => ({ value: a.id, label: accountLabel(a) }))
	);
	let supplierOptions = $derived([
		{ value: '', label: t('No supplier') },
		...suppliers
			.filter((s) => s.is_active)
			.map((s) => ({
				value: s.id,
				label: i18n.locale === 'ar' ? s.name_ar : s.name_en
			}))
	]);
	/** @param {string|null} id */
	const accountName = (id) => {
		const account = accountingStore.accounts.find((a) => a.id === id);
		return account ? (i18n.locale === 'ar' ? account.name_ar : account.name_en) : '—';
	};
	/** @param {string|null} id */
	const supplierName = (id) => {
		const supplier = suppliers.find((s) => s.id === id);
		return supplier ? (i18n.locale === 'ar' ? supplier.name_ar : supplier.name_en) : null;
	};

	// --- new expense ---------------------------------------------------------------

	let adding = $state(false);
	let saving = $state(false);
	let form = $state({
		account_id: '',
		expense_date: today(),
		description: '',
		total: '',
		vat: '',
		supplier_id: '',
		supplier_invoice_number: '',
		/** Blank: not paid yet, a bill. */
		paid_from_account_id: '',
		due_date: ''
	});

	function openNew() {
		form = {
			account_id: categoryOptions[0]?.value ?? '',
			expense_date: today(),
			description: '',
			total: '',
			vat: '',
			supplier_id: '',
			supplier_invoice_number: '',
			paid_from_account_id: accountingStore.account('bank')?.id ?? payFromOptions[0]?.value ?? '',
			due_date: ''
		};
		adding = true;
	}

	let reclaimable = $derived(
		vatRegistered &&
			Boolean(suppliers.find((s) => s.id === form.supplier_id)?.vat_registered) &&
			form.supplier_invoice_number.trim() !== ''
	);

	async function saveExpense() {
		const total = amountOrNull(form.total);
		if (!total || !form.account_id || !form.description.trim()) return;
		saving = true;
		try {
			await recordExpense(tenantId, businessId, {
				account_id: form.account_id,
				expense_date: form.expense_date,
				description: form.description.trim(),
				total,
				vat: amountOrNull(form.vat),
				supplier_id: form.supplier_id || null,
				supplier_invoice_number: form.supplier_invoice_number.trim() || null,
				paid_from_account_id: form.paid_from_account_id || null,
				due_date: !form.paid_from_account_id && form.due_date ? form.due_date : null
			});
			adding = false;
			toastStore.success(t('Expense recorded.'));
			await load();
		} catch (err) {
			toastStore.fromError(err);
		} finally {
			saving = false;
		}
	}

	// --- one expense ---------------------------------------------------------------

	let open = $state(/** @type {import('$lib/api/accounting.js').ExpenseDetail|null} */ (null));
	let receiptUrls = $state(/** @type {Record<string, string>} */ ({}));
	let payAmount = $state('');
	let payFrom = $state('');
	/** Null until "Void" is pressed, then the reason being typed. */
	let voidReason = $state(/** @type {string|null} */ (null));

	/** @param {string} id */
	async function openExpense(id) {
		try {
			open = await getExpense(tenantId, id);
			payAmount = open.unpaid;
			payFrom = accountingStore.account('bank')?.id ?? '';
			voidReason = null;
			for (const receipt of open.receipts) {
				if (!receiptUrls[receipt.id]) {
					receiptUrls[receipt.id] = await receiptImageUrl(tenantId, receipt.id, 'thumb');
				}
			}
		} catch (err) {
			toastStore.fromError(err);
		}
	}

	async function pay() {
		if (!open) return;
		const amount = amountOrNull(payAmount);
		if (!amount || !payFrom) return;
		saving = true;
		try {
			open = await payExpense(tenantId, open.id, {
				amount,
				paid_from_account_id: payFrom,
				paid_on: today()
			});
			toastStore.success(t('Payment recorded.'));
			await load();
		} catch (err) {
			toastStore.fromError(err);
		} finally {
			saving = false;
		}
	}

	async function voidIt() {
		if (!open || !voidReason?.trim()) return;
		saving = true;
		try {
			open = await voidExpense(tenantId, open.id, voidReason.trim());
			toastStore.success(t('Expense voided.'));
			await load();
		} catch (err) {
			toastStore.fromError(err);
		} finally {
			saving = false;
		}
	}

	/** @param {Event} event */
	async function attach(event) {
		const input = /** @type {HTMLInputElement} */ (event.currentTarget);
		const file = input.files?.[0];
		if (!open || !file) return;
		saving = true;
		try {
			await uploadExpenseReceipt(tenantId, open.id, file);
			await openExpense(open.id);
			toastStore.success(t('Receipt attached.'));
		} catch (err) {
			toastStore.fromError(err);
		} finally {
			saving = false;
			input.value = '';
		}
	}

	// --- suppliers and recurring -------------------------------------------------------

	let addingSupplier = $state(false);
	let supplierForm = $state({ name: '', vat_number: '', phone: '' });

	async function saveSupplier() {
		const name = supplierForm.name.trim();
		saving = true;
		try {
			// One name is enough: the server uses it in both languages.
			await createSupplier(tenantId, businessId, {
				[i18n.locale === 'ar' ? 'name_ar' : 'name_en']: name,
				vat_number: supplierForm.vat_number.trim() || null,
				phone: supplierForm.phone.trim() || null
			});
			addingSupplier = false;
			supplierForm = { name: '', vat_number: '', phone: '' };
			await load();
		} catch (err) {
			toastStore.fromError(err);
		} finally {
			saving = false;
		}
	}

	let addingRecurring = $state(false);
	let recurringForm = $state({
		account_id: '',
		description: '',
		total: '',
		frequency: 'monthly',
		starts_on: today(),
		paid_from_account_id: ''
	});

	function openRecurring() {
		recurringForm = {
			account_id: accountingStore.account('rent')?.id ?? categoryOptions[0]?.value ?? '',
			description: '',
			total: '',
			frequency: 'monthly',
			starts_on: today(),
			paid_from_account_id: accountingStore.account('bank')?.id ?? ''
		};
		addingRecurring = true;
	}

	async function saveRecurring() {
		const total = amountOrNull(recurringForm.total);
		if (!total || !recurringForm.description.trim()) return;
		saving = true;
		try {
			await createRecurringExpense(tenantId, businessId, {
				...recurringForm,
				total,
				description: recurringForm.description.trim(),
				paid_from_account_id: recurringForm.paid_from_account_id || null
			});
			addingRecurring = false;
			await load();
		} catch (err) {
			toastStore.fromError(err);
		} finally {
			saving = false;
		}
	}

	/** @param {import('$lib/api/accounting.js').RecurringExpense} item */
	async function toggleRecurring(item) {
		try {
			await updateRecurringExpense(tenantId, item.id, { active: !item.active });
			await load();
		} catch (err) {
			toastStore.fromError(err);
		}
	}

	/** @type {Record<string, string>} */
	const FREQUENCY = { monthly: m('Monthly'), quarterly: m('Quarterly'), yearly: m('Yearly') };
</script>

<div class="mb-4 flex flex-wrap items-center justify-between gap-3">
	<Tabs
		tabs={[
			{ id: 'expenses', label: t('Expenses') },
			{ id: 'bills', label: t('Bills to pay') },
			{ id: 'recurring', label: t('Recurring') },
			{ id: 'suppliers', label: t('Suppliers') }
		]}
		bind:active={tab}
	/>
	{#if canKeep}
		<div class="flex gap-2">
			{#if tab === 'suppliers'}
				<Button onclick={() => (addingSupplier = true)}>
					<Icon name="plus" class="size-4" />{t('Add supplier')}
				</Button>
			{:else if tab === 'recurring'}
				<Button onclick={openRecurring}
					><Icon name="plus" class="size-4" />{t('Add recurring')}</Button
				>
			{:else}
				<Button onclick={openNew}><Icon name="plus" class="size-4" />{t('Record expense')}</Button>
			{/if}
		</div>
	{/if}
</div>

{#if error}
	<Alert tone="error">{error}</Alert>
{:else if loading}
	<Skeleton class="h-64 rounded-card" />
{:else if tab === 'suppliers'}
	{#if suppliers.length === 0}
		<EmptyState
			title={t('No suppliers yet')}
			description={t(
				'Add the suppliers you buy from, with their VAT number, to reclaim the VAT they charge.'
			)}
		>
			{#snippet icon()}<Icon name="building" class="size-6" />{/snippet}
		</EmptyState>
	{:else}
		<ul class="divide-y divide-line-subtle rounded-card border border-line bg-surface shadow-card">
			{#each suppliers as supplier (supplier.id)}
				<li class="flex flex-wrap items-center justify-between gap-3 px-5 py-3 text-sm">
					<span>
						<span class="font-medium text-fg">
							{i18n.locale === 'ar' ? supplier.name_ar : supplier.name_en}
						</span>
						<span class="block text-xs text-fg-muted">
							{supplier.vat_number
								? t('VAT {number}', { number: supplier.vat_number })
								: t('Not VAT registered')}
							{supplier.phone ? ` · ${supplier.phone}` : ''}
						</span>
					</span>
					{#if supplier.vat_registered}<Badge tone="success" size="sm">{t('VAT reclaimable')}</Badge
						>{/if}
				</li>
			{/each}
		</ul>
	{/if}
{:else if tab === 'recurring'}
	{#if recurring.length === 0}
		<EmptyState
			title={t('Nothing repeats yet')}
			description={t('Rent, subscriptions and other fixed costs can post themselves each month.')}
		>
			{#snippet icon()}<Icon name="clock" class="size-6" />{/snippet}
		</EmptyState>
	{:else}
		<ul class="divide-y divide-line-subtle rounded-card border border-line bg-surface shadow-card">
			{#each recurring as item (item.id)}
				<li class="flex flex-wrap items-center justify-between gap-3 px-5 py-3 text-sm">
					<span>
						<span class="font-medium text-fg">{item.description}</span>
						<span class="block text-xs text-fg-muted">
							{t(FREQUENCY[item.frequency])} · {accountName(item.account_id)} ·
							{item.active
								? t('next on {date}', { date: formatDate(item.next_run_on) })
								: t('stopped')}
						</span>
					</span>
					<span class="flex items-center gap-3">
						<span class="font-medium tabular-nums">{formatMoney(item.total, currency)}</span>
						{#if canKeep}
							<Button size="sm" variant="outline" onclick={() => toggleRecurring(item)}>
								{item.active ? t('Stop') : t('Resume')}
							</Button>
						{/if}
					</span>
				</li>
			{/each}
		</ul>
	{/if}
{:else if expenses.length === 0}
	<EmptyState
		title={tab === 'bills' ? t('No bills to pay') : t('No expenses yet')}
		description={t('Record what the business spends, with a photo of the receipt.')}
	>
		{#snippet icon()}<Icon name="inbox" class="size-6" />{/snippet}
	</EmptyState>
{:else}
	<div class="overflow-x-auto rounded-card border border-line bg-surface shadow-card">
		<table class="w-full min-w-[640px] text-sm">
			<thead>
				<tr class="border-b border-line bg-surface-sunken text-xs text-fg-muted">
					<th scope="col" class="px-5 py-2.5 text-start font-medium">{t('Date')}</th>
					<th scope="col" class="px-4 py-2.5 text-start font-medium">{t('Description')}</th>
					<th scope="col" class="px-4 py-2.5 text-start font-medium">{t('Category')}</th>
					<th scope="col" class="px-4 py-2.5 text-end font-medium">{t('VAT')}</th>
					<th scope="col" class="px-5 py-2.5 text-end font-medium">{t('Total')}</th>
				</tr>
			</thead>
			<tbody class="divide-y divide-line-subtle">
				{#each expenses as expense (expense.id)}
					<tr
						class="cursor-pointer hover:bg-surface-sunken"
						onclick={() => openExpense(expense.id)}
					>
						<td class="px-5 py-3 whitespace-nowrap text-fg-muted"
							>{formatDate(expense.expense_date)}</td
						>
						<th scope="row" class="px-4 py-3 text-start font-medium">
							<button
								type="button"
								class="rounded text-start focus-ring"
								onclick={(event) => {
									event.stopPropagation();
									openExpense(expense.id);
								}}
							>
								{expense.description}
							</button>
							{#if expense.status === 'voided'}
								<Badge tone="neutral" size="sm" class="ms-2">{t('Voided')}</Badge>
							{:else if Number(expense.unpaid) > 0}
								<Badge tone="warning" size="sm" class="ms-2">
									{t('Owes {amount}', { amount: formatMoney(expense.unpaid, currency) })}
								</Badge>
							{/if}
							{#if supplierName(expense.supplier_id)}
								<span class="block text-xs font-normal text-fg-muted">
									{supplierName(expense.supplier_id)}
								</span>
							{/if}
						</th>
						<td class="px-4 py-3 text-fg-muted">{accountName(expense.account_id)}</td>
						<td class="px-4 py-3 text-end tabular-nums">
							{formatMoney(expense.vat, currency)}
							{#if Number(expense.vat) > 0 && !expense.vat_reclaimable}
								<span class="block text-xs text-fg-subtle">{t('in the cost')}</span>
							{/if}
						</td>
						<td class="px-5 py-3 text-end font-medium tabular-nums">
							{formatMoney(expense.total, currency)}
						</td>
					</tr>
				{/each}
			</tbody>
		</table>
	</div>
{/if}

<Modal open={adding} title={t('Record expense')} onclose={() => (adding = false)}>
	<div class="flex flex-col gap-4">
		<div class="grid gap-4 sm:grid-cols-2">
			<Input
				type="number"
				min="0"
				step="0.01"
				inputmode="decimal"
				label={vatRegistered ? t('Total, VAT included') : t('Amount')}
				bind:value={form.total}
				required
			/>
			<Input label={t('What for')} bind:value={form.description} required />
			<Select label={t('Category')} bind:value={form.account_id} options={categoryOptions} />
			<Select
				label={t('Paid from')}
				bind:value={form.paid_from_account_id}
				options={[...payFromOptions, { value: '', label: t('Not paid yet (a bill)') }]}
			/>
		</div>
		<MoreFields>
			<div class="grid gap-4 sm:grid-cols-2">
				<Input type="date" label={t('Date')} bind:value={form.expense_date} required />
				{#if !form.paid_from_account_id}
					<Input type="date" label={t('Due on')} bind:value={form.due_date} />
				{/if}
				<Select label={t('Supplier')} bind:value={form.supplier_id} options={supplierOptions} />
				<Input label={t("Supplier's invoice number")} bind:value={form.supplier_invoice_number} />
				{#if vatRegistered}
					<Input
						type="number"
						min="0"
						step="0.01"
						label={t('VAT on the invoice')}
						bind:value={form.vat}
						hint={reclaimable ? t('Left blank, 15% is worked out.') : null}
					/>
				{/if}
			</div>
			{#if vatRegistered}
				<p class="text-xs">
					{#if reclaimable}
						<Badge tone="success" size="sm">{t('The VAT will be reclaimed')}</Badge>
					{:else}
						<span class="text-fg-muted">
							{t(
								'VAT is reclaimed only from a VAT-registered supplier with an invoice number; otherwise it is part of the cost.'
							)}
						</span>
					{/if}
				</p>
			{/if}
		</MoreFields>
	</div>
	{#snippet footer()}
		<Button variant="ghost" onclick={() => (adding = false)}>{t('Cancel')}</Button>
		<Button
			loading={saving}
			disabled={!amountOrNull(form.total) || !form.description.trim()}
			onclick={saveExpense}>{t('Save')}</Button
		>
	{/snippet}
</Modal>

<Modal open={open !== null} title={open?.description ?? ''} size="lg" onclose={() => (open = null)}>
	{#if open}
		<dl class="grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
			<div>
				<dt class="text-xs text-fg-muted">{t('Date')}</dt>
				<dd>{formatDate(open.expense_date)}</dd>
			</div>
			<div>
				<dt class="text-xs text-fg-muted">{t('Category')}</dt>
				<dd>{accountName(open.account_id)}</dd>
			</div>
			<div>
				<dt class="text-xs text-fg-muted">{t('Total')}</dt>
				<dd class="tabular-nums">{formatMoney(open.total, currency)}</dd>
			</div>
			<div>
				<dt class="text-xs text-fg-muted">{t('Still owed')}</dt>
				<dd class="tabular-nums">{formatMoney(open.unpaid, currency)}</dd>
			</div>
		</dl>

		<div class="mt-5">
			<h3 class="mb-2 text-sm font-medium">{t('Receipts')}</h3>
			<div class="flex flex-wrap gap-3">
				{#each open.receipts as receipt (receipt.id)}
					{#if receiptUrls[receipt.id]}
						<img
							src={receiptUrls[receipt.id]}
							alt={t('Receipt photo')}
							class="h-28 rounded-control border border-line object-cover"
						/>
					{/if}
				{/each}
				{#if canKeep && open.status === 'recorded'}
					<label
						class="flex h-28 w-28 cursor-pointer flex-col items-center justify-center gap-1 rounded-control border border-dashed border-line-strong text-xs text-fg-muted focus-within:ring-2 hover:border-fg-subtle"
					>
						<Icon name="plus" class="size-5" />
						{t('Add photo')}
						<input
							type="file"
							accept="image/jpeg,image/png,image/webp"
							capture="environment"
							class="sr-only"
							onchange={attach}
						/>
					</label>
				{/if}
			</div>
		</div>

		{#if canKeep && open.status === 'recorded'}
			{#if Number(open.unpaid) > 0}
				<div class="mt-5 flex flex-wrap items-end gap-2 border-t border-line-subtle pt-4">
					<Input
						type="number"
						min="0"
						step="0.01"
						label={t('Pay')}
						bind:value={payAmount}
						class="w-32"
					/>
					<Select label={t('From')} bind:value={payFrom} options={payFromOptions} class="w-56" />
					<Button loading={saving} onclick={pay}>{t('Record payment')}</Button>
				</div>
			{/if}
			{#if open.payments.length === 0}
				<div class="mt-5 flex flex-wrap items-end gap-2 border-t border-line-subtle pt-4">
					{#if voidReason === null}
						<Button variant="danger-ghost" onclick={() => (voidReason = '')}>
							{t('Void expense')}
						</Button>
					{:else}
						<Input label={t('Void: why?')} bind:value={voidReason} class="min-w-60 flex-1" />
						<Button variant="ghost" onclick={() => (voidReason = null)}>{t('Cancel')}</Button>
						<Button
							variant="danger"
							loading={saving}
							disabled={!voidReason.trim()}
							onclick={voidIt}
						>
							{t('Void expense')}
						</Button>
					{/if}
				</div>
			{/if}
		{:else if open.status === 'voided'}
			<Alert tone="info" class="mt-5"
				>{t('Voided: {reason}', { reason: open.void_reason ?? '' })}</Alert
			>
		{/if}
	{/if}
</Modal>

<Modal open={addingSupplier} title={t('Add supplier')} onclose={() => (addingSupplier = false)}>
	<div class="grid gap-4 sm:grid-cols-2">
		<Input label={t('Name')} bind:value={supplierForm.name} required />
		<Input
			label={t('VAT number')}
			bind:value={supplierForm.vat_number}
			inputmode="numeric"
			maxlength="15"
			hint={t('On their tax invoice. Needed to reclaim their VAT.')}
		/>
		<Input label={t('Phone')} bind:value={supplierForm.phone} inputmode="tel" />
	</div>
	{#snippet footer()}
		<Button variant="ghost" onclick={() => (addingSupplier = false)}>{t('Cancel')}</Button>
		<Button loading={saving} disabled={!supplierForm.name.trim()} onclick={saveSupplier}>
			{t('Save')}
		</Button>
	{/snippet}
</Modal>

<Modal
	open={addingRecurring}
	title={t('Add recurring expense')}
	onclose={() => (addingRecurring = false)}
>
	<div class="flex flex-col gap-4">
		<Input label={t('What for')} bind:value={recurringForm.description} required />
		<div class="grid gap-4 sm:grid-cols-3">
			<Input
				type="number"
				min="0"
				step="0.01"
				inputmode="decimal"
				label={t('Amount')}
				bind:value={recurringForm.total}
				required
			/>
			<Select
				label={t('Repeats')}
				bind:value={recurringForm.frequency}
				options={[
					{ value: 'monthly', label: t('Monthly') },
					{ value: 'quarterly', label: t('Quarterly') },
					{ value: 'yearly', label: t('Yearly') }
				]}
			/>
			<Input type="date" label={t('First on')} bind:value={recurringForm.starts_on} />
		</div>
		<MoreFields>
			<div class="grid gap-4 sm:grid-cols-2">
				<Select
					label={t('Category')}
					bind:value={recurringForm.account_id}
					options={categoryOptions}
				/>
				<Select
					label={t('Paid from')}
					bind:value={recurringForm.paid_from_account_id}
					options={[...payFromOptions, { value: '', label: t('Not paid yet (a bill)') }]}
				/>
			</div>
		</MoreFields>
	</div>
	{#snippet footer()}
		<Button variant="ghost" onclick={() => (addingRecurring = false)}>{t('Cancel')}</Button>
		<Button
			loading={saving}
			disabled={!amountOrNull(recurringForm.total) || !recurringForm.description.trim()}
			onclick={saveRecurring}>{t('Save')}</Button
		>
	{/snippet}
</Modal>
