<script>
	import { t, m, i18n } from '$lib/i18n/index.svelte.js';
	/**
	 * The chart of accounts, grouped as the statements group it, each account
	 * with today's balance (a link into its ledger). Search, add and rename in
	 * place.
	 *
	 * Standard accounts are the ones Nuvyra posts to: they can be renamed, never
	 * renumbered, regrouped or turned off. A balance is shown in the account's
	 * natural direction: debit for assets and expenses, credit for the rest.
	 */
	import { resolve } from '$app/paths';
	import { tenantStore } from '$lib/stores/tenant.svelte.js';
	import { businessStore } from '$lib/stores/business.svelte.js';
	import { accessStore } from '$lib/stores/access.svelte.js';
	import { accountingStore } from '$lib/stores/accounting.svelte.js';
	import { toastStore } from '$lib/stores/toast.svelte.js';
	import { createAccount, getReport, updateAccount } from '$lib/api/accounting.js';
	import { formatMoney } from '$lib/utils/money.js';
	import { fromCents, toCents, today } from '$lib/components/accounting/dates.js';

	import Badge from '$lib/components/ui/Badge.svelte';
	import Button from '$lib/components/ui/Button.svelte';
	import Checkbox from '$lib/components/ui/Checkbox.svelte';
	import Icon from '$lib/components/ui/Icon.svelte';
	import Input from '$lib/components/ui/Input.svelte';
	import Select from '$lib/components/ui/Select.svelte';
	import Skeleton from '$lib/components/ui/Skeleton.svelte';

	/** @typedef {import('$lib/api/accounting.js').LedgerAccount} LedgerAccount */
	/** @typedef {import('$lib/api/accounting.js').AccountGroup} AccountGroup */

	let tenantId = $derived(/** @type {string} */ (tenantStore.activeTenantId));
	let businessId = $derived(/** @type {string} */ (businessStore.activeBusinessId));
	let currency = $derived(accountingStore.settings?.currency ?? 'SAR');
	let canKeep = $derived(accessStore.can('manage_bookkeeping'));

	/** The statements' order. @type {[AccountGroup, string][]} */
	const GROUPS = [
		['current_asset', m('Current assets')],
		['non_current_asset', m('Non-current assets')],
		['current_liability', m('Current liabilities')],
		['non_current_liability', m('Non-current liabilities')],
		['equity', m('Equity')],
		['revenue', m('Revenue')],
		['contra_revenue', m('Discounts and returns')],
		['cost_of_services', m('Cost of services')],
		['operating_expense', m('Operating expenses')],
		['other_expense', m('Other expenses')]
	];
	/** Where profit and loss begins in GROUPS. */
	const INCOME_FROM = 5;

	// --- balances ---------------------------------------------------------------

	/** Net debit in halalas per account id, from today's trial balance. @type {Record<string, number>} */
	let netDebit = $state({});
	let loading = $state(true);
	let failed = $state(false);

	$effect(() => {
		if (!tenantId || !businessId) return;
		loading = true;
		failed = false;
		getReport(tenantId, businessId, 'trial-balance', { as_of: today() })
			.then((trial) => {
				/** @type {Record<string, number>} */
				const next = {};
				for (const row of trial.rows)
					next[row.account_id] = toCents(row.debit) - toCents(row.credit);
				netDebit = next;
			})
			.catch(() => (failed = true))
			.finally(() => (loading = false));
	});

	/** @param {LedgerAccount} a */
	const debitNormal = (a) => a.account_type === 'asset' || a.account_type === 'expense';
	/** @param {LedgerAccount} a */
	const balanceOf = (a) => (debitNormal(a) ? 1 : -1) * (netDebit[a.id] ?? 0);
	/** @param {string} accountType */
	const totalOf = (accountType) =>
		accountingStore.accounts
			.filter((a) => a.account_type === accountType)
			.reduce((sum, a) => sum + balanceOf(a), 0);

	/** Negative in brackets, as statements print it. @param {number} cents */
	function figure(cents) {
		const text = formatMoney(fromCents(Math.abs(cents)), currency);
		return cents < 0 ? `(${text})` : text;
	}

	let equation = $derived.by(() => {
		const terms = [
			{ label: t('Assets'), value: totalOf('asset') },
			{ label: t('Liabilities'), value: totalOf('liability') },
			{ label: t('Equity'), value: totalOf('equity') },
			{ label: t('Profit so far'), value: totalOf('revenue') - totalOf('expense') }
		];
		const [assets, ...rest] = terms;
		return { terms, balanced: assets.value === rest.reduce((s, x) => s + x.value, 0) };
	});

	// --- search and filter ------------------------------------------------------

	let query = $state('');
	let withBalance = $state(false);
	let showInactive = $state(false);
	let inactiveCount = $derived(accountingStore.accounts.filter((a) => !a.is_active).length);

	/** @param {LedgerAccount} a */
	function shown(a) {
		const q = query.trim();
		return (
			(showInactive || a.is_active) &&
			(!withBalance || balanceOf(a) !== 0) &&
			(!q ||
				a.code.startsWith(q) ||
				a.name_en.toLowerCase().includes(q.toLowerCase()) ||
				a.name_ar.includes(q))
		);
	}

	let sections = $derived(
		GROUPS.map(([group, label], index) => {
			const accounts = accountingStore.accounts
				.filter((a) => a.group === group && shown(a))
				.sort((a, b) => a.code.localeCompare(b.code, 'en', { numeric: true }));
			return {
				group,
				label,
				accounts,
				income: index >= INCOME_FROM,
				total: accounts.reduce((sum, a) => sum + balanceOf(a), 0)
			};
		}).filter((s) => s.accounts.length > 0)
	);

	/** @param {LedgerAccount} a */
	const nameOf = (a) => (i18n.locale === 'ar' ? a.name_ar : a.name_en);
	/** @param {LedgerAccount} a */
	const ledgerHref = (a) =>
		`${resolve('/app/accounting/reports')}?report=general-ledger&account=${a.id}`;

	// --- add and edit: one form ---------------------------------------------------

	/** `id` null is a new account. */
	let form = $state(
		/** @type {null | { id: string|null, system: boolean, code: string, name_en: string, name_ar: string, group: AccountGroup, is_cash: boolean, is_active: boolean }} */ (
			null
		)
	);
	let saving = $state(false);

	/** One after the group's highest code. @param {AccountGroup} group */
	function nextCode(group) {
		const codes = accountingStore.accounts
			.filter((a) => a.group === group)
			.map((a) => Number(a.code))
			.filter(Number.isFinite);
		if (!codes.length) return '';
		const taken = new Set(accountingStore.accounts.map((a) => a.code));
		let code = Math.max(...codes) + 1;
		while (taken.has(String(code))) code += 1;
		return String(code);
	}

	/** @param {AccountGroup} [group] */
	function startAdd(group = 'operating_expense') {
		form = {
			id: null,
			system: false,
			code: nextCode(group),
			name_en: '',
			name_ar: '',
			group,
			is_cash: false,
			is_active: true
		};
	}

	/** @param {LedgerAccount} a */
	function startEdit(a) {
		form = {
			id: a.id,
			system: a.is_system,
			code: a.code,
			name_en: a.name_en,
			name_ar: a.name_ar,
			group: a.group,
			is_cash: a.is_cash,
			is_active: a.is_active
		};
	}

	async function save() {
		if (!form) return;
		const names = { name_en: form.name_en.trim(), name_ar: form.name_ar.trim() };
		saving = true;
		try {
			if (form.id === null) {
				await createAccount(tenantId, businessId, {
					...names,
					code: form.code.trim(),
					group: form.group,
					is_cash: form.group === 'current_asset' && form.is_cash
				});
			} else {
				// A standard account is renamed only.
				await updateAccount(tenantId, form.id, {
					...names,
					...(form.system ? {} : { code: form.code.trim(), is_active: form.is_active })
				});
			}
			await accountingStore.load(tenantId, businessId, { full: true, force: true });
			form = null;
			toastStore.success(t('Account saved.'));
		} catch (err) {
			toastStore.fromError(err);
		} finally {
			saving = false;
		}
	}
</script>

<svelte:window onkeydown={(event) => event.key === 'Escape' && (form = null)} />

{#snippet accountForm()}
	{#if form}
		{@const f = form}
		<form
			class="flex flex-col gap-3"
			aria-label={f.id ? t('Edit account {code}', { code: f.code }) : t('Add account')}
			onsubmit={(event) => {
				event.preventDefault();
				save();
			}}
		>
			<div
				class={[
					'grid gap-3',
					f.id ? 'sm:grid-cols-[7rem_1fr_1fr]' : 'sm:grid-cols-[minmax(0,14rem)_7rem_1fr_1fr]'
				].join(' ')}
			>
				{#if !f.id}
					<Select
						label={t('Group')}
						value={f.group}
						onchange={(/** @type {Event} */ e) => {
							f.group = /** @type {AccountGroup} */ (
								/** @type {HTMLSelectElement} */ (e.currentTarget).value
							);
							f.code = nextCode(f.group);
						}}
						options={GROUPS.map(([value, label]) => ({ value, label: t(label) }))}
					/>
				{/if}
				<Input
					label={t('Code')}
					bind:value={f.code}
					required
					inputmode="numeric"
					disabled={f.system}
					hint={f.system ? t('Kept: Nuvyra posts here') : null}
				/>
				<Input label={t('Name (English)')} bind:value={f.name_en} required />
				<Input label={t('Name (Arabic)')} bind:value={f.name_ar} dir="rtl" required />
			</div>
			<div class="flex flex-wrap items-center justify-between gap-3">
				{#if !f.id && f.group === 'current_asset'}
					<Checkbox bind:checked={f.is_cash} label={t('Holds cash (a till or a bank account)')} />
				{:else if f.id && !f.system}
					<Checkbox bind:checked={f.is_active} label={t('In use')} />
				{:else}
					<span></span>
				{/if}
				<div class="flex gap-2">
					<Button variant="ghost" size="sm" onclick={() => (form = null)}>{t('Cancel')}</Button>
					<Button
						type="submit"
						size="sm"
						loading={saving}
						disabled={!f.code.trim() || !f.name_en.trim() || !f.name_ar.trim()}
					>
						{t('Save')}
					</Button>
				</div>
			</div>
		</form>
	{/if}
{/snippet}

<!-- What the chart adds up to, today. -->
<section
	aria-label={t('The accounting equation')}
	class="mb-6 flex flex-wrap items-baseline gap-x-4 gap-y-2 rounded-card bg-surface px-5 py-4 text-sm shadow-card"
>
	{#if loading}
		<Skeleton class="h-7 w-full max-w-xl rounded-control" />
	{:else if failed}
		<p class="text-fg-muted">
			{t('Balances could not be loaded. The chart is still yours to edit.')}
		</p>
	{:else}
		{#each equation.terms as term, index (term.label)}
			{#if index > 0}
				<span aria-hidden="true" class="text-fg-subtle">{index === 1 ? '=' : '+'}</span>
			{/if}
			<span class="text-fg-muted">{term.label}</span>
			<span class="text-lg font-medium text-fg tabular-nums">{figure(term.value)}</span>
		{/each}
		<span
			class={[
				'ms-auto inline-flex items-center gap-1.5 text-xs font-medium',
				equation.balanced
					? 'text-emerald-700 dark:text-emerald-400'
					: 'text-red-600 dark:text-red-400'
			].join(' ')}
		>
			<Icon name={equation.balanced ? 'check' : 'info'} class="size-4" />
			{equation.balanced ? t('The books balance') : t('The books do not balance: contact support')}
		</span>
	{/if}
</section>

<div class="mb-4 flex flex-wrap items-center gap-x-4 gap-y-3">
	<Input
		type="search"
		bind:value={query}
		placeholder={t('Search by code or name')}
		aria-label={t('Search accounts')}
		class="w-full sm:w-64"
	/>
	<Checkbox bind:checked={withBalance} label={t('Only with a balance')} />
	{#if inactiveCount > 0}
		<Checkbox
			bind:checked={showInactive}
			label={t('Show {count} turned off', { count: inactiveCount })}
		/>
	{/if}
	{#if canKeep}
		<Button class="ms-auto" onclick={() => startAdd()} disabled={form?.id === null}>
			<Icon name="plus" class="size-4" />{t('Add account')}
		</Button>
	{/if}
</div>

{#if form?.id === null}
	<div class="mb-4 rounded-card border border-line bg-surface p-5 shadow-card">
		{@render accountForm()}
	</div>
{/if}

{#if sections.length === 0}
	<div class="rounded-card border border-dashed border-line-strong px-6 py-12 text-center">
		<p class="text-sm font-medium text-fg">
			{query.trim()
				? t('No account matches “{query}”', { query: query.trim() })
				: t('No account of this type has a balance yet')}
		</p>
		<Button
			class="mt-4"
			variant="outline"
			size="sm"
			onclick={() => {
				query = '';
				withBalance = false;
			}}
		>
			{t('Clear the search')}
		</Button>
	</div>
{:else}
	<div class="overflow-hidden rounded-card border border-line bg-surface shadow-card">
		<table class="w-full text-sm">
			<caption class="sr-only">{t('Chart of accounts with today’s balances')}</caption>
			<thead>
				<tr class="border-b border-line bg-surface-sunken text-xs text-fg-muted">
					<th scope="col" class="px-5 py-2.5 text-start font-medium">{t('Account')}</th>
					<th scope="col" class="px-5 py-2.5 text-end font-medium whitespace-nowrap">
						{t('Balance today')}
					</th>
					<th scope="col" class="w-12"><span class="sr-only">{t('Actions')}</span></th>
				</tr>
			</thead>
			{#each sections as section, index (section.group)}
				<tbody class="divide-y divide-line-subtle border-t border-line first:border-t-0">
					{#if index === 0 || sections[index - 1].income !== section.income}
						<tr>
							<th
								colspan="3"
								scope="colgroup"
								class="px-5 pt-5 pb-1 text-start font-label text-[11px] text-fg-subtle uppercase"
							>
								{section.income ? t('Profit and loss') : t('Balance sheet')}
							</th>
						</tr>
					{/if}
					<tr>
						<th scope="rowgroup" class="px-5 py-2 text-start font-medium text-fg">
							{t(section.label)}
						</th>
						<td class="px-5 py-2 text-end font-medium whitespace-nowrap text-fg tabular-nums">
							{#if !loading}{figure(section.total)}{/if}
						</td>
						<td class="px-2 py-1 text-end">
							{#if canKeep}
								<Button
									size="icon-sm"
									variant="ghost"
									aria-label={t('Add an account to {group}', { group: t(section.label) })}
									onclick={() => startAdd(section.group)}
								>
									<Icon name="plus" class="size-4" />
								</Button>
							{/if}
						</td>
					</tr>
					{#each section.accounts as account (account.id)}
						{@const cents = balanceOf(account)}
						{#if form?.id === account.id}
							<tr class="bg-surface-sunken">
								<td colspan="3" class="px-5 py-4">{@render accountForm()}</td>
							</tr>
						{:else}
							<tr class={account.is_active ? '' : 'opacity-60'}>
								<th scope="row" class="px-5 py-2.5 text-start font-normal">
									<span class="flex flex-wrap items-baseline gap-x-2 gap-y-1">
										<span class="w-10 text-xs text-fg-subtle tabular-nums">{account.code}</span>
										<span class="font-medium text-fg">{nameOf(account)}</span>
										{#if account.is_cash}<Badge size="sm" tone="info">{t('Cash')}</Badge>{/if}
										{#if !account.is_system}<Badge size="sm" tone="accent">{t('Yours')}</Badge>{/if}
										{#if !account.is_active}<Badge size="sm">{t('Turned off')}</Badge>{/if}
									</span>
								</th>
								<td class="px-5 py-2.5 text-end whitespace-nowrap tabular-nums">
									{#if loading}
										<Skeleton class="ms-auto h-4 w-20 rounded" />
									{:else if cents === 0}
										<span class="text-fg-subtle">—</span>
									{:else}
										<!-- ledgerHref() resolves the path and adds the query. -->
										<!-- eslint-disable svelte/no-navigation-without-resolve -->
										<a
											href={ledgerHref(account)}
											class="rounded text-fg underline-offset-4 focus-ring hover:underline"
											title={t('Open its ledger')}
										>
											{figure(cents)}
										</a>
										<!-- eslint-enable svelte/no-navigation-without-resolve -->
									{/if}
								</td>
								<td class="px-2 py-1 text-end">
									{#if canKeep}
										<Button
											size="icon-sm"
											variant="ghost"
											aria-label={t('Edit {name}', { name: nameOf(account) })}
											onclick={() => startEdit(account)}
										>
											<Icon name="pencil" class="size-4" />
										</Button>
									{/if}
								</td>
							</tr>
						{/if}
					{/each}
				</tbody>
			{/each}
		</table>
	</div>
	<p class="mt-3 text-xs text-fg-muted">
		{t(
			'Standard accounts are the ones Nuvyra posts to: rename them freely; their code and group stay. Accounts marked Yours you added, and can change or turn off.'
		)}
	</p>
{/if}
