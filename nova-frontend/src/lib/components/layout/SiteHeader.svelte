<script>
	import { t, m } from '$lib/i18n/index.svelte.js';
	import { page } from '$app/state';
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';

	import { authStore } from '../../stores/auth.svelte.js';
	import { superuserStore } from '../../stores/superuser.svelte.js';
	import { toastStore } from '../../stores/toast.svelte.js';
	import { isPublicChromeRoute } from '../../utils/routeChrome.js';

	import Button from '../ui/Button.svelte';
	import Icon from '../ui/Icon.svelte';
	import ThemeToggle from '../ui/ThemeToggle.svelte';
	import LanguageSwitch from '../ui/LanguageSwitch.svelte';
	import TenantSwitcher from '../tenant/TenantSwitcher.svelte';
	import Logo from './Logo.svelte';
	import Container from '../marketing/Container.svelte';

	let isPublic = $derived(isPublicChromeRoute(page.url.pathname));
	// The dashboard draws its own chrome (sidebar + mobile top bar).
	let isDashboard = $derived(page.url.pathname.startsWith('/app'));
	let mobileOpen = $state(false);
	// The release strip belongs to the marketing pages, not to booking or account flows.
	const MARKETING_PAGES = /** @type {const} */ (['/', '/features', '/pricing', '/about']);
	// Customers have no pricing page (it sends them to /discover), so no strip either.
	let showAnnouncement = $derived(
		!authStore.isCustomer && MARKETING_PAGES.some((path) => page.url.pathname === resolve(path))
	);

	$effect(() => {
		page.url.pathname;
		mobileOpen = false;
	});

	// The console link is for Nuvyra administrators only; `/admin` checks again.
	$effect(() => {
		if (authStore.isAuthenticated) {
			superuserStore.load(String(authStore.principal?.sub ?? '')).catch(() => {});
		}
	});
	let showAdmin = $derived(authStore.isAuthenticated && superuserStore.isSuperuser);

	/** Escape closes the menu, as it would any disclosure. @param {KeyboardEvent} event */
	function onKeydown(event) {
		if (event.key === 'Escape' && mobileOpen) mobileOpen = false;
	}

	/** @typedef {'/about'|'/features'|'/pricing'|'/discover'} PublicNavHref */

	/** @type {{ href: PublicNavHref, label: string }[]} */
	const publicNavLinks = [
		{ href: '/about', label: m('About') },
		{ href: '/features', label: m('Features') },
		{ href: '/pricing', label: m('Pricing') },
		{ href: '/discover', label: m('Book a treatment') }
	];
	// Customers have no pricing page (it sends them to /discover), so no link to it.
	let navLinks = $derived(
		authStore.isCustomer
			? publicNavLinks.filter((link) => link.href !== '/pricing')
			: publicNavLinks
	);

	/** @param {PublicNavHref} href */
	function isActiveLink(href) {
		const path = resolve(href);
		return page.url.pathname === path || page.url.pathname.startsWith(`${path}/`);
	}

	async function handleSignOut() {
		authStore.logout();
		toastStore.info(t('Signed out.'));
		await goto(resolve('/'));
	}
</script>

<svelte:window onkeydown={onKeydown} />

{#if isDashboard}
	<!-- /app renders its own shell in routes/app/+layout.svelte -->
{:else if isPublic}
	{#if showAnnouncement}
		<!-- The release strip: scrolls away, while the nav below stays. -->
		<div class="bg-night text-reverse">
			<Container
				size="xl"
				class="flex min-h-10 items-center justify-center py-2 text-center text-xs tracking-[-0.02em]"
			>
				<a
					href={resolve('/pricing')}
					class="group inline-flex items-center gap-1.5 rounded-sm focus-ring"
				>
					<span class="text-silver">{t('Every plan starts with a 7-day free trial.')}</span>
					<span class="text-brand-400 group-hover:text-brand-300">{t('See pricing')}</span>
					<Icon name="arrow-right" class="size-3 text-brand-400 rtl:rotate-180" />
				</a>
			</Container>
		</div>
	{/if}
	<header class="sticky top-0 z-40 bg-surface shadow-nav">
		<Container size="xl">
			<div>
				<div class="flex h-[3.75rem] items-center justify-between gap-4 sm:gap-6">
					<!-- Brand -->
					<div class="flex min-w-0 items-center gap-6 xl:gap-8">
						<a
							href={resolve('/')}
							class="shrink-0 transition-opacity hover:opacity-80"
							aria-label={t('Nuvyra home')}
						>
							<Logo />
						</a>

						<!-- Desktop navigation -->
						<nav class="hidden items-center gap-1 lg:flex" aria-label={t('Main navigation')}>
							{#each navLinks as link (link.href)}
								<a
									href={resolve(link.href)}
									aria-current={isActiveLink(link.href) ? 'page' : undefined}
									class={[
										'rounded-control px-3 py-2 text-sm font-semibold tracking-[-0.01em] focus-ring transition-colors',
										isActiveLink(link.href) ? 'text-fg' : 'text-fg-muted hover:text-fg'
									].join(' ')}
								>
									{t(link.label)}
								</a>
							{/each}
						</nav>

						<!-- Authenticated shortcuts -->
						{#if authStore.isAuthenticated}
							<div class="hidden h-5 w-px bg-line lg:block"></div>

							{#if authStore.isStaff}
								<a
									href={resolve('/app')}
									class="hidden text-sm font-semibold text-fg-secondary transition-colors hover:text-fg lg:block"
								>
									{t('Dashboard')}
								</a>
							{:else}
								<a
									href={resolve('/bookings')}
									class="hidden text-sm font-semibold text-fg-secondary transition-colors hover:text-fg lg:block"
								>
									{t('My bookings')}
								</a>
							{/if}

							{#if showAdmin}
								<a
									href={resolve('/admin')}
									aria-current={page.url.pathname.startsWith('/admin') ? 'page' : undefined}
									class="hidden text-sm font-semibold text-fg-secondary transition-colors hover:text-fg aria-[current=page]:text-accent lg:block"
								>
									{t('Admin')}
								</a>
							{/if}
						{/if}
					</div>

					<!-- Desktop actions. The page links only fit from `lg`, so everything
				     below that uses the menu; one breakpoint for both, or a band of
				     widths shows neither. -->
					<div class="hidden shrink-0 items-center gap-2 lg:flex">
						<div class="flex items-center">
							<LanguageSwitch />
							<ThemeToggle />
						</div>

						<div class="mx-1 h-7 w-px bg-line"></div>

						{#if authStore.isAuthenticated}
							{#if authStore.isStaff}
								<div class="w-36 xl:w-44">
									<TenantSwitcher />
								</div>
							{/if}

							<Button variant="ghost" size="sm" onclick={handleSignOut} class="text-fg-secondary">
								{t('Sign out')}
							</Button>
						{:else}
							<Button variant="ghost" size="sm" href={resolve('/login')} class="h-9 font-semibold"
								>{t('Sign in')}</Button
							>

							<Button size="sm" href={resolve('/register')} class="h-9">{t('Get started')}</Button>
						{/if}
					</div>

					<!-- Phone and tablet controls -->
					<div class="flex shrink-0 items-center gap-2 lg:hidden">
						{#if !authStore.isAuthenticated}
							<!-- Room for them from `sm`; below that they are in the menu. The
						     wrapper hides them: `Button`'s own `inline-flex` would beat a
						     `hidden` passed to it. -->
							<div class="hidden items-center gap-2 sm:flex">
								<Button variant="ghost" size="sm" href={resolve('/login')}>{t('Sign in')}</Button>
								<Button size="sm" href={resolve('/register')}>{t('Get started')}</Button>
							</div>
						{/if}
						<LanguageSwitch compact />
						<ThemeToggle />

						<button
							type="button"
							aria-controls="site-mobile-menu"
							onclick={() => (mobileOpen = !mobileOpen)}
							class="inline-flex size-10 items-center justify-center rounded-control border border-line bg-surface text-fg-secondary transition-colors hover:bg-surface-muted"
							aria-label={mobileOpen ? t('Close menu') : t('Open menu')}
							aria-expanded={mobileOpen}
						>
							<Icon name={mobileOpen ? 'x' : 'menu'} class="size-5" />
						</button>
					</div>
				</div>

				<!-- Phone and tablet navigation -->
				{#if mobileOpen}
					<div
						id="site-mobile-menu"
						class="max-h-[calc(100dvh-3.75rem)] overflow-y-auto border-t border-line px-1 py-3 lg:hidden"
					>
						<nav class="space-y-1" aria-label={t('Mobile navigation')}>
							{#each navLinks as link (link.href)}
								<a
									href={resolve(link.href)}
									aria-current={isActiveLink(link.href) ? 'page' : undefined}
									class={[
										'flex items-center justify-between rounded-card px-3 py-3 text-sm font-medium transition-colors',
										isActiveLink(link.href)
											? 'bg-accent-soft text-accent'
											: 'text-fg-secondary hover:bg-surface-muted hover:text-fg'
									].join(' ')}
								>
									{t(link.label)}
									<Icon
										name="arrow-right"
										class={[
											'size-4 rtl:rotate-180',
											isActiveLink(link.href) ? '' : 'opacity-40'
										].join(' ')}
									/>
								</a>
							{/each}

							{#if authStore.isAuthenticated && !authStore.isStaff}
								<a
									href={resolve('/bookings')}
									class="flex items-center justify-between rounded-card px-3 py-3 text-sm font-medium text-fg-secondary hover:bg-surface-muted"
								>
									{t('My bookings')}
									<Icon name="arrow-right" class="size-4 opacity-40 rtl:rotate-180" />
								</a>
							{/if}

							{#if authStore.isAuthenticated}
								<a
									href={resolve('/account/security')}
									class="flex items-center justify-between rounded-card px-3 py-3 text-sm font-medium text-fg-secondary hover:bg-surface-muted"
								>
									{t('Sign-in security')}
									<Icon name="arrow-right" class="size-4 opacity-40 rtl:rotate-180" />
								</a>
							{/if}

							{#if authStore.isStaff}
								<a
									href={resolve('/app')}
									class="flex items-center justify-between rounded-card px-3 py-3 text-sm font-medium text-fg-secondary hover:bg-surface-muted"
								>
									{t('Dashboard')}
									<Icon name="arrow-right" class="size-4 opacity-40 rtl:rotate-180" />
								</a>
							{/if}

							{#if showAdmin}
								<a
									href={resolve('/admin')}
									class="flex items-center justify-between rounded-card px-3 py-3 text-sm font-medium text-fg-secondary hover:bg-surface-muted"
								>
									{t('Admin')}
									<Icon name="arrow-right" class="size-4 opacity-40 rtl:rotate-180" />
								</a>
							{/if}
						</nav>

						<div
							class={[
								'mt-4 border-t border-line pt-4',
								// Signed out, its only content is in the bar itself from `sm`.
								!authStore.isAuthenticated && 'sm:hidden'
							]}
						>
							{#if authStore.isAuthenticated}
								{#if authStore.isStaff}
									<div class="mb-3">
										<TenantSwitcher />
									</div>
								{/if}

								<Button variant="outline" size="sm" class="w-full" onclick={handleSignOut}>
									{t('Sign out')}
								</Button>
							{:else}
								<div class="grid grid-cols-2 gap-2">
									<Button variant="outline" size="sm" href={resolve('/login')}
										>{t('Sign in')}</Button
									>

									<Button size="sm" href={resolve('/register')}>{t('Get started')}</Button>
								</div>
							{/if}
						</div>
					</div>
				{/if}
			</div>
		</Container>
	</header>
{:else}
	<!-- Compact application/demo shell -->
	<header class="bg-surface shadow-nav">
		<div
			class="mx-auto flex min-h-14 max-w-7xl items-center justify-between gap-4 px-4 sm:px-6 lg:px-8"
		>
			<div class="flex min-w-0 items-center gap-5">
				<a
					href={resolve('/')}
					class="shrink-0 transition-opacity hover:opacity-80"
					aria-label={t('Nuvyra home')}
				>
					<Logo />
				</a>

				<div class="hidden h-5 w-px bg-line sm:block"></div>

				<a
					href={resolve('/discover')}
					class="hidden text-sm font-medium text-fg-secondary transition-colors hover:text-fg sm:block"
				>
					{t('Book a treatment')}
				</a>

				{#if authStore.isAuthenticated && !authStore.isStaff}
					<a
						href={resolve('/bookings')}
						class="hidden text-sm font-medium text-fg-secondary transition-colors hover:text-fg sm:block"
					>
						{t('My bookings')}
					</a>
				{/if}

				{#if authStore.isStaff}
					<a
						href={resolve('/app')}
						class="hidden text-sm font-semibold text-fg-secondary transition-colors hover:text-fg sm:block"
					>
						{t('Dashboard')}
					</a>
				{/if}

				{#if showAdmin}
					<a
						href={resolve('/admin')}
						class="hidden text-sm font-semibold text-fg-secondary transition-colors hover:text-fg sm:block"
					>
						{t('Admin')}
					</a>
				{/if}
			</div>

			<div class="flex shrink-0 items-center gap-2">
				<LanguageSwitch compact />
				<ThemeToggle />

				<div class="hidden h-6 w-px bg-line sm:block"></div>

				{#if authStore.isAuthenticated}
					{#if authStore.isStaff}
						<div class="hidden w-44 sm:block">
							<TenantSwitcher />
						</div>
					{/if}

					<Button variant="ghost" size="sm" onclick={handleSignOut}>
						<span class="hidden sm:inline">{t('Sign out')}</span>
						<Icon name="log-out" class="size-4 sm:hidden" />
					</Button>
				{:else}
					<Button variant="ghost" size="sm" href={resolve('/login')}>{t('Sign in')}</Button>

					<Button size="sm" href={resolve('/register')} class="hidden sm:inline-flex">
						{t('Sign up')}
					</Button>
				{/if}
			</div>
		</div>
	</header>
{/if}
