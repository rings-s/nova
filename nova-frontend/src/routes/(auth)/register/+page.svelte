<script>
	import { t } from '$lib/i18n/index.svelte.js';
	import { pickBilingual } from '$lib/utils/bilingual.js';
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { untrack } from 'svelte';
	import { page } from '$app/state';
	import { landingPath } from '$lib/utils/landing.js';
	import { authStore } from '$lib/stores/auth.svelte.js';
	import { toastStore } from '$lib/stores/toast.svelte.js';
	import RegisterForm from '$lib/components/auth/RegisterForm.svelte';
	import Logo from '$lib/components/layout/Logo.svelte';
	import Badge from '$lib/components/ui/Badge.svelte';

	// `?plan=<tier>` from a pricing-page plan: once the salon exists, open
	// billing with that plan picked, which leads on to checkout.
	const requested = page.url.searchParams.get('plan');
	const plan = requested && ['solo', 'studio', 'chain'].includes(requested) ? requested : null;

	// Only for someone who arrives already signed in. Registering signs the new
	// account in *before* a business owner's salon is created, so reacting to
	// that sign-in would pull them off this page mid-registration.
	$effect(() => {
		untrack(() => {
			if (!authStore.isAuthenticated) return;
			if (authStore.isStaff && plan) {
				// eslint-disable-next-line svelte/no-navigation-without-resolve
				goto(`${resolve('/app/billing')}?plan=${plan}`);
			} else goto(resolve(landingPath(authStore)));
		});
	});

	/**
	 * @param {import('$lib/api/auth.js').RegisteredUser} user
	 * @param {{ intent: 'customer'|'business_owner', tenant?: import('$lib/api/identity.js').Tenant }} details
	 */
	function handleSuccess(user, details) {
		if (details.intent === 'business_owner') {
			toastStore.success(
				t('{name} is on Nuvyra.', {
					name: (details.tenant && pickBilingual(details.tenant, 'name')) || t('Your business')
				})
			);
			if (plan) {
				// eslint-disable-next-line svelte/no-navigation-without-resolve
				goto(`${resolve('/app/billing')}?plan=${plan}`);
			} else goto(resolve('/app'));
		} else {
			toastStore.success(t('Account created successfully.'));
			goto(resolve('/'));
		}
	}

	// `?as=business` from business sign-up links, `?as=customer` from booking
	// ones; anything else leaves the choice to the person.
	const as = page.url.searchParams.get('as');
	const initialIntent =
		as === 'business' ? 'business_owner' : as === 'customer' ? 'customer' : null;
	// `?email=` from the landing page's work-email field; only a prefill.
	const initialEmail = (page.url.searchParams.get('email') ?? '').slice(0, 254);
</script>

<svelte:head>
	<title>{t('Create account')} — Nuvyra</title>
</svelte:head>

<div class="animate-scale-in rounded-panel border border-line bg-surface p-7 shadow-overlay sm:p-9">
	<!-- Header -->
	<div class="flex items-center justify-between gap-4">
		<Logo />

		<Badge tone="success" size="sm">{t('7-Day Free Trial')}</Badge>
	</div>

	<!-- Intro -->
	<div class="mt-8">
		<p class="text-xs font-semibold tracking-wider text-accent uppercase">{t('Get started')}</p>

		<h1 class="mt-2 text-display-md text-fg">
			{t('Create your Nuvyra account')}
		</h1>

		<p class="mt-2 max-w-sm text-sm leading-6 text-fg-muted">
			{t('Book appointments as a customer, or set up your spa, salon or clinic on Nuvyra.')}
		</p>
	</div>

	<!-- Form -->
	<div class="mt-7">
		<RegisterForm onsuccess={handleSuccess} {initialIntent} {initialEmail} />
	</div>

	<!-- Login -->
	<div class="mt-8 border-t border-line-subtle pt-6 text-center">
		<p class="text-sm text-fg-muted">
			{t('Already have an account?')}
			<a href={resolve('/login')} class="ms-1 font-semibold text-accent hover:underline">
				{t('Sign in')}
			</a>
		</p>
	</div>
</div>
