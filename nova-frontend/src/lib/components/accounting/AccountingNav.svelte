<script>
	import { t, m } from '$lib/i18n/index.svelte.js';
	/**
	 * The accounting area's sections, as links styled like the dashboard's
	 * segmented tabs. What a salon uses every day comes first; the ledger
	 * views an accountant needs (the journal and the chart of accounts) and
	 * the settings sit apart, after it. VAT appears only once the business is
	 * registered: before that the overview shows the registration threshold.
	 * Scrolls sideways on a phone rather than wrapping.
	 */
	import { page } from '$app/state';
	import { resolve } from '$app/paths';
	import { accountingStore } from '$lib/stores/accounting.svelte.js';

	/**
	 * @typedef {'/app/accounting'|'/app/accounting/sales'|'/app/accounting/expenses'|'/app/accounting/reports'|'/app/accounting/vat'|'/app/accounting/commissions'|'/app/accounting/journal'|'/app/accounting/accounts'|'/app/accounting/settings'} AccountingHref
	 * @typedef {{ href: AccountingHref, label: string }} Section
	 */

	let vatRegistered = $derived(Boolean(accountingStore.settings?.vat_registered));

	/** @type {Section[]} */
	let everyday = $derived([
		{ href: '/app/accounting', label: m('Overview') },
		{ href: '/app/accounting/sales', label: m('Sales') },
		{ href: '/app/accounting/expenses', label: m('Expenses') },
		{ href: '/app/accounting/commissions', label: m('Staff pay') },
		{ href: '/app/accounting/reports', label: m('Reports') },
		...(vatRegistered
			? [{ href: /** @type {AccountingHref} */ ('/app/accounting/vat'), label: m('VAT') }]
			: [])
	]);

	/** @type {Section[]} */
	const advanced = [
		{ href: '/app/accounting/journal', label: m('Journal') },
		{ href: '/app/accounting/accounts', label: m('Accounts') },
		{ href: '/app/accounting/settings', label: m('Settings') }
	];

	let current = $derived(page.url.pathname);

	/** @param {AccountingHref} href */
	function isActive(href) {
		const target = resolve(href);
		return href === '/app/accounting'
			? current === target
			: current === target || current.startsWith(`${target}/`);
	}
</script>

{#snippet tabs(/** @type {Section[]} */ sections)}
	{#each sections as section (section.href)}
		{@const active = isActive(section.href)}
		<li>
			<a
				href={resolve(section.href)}
				aria-current={active ? 'page' : undefined}
				class={[
					'inline-flex h-8 items-center rounded-inset px-3 text-sm font-medium whitespace-nowrap focus-ring transition-colors duration-fast',
					active ? 'bg-surface text-fg shadow-card' : 'text-fg-muted hover:text-fg'
				].join(' ')}
			>
				{t(section.label)}
			</a>
		</li>
	{/each}
{/snippet}

<nav aria-label={t('Accounting')} class="-mx-1 mb-6 overflow-x-auto px-1">
	<div class="flex w-max items-center gap-3">
		<ul class="flex gap-1 rounded-control bg-surface-sunken p-1">
			{@render tabs(everyday)}
		</ul>
		<span class="font-label text-xs text-fg-subtle uppercase">{t('For your accountant')}</span>
		<ul
			class="flex gap-1 rounded-control bg-surface-sunken p-1"
			aria-label={t('For your accountant')}
		>
			{@render tabs(advanced)}
		</ul>
	</div>
</nav>
