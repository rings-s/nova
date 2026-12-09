<script>
	import { t, m } from '$lib/i18n/index.svelte.js';
	/**
	 * The tenant dashboard's section nav, grouped by job: the day-to-day
	 * operating screens first, then the ones that set the business up. The
	 * same list renders in the desktop sidebar and the mobile drawer.
	 */
	import { page } from '$app/state';
	import { resolve } from '$app/paths';
	import Icon from '../ui/Icon.svelte';
	import { accessStore } from '../../stores/access.svelte.js';
	import { authStore } from '../../stores/auth.svelte.js';
	import { superuserStore } from '../../stores/superuser.svelte.js';

	/** @type {{ onnavigate?: () => void, collapsed?: boolean }} */
	let { onnavigate, collapsed = false } = $props();

	/**
	 * @typedef {'/app'|'/app/catalog'|'/app/bookings'|'/app/check-in'|'/app/queue'|'/app/customers'|'/app/calls'|'/app/follow-ups'|'/app/cash-drawer'|'/app/reviews'|'/app/analytics'|'/app/accounting'|'/app/ai'|'/app/billing'|'/app/team'|'/admin'} AppHref
	 * @type {{ label: string, superuser?: boolean, items: { href: AppHref, label: string, icon: import('../ui/Icon.svelte').IconName, needs?: import('../../api/identity.js').StaffPermission|import('../../api/identity.js').StaffPermission[] }[] }[]}
	 */
	const groups = [
		{
			label: m('Operate'),
			items: [
				{ href: '/app', label: m('Overview'), icon: 'home' },
				{ href: '/app/bookings', label: m('Bookings'), icon: 'calendar' },
				{ href: '/app/check-in', label: m('Check-in'), icon: 'shield-check' },
				{ href: '/app/queue', label: m('Walk-in queue'), icon: 'users' },
				// The till: whoever takes payment at the counter.
				{
					href: '/app/cash-drawer',
					label: m('Cash drawer'),
					icon: 'credit-card',
					needs: 'take_payments'
				},
				{ href: '/app/customers', label: m('Customers'), icon: 'user', needs: 'view_customers' },
				// Callers' numbers are customer data, as on the customer pages.
				{ href: '/app/calls', label: m('Calls'), icon: 'phone', needs: 'view_customers' },
				// Customers an assistant promised a person would get back to.
				{
					href: '/app/follow-ups',
					label: m('Follow-ups'),
					icon: 'inbox',
					needs: 'view_customers'
				}
			]
		},
		{
			label: m('Business'),
			items: [
				{ href: '/app/catalog', label: m('Catalog'), icon: 'layers' },
				{ href: '/app/reviews', label: m('Reviews'), icon: 'star' },
				{
					href: '/app/analytics',
					label: m('Analytics'),
					icon: 'chart-bar',
					needs: 'view_analytics'
				},
				// The business's own books (docs/16).
				{
					href: '/app/accounting',
					label: m('Accounting'),
					icon: 'receipt',
					needs: 'view_financials'
				},
				// Shown when the role can use at least one owner agent; the page
				// itself lists which. Both the accountant and the analyst need one.
				{
					href: '/app/ai',
					label: m('AI assistant'),
					icon: 'sparkles',
					needs: ['view_financials', 'view_analytics']
				},
				{
					href: '/app/billing',
					label: m('Billing'),
					icon: 'credit-card',
					needs: 'view_financials'
				},
				{ href: '/app/team', label: m('Team'), icon: 'user-check' }
			]
		},
		// Nuvyra administrators only, whichever business they are in.
		{
			label: m('Platform'),
			superuser: true,
			items: [{ href: '/admin', label: m('Nuvyra administration'), icon: 'shield-check' }]
		}
	];

	$effect(() => {
		if (authStore.isAuthenticated) {
			superuserStore.load(String(authStore.principal?.sub ?? '')).catch(() => {});
		}
	});

	let current = $derived(page.url.pathname);

	// Only the pages this role can use in this business. A link that can only
	// ever answer "not allowed" is noise; the server still guards each page.
	let visibleGroups = $derived(
		groups
			.filter((group) => !group.superuser || superuserStore.isSuperuser)
			.map((group) => ({
				...group,
				items: group.items.filter(
					(item) =>
						!item.needs ||
						(Array.isArray(item.needs)
							? item.needs.some((need) => accessStore.can(need))
							: accessStore.can(item.needs))
				)
			}))
	);

	/**
	 * `/app` itself must match exactly — it's a prefix of every other item too.
	 * @param {string} href
	 */
	function isActive(href) {
		return href === '/app' ? current === href : current === href || current.startsWith(`${href}/`);
	}
</script>

<nav
	class={['flex flex-col', collapsed ? 'gap-3 lg:gap-4' : 'gap-6'].join(' ')}
	aria-label={t('Dashboard')}
>
	{#each visibleGroups as group (group.label)}
		<div>
			<p
				class={[
					'mb-1.5 px-3 text-[11px] font-semibold tracking-wider text-fg-subtle uppercase',
					collapsed && 'lg:sr-only'
				].join(' ')}
			>
				{t(group.label)}
			</p>
			<ul class={['flex flex-col gap-0.5', collapsed && 'lg:items-center'].join(' ')}>
				{#each group.items as item (item.href)}
					{@const active = isActive(item.href)}
					<li>
						<a
							href={resolve(item.href)}
							onclick={onnavigate}
							aria-current={active ? 'page' : undefined}
							aria-label={collapsed ? t(item.label) : undefined}
							title={collapsed ? t(item.label) : undefined}
							class={[
								'group relative flex h-9 items-center gap-3 rounded-control px-3 text-sm font-medium',
								collapsed && 'lg:size-10 lg:justify-center lg:gap-0 lg:px-0',
								'focus-ring transition-colors duration-fast',
								active
									? 'bg-surface text-fg shadow-card ring-1 ring-line dark:bg-surface-muted/70 dark:ring-white/5'
									: 'text-fg-muted hover:bg-surface-muted/70 hover:text-fg'
							].join(' ')}
						>
							{#if active}
								<span
									class="absolute inset-y-2 -start-3 w-[3px] rounded-e-full bg-brand-500"
									aria-hidden="true"
								></span>
							{/if}
							<Icon
								name={item.icon}
								class={`size-[18px] shrink-0 ${active ? 'text-accent' : 'text-fg-subtle group-hover:text-fg-muted'}`}
							/>
							<span class={collapsed ? 'lg:hidden' : ''}>{t(item.label)}</span>
						</a>
					</li>
				{/each}
			</ul>
		</div>
	{/each}
</nav>
