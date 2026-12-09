<script>
	import { t, m } from '$lib/i18n/index.svelte.js';
	import { resolve } from '$app/paths';
	import { authStore } from '$lib/stores/auth.svelte.js';
	import Logo from './Logo.svelte';
	import Container from '../marketing/Container.svelte';

	/**
	 * The complete ending every public page shares: the night band, a
	 * generous entrance, the mark and categorized link columns, then a
	 * clearly subordinate line of disclosures. It stays night in both themes.
	 */

	const year = new Date().getFullYear();

	/** @typedef {{ label: string, href: '/features'|'/pricing'|'/discover'|'/about'|'/app'|'/bookings'|'/login'|'/register', query?: string }} FooterLink */

	// Customers have no pricing page (it sends them to /discover), so no link to it.
	/** @type {FooterLink[]} */
	let productLinks = $derived([
		{ label: m('Features'), href: '/features' },
		...(authStore.isCustomer
			? []
			: [{ label: m('Pricing'), href: /** @type {const} */ ('/pricing') }]),
		{ label: m('About'), href: '/about' }
	]);

	/** @type {FooterLink[]} */
	let customerLinks = $derived([
		{ label: m('Book a treatment'), href: '/discover' },
		authStore.isAuthenticated && !authStore.isStaff
			? { label: m('My bookings'), href: '/bookings' }
			: { label: m('Create an account'), href: '/register', query: '?as=customer' }
	]);

	/** @type {FooterLink[]} */
	let businessLinks = $derived(
		authStore.isAuthenticated && authStore.isStaff
			? [{ label: m('Dashboard'), href: '/app' }]
			: [
					{ label: m('Start free trial'), href: '/register', query: '?as=business' },
					{ label: m('Sign in'), href: '/login' }
				]
	);

	/** @type {{ title: string, links: FooterLink[] }[]} */
	let columns = $derived([
		{ title: m('Product'), links: productLinks },
		{ title: m('For customers'), links: customerLinks },
		{ title: m('For businesses'), links: businessLinks }
	]);
</script>

<footer class="bg-night text-gray-link">
	<Container size="xl">
		<div
			class="grid gap-12 pt-20 pb-16 sm:pt-28 lg:grid-cols-[1.4fr_repeat(3,1fr)] lg:pt-40 lg:pb-24"
		>
			<div class="max-w-xs">
				<Logo inverse />
				<p class="mt-6 text-sm leading-6">
					{t(
						'Bookings, walk-ins and payments for salons, spas, massage centres and beauty clinics in the GCC.'
					)}
				</p>
			</div>

			{#each columns as column (column.title)}
				<nav aria-label={t(column.title)}>
					<h3 class="text-sm font-medium text-reverse">{t(column.title)}</h3>
					<ul class="mt-5 space-y-3">
						{#each column.links as link (link.href + (link.query ?? ''))}
							<li>
								<!-- eslint-disable svelte/no-navigation-without-resolve -- resolved, plus a query -->
								<a
									href={`${resolve(link.href)}${link.query ?? ''}`}
									class="rounded-sm text-base focus-ring transition-colors duration-base hover:text-brand-400 active:text-brand-500"
								>
									{t(link.label)}
								</a>
								<!-- eslint-enable svelte/no-navigation-without-resolve -->
							</li>
						{/each}
					</ul>
				</nav>
			{/each}
		</div>

		<div
			class="flex flex-col gap-3 border-t border-white/10 py-8 text-xs leading-5 text-silver/80 sm:flex-row sm:justify-between lg:pb-40"
		>
			<p>{t('© {year} Nuvyra. All rights reserved.', { year })}</p>
			<p class="max-w-xl sm:text-end">
				{t(
					'Card details never reach Nuvyra. Messages are sent over WhatsApp only to customers who agreed to receive them.'
				)}
			</p>
		</div>
	</Container>
</footer>
