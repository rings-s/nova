<script>
	import { t, m } from '$lib/i18n/index.svelte.js';
	import { resolve } from '$app/paths';
	import { goto } from '$app/navigation';
	import { authStore } from '$lib/stores/auth.svelte.js';
	import Button from '$lib/components/ui/Button.svelte';
	import Icon from '$lib/components/ui/Icon.svelte';
	import Container from '$lib/components/marketing/Container.svelte';
	import Section from '$lib/components/marketing/Section.svelte';
	import SectionHeading from '$lib/components/marketing/SectionHeading.svelte';

	// Illustrative prices only; the billing page shows the API's. `tier` is the
	// real PlanTier, carried to the billing page so the choice opens checkout.
	const tiers = [
		{
			tier: 'solo',
			name: m('Solo'),
			priceMonthly: 700,
			description: m('One location, one provider.'),
			label: m('For independent operators'),
			features: [
				m('Booking & walk-in queue'),
				m('WhatsApp confirmations & reminders'),
				m('Deposits with Mada & Apple Pay'),
				m('Marketplace listing')
			]
		},
		{
			tier: 'studio',
			name: m('Studio'),
			priceMonthly: 900,
			description: m('A small team, multiple providers.'),
			label: m('For growing teams'),
			features: [
				m('Everything in Solo'),
				m('Multiple providers & schedules'),
				m('AI chat assistant for staff'),
				m('Analytics & reporting')
			],
			featured: true
		},
		{
			tier: 'chain',
			name: m('Chain'),
			priceMonthly: 1500,
			perBranch: true,
			description: m('Multiple locations under one account.'),
			label: m('For multi-location businesses'),
			features: [
				m('Everything in Studio'),
				m('Multiple locations'),
				m('Role-based staff permissions'),
				m('Priority support')
			]
		}
	];

	/**
	 * A staff member already signed in goes straight to billing with the plan
	 * picked; anyone else registers a business first and lands there after.
	 * @param {string} tier
	 */
	const planHref = (tier) =>
		authStore.isStaff
			? `${resolve('/app/billing')}?plan=${tier}`
			: `${resolve('/register')}?as=business&plan=${tier}`;

	// Plans are for businesses. A signed-in customer reaching this page by URL
	// is sent to the marketplace instead. Display only: nothing here is secret.
	$effect(() => {
		if (authStore.isCustomer) goto(resolve('/discover'), { replaceState: true });
	});

	const faqs = [
		{
			q: m('How does the marketplace commission work?'),
			a: m(
				'A booking that arrives through the Nuvyra marketplace carries a referral, and a small commission applies to that booking alongside your subscription. Bookings made directly through your own storefront are not affected.'
			)
		},
		{
			q: m('Can I change plans later?'),
			a: m(
				'Yes. Your plan is tied to your business rather than a long-term contract, so you can move up or down as your team and locations change.'
			)
		},
		{
			q: m('Do you take a cut of deposits?'),
			a: m(
				'No. Deposits and payments go to your own payment account. Nuvyra does not hold customer funds.'
			)
		},
		{
			q: m('Is there a setup fee?'),
			a: m(
				'No. Creating your storefront, services and providers is self-serve and included with every plan.'
			)
		}
	];

	/** @type {{ icon: import('$lib/components/ui/Icon.svelte').IconName, title: string, body: string }[]} */
	const included = [
		{ icon: 'calendar', title: m('Bookings'), body: m('Appointments and real-time availability.') },
		{ icon: 'users', title: m('Queue'), body: m('Walk-ins and appointments in one line.') },
		{ icon: 'chat-bubble', title: m('WhatsApp'), body: m('Confirmations and reminders built in.') },
		{
			icon: 'credit-card',
			title: m('Payments'),
			body: m('Deposits through your payment provider.')
		}
	];
</script>

<svelte:head>
	<title>{t('Pricing')} — Nuvyra</title>
	<meta
		name="description"
		content={t(
			"Simple monthly pricing for Nuvyra's booking, queue, payments and business management platform."
		)}
	/>
</svelte:head>

<!-- ========================================================= -->
<!-- HERO -->
<!-- ========================================================= -->

<Section tone="sunken" padding="tight" class="pt-16 sm:pt-24">
	<Container size="xl">
		<div class="mx-auto max-w-4xl text-center">
			<p class="font-label text-xs tracking-[0.04em] text-fg-muted uppercase">
				{t('Simple monthly pricing')}
			</p>

			<h1 class="mt-4 text-display-xl text-fg">
				{t('Choose the plan that fits')}
				{t('your business.')}
			</h1>

			<p class="mx-auto mt-6 max-w-2xl text-body-lg text-fg-muted">
				{t(
					'Every plan includes the core Nuvyra operating system. Start small and expand as your team and locations grow.'
				)}
			</p>

			<div
				class="mt-6 flex flex-wrap items-center justify-center gap-x-5 gap-y-2 text-sm font-medium text-fg-muted"
			>
				<span class="flex items-center gap-1.5">
					<Icon name="check" class="size-3.5 text-emerald-500" />
					{t('Billed monthly in SAR')}
				</span>

				<span class="flex items-center gap-1.5">
					<Icon name="check" class="size-3.5 text-emerald-500" />
					{t('No setup fee')}
				</span>

				<span class="flex items-center gap-1.5">
					<Icon name="check" class="size-3.5 text-emerald-500" />
					{t('No long-term contract')}
				</span>
			</div>

			<p class="mx-auto mt-4 max-w-xl text-sm text-fg-muted">
				{t(
					'Every plan starts with a 7-day free trial, including 10 AI messages. Pay any time during the week to keep going.'
				)}
			</p>
		</div>
	</Container>
</Section>

<!-- ========================================================= -->
<!-- PRICING -->
<!-- ========================================================= -->

<Section tone="sunken" padding="none" class="pt-6 pb-20 sm:pb-28">
	<Container size="xl">
		<!-- Equal footing for every tier: they differ by content, not by elevation. -->
		<div class="grid items-stretch gap-6 lg:grid-cols-3">
			{#each tiers as tier, i (tier.name)}
				<div class="relative flex flex-col rounded-md bg-surface p-6 sm:p-8">
					<!-- Tier header -->
					<div>
						<div class="flex items-start justify-between gap-4">
							<div>
								<p class="font-label text-xs tracking-[0.04em] text-fg-muted uppercase">
									{String(i + 1).padStart(2, '0')}
									{#if tier.featured}
										<span class="text-accent">· {t('Most popular')}</span>
									{/if}
								</p>

								<h2 class="mt-3 text-display-lg text-fg">
									{t(tier.name)}
								</h2>
							</div>

							<div
								class="flex size-10 items-center justify-center rounded-control bg-surface-muted text-fg-muted"
							>
								<Icon
									name={tier.name === 'Solo'
										? 'user'
										: tier.name === 'Studio'
											? 'users'
											: 'building'}
									class="size-5"
								/>
							</div>
						</div>

						<p class="mt-2 text-sm text-fg-muted">
							{t(tier.label)}
						</p>
					</div>

					<!-- Price -->
					<div class="mt-7 border-y border-line-subtle py-6">
						<div class="flex items-end gap-1">
							<span class="text-display-xl text-fg tabular-nums">
								{tier.priceMonthly}
							</span>

							<span class="mb-1.5 text-sm font-medium text-fg-muted"
								>{tier.perBranch ? t('SAR / month per branch') : t('SAR / month')}</span
							>
						</div>

						<p class="mt-2 text-xs text-fg-muted">
							{t(tier.description)}
						</p>
					</div>

					<!-- Features -->
					<div class="flex-1">
						<p class="mt-6 font-label text-xs tracking-[0.04em] text-fg-muted uppercase">
							{t('Includes')}
						</p>

						<ul class="mt-4 space-y-3">
							{#each tier.features as feature (feature)}
								<li class="flex items-start gap-3">
									<Icon name="check" class="mt-0.5 size-4 shrink-0 text-fg" />

									<span class="text-[15px] text-fg-secondary">
										{t(feature)}
									</span>
								</li>
							{/each}
						</ul>
					</div>

					<!-- CTA -->
					<div class="mt-8">
						<Button size="lg" href={planHref(tier.tier)} class="w-full">
							{t('Start with {plan}', { plan: t(tier.name) })}
						</Button>
					</div>
				</div>
			{/each}
		</div>

		<!-- Pricing note -->
		<div class="mx-auto mt-8 flex max-w-3xl items-start gap-3 rounded-card bg-surface p-4">
			<Icon name="info" class="mt-0.5 size-4 text-fg-subtle" />

			<p class="text-xs leading-relaxed text-fg-muted">
				{t(
					'These are illustrative marketing prices. Subscription and billing data is managed separately inside the authenticated product and may change before launch.'
				)}
			</p>
		</div>
	</Container>
</Section>

<!-- ========================================================= -->
<!-- WHAT'S INCLUDED -->
<!-- ========================================================= -->

<Section tone="canvas">
	<Container size="xl">
		<SectionHeading
			align="center"
			eyebrow={t('Every plan')}
			title={t('The Nuvyra foundation stays the same')}
			subtitle={t(
				'Your plan determines scale and access — not whether you get the core operating system.'
			)}
		/>

		<div class="mx-auto mt-12 grid max-w-5xl gap-4 sm:grid-cols-2 lg:grid-cols-4">
			{#each included as item (item.title)}
				<div class="rounded-card bg-surface-sunken p-6">
					<div
						class="flex size-10 items-center justify-center rounded-control bg-accent-soft text-accent"
					>
						<Icon name={item.icon} class="size-5" />
					</div>

					<h3 class="mt-4 text-sm font-semibold text-fg">
						{t(item.title)}
					</h3>

					<p class="mt-1.5 text-sm leading-relaxed text-fg-muted">
						{t(item.body)}
					</p>
				</div>
			{/each}
		</div>
	</Container>
</Section>

<!-- ========================================================= -->
<!-- FAQ -->
<!-- ========================================================= -->

<Section tone="canvas">
	<Container size="md">
		<SectionHeading
			size="feature"
			eyebrow={t('Questions')}
			title={t('Pricing, without the fine print.')}
			subtitle={t('A few answers before you get started.')}
		/>

		<div class="mt-10 border-t border-line">
			{#each faqs as item (item.q)}
				<details class="group border-b border-line">
					<summary
						class="flex min-h-14 cursor-pointer list-none items-center justify-between gap-5 py-4 text-base text-fg focus-ring marker:content-none [&::-webkit-details-marker]:hidden"
					>
						<span>{t(item.q)}</span>

						<Icon
							name="chevron-down"
							class="size-4 shrink-0 text-fg-muted transition-transform duration-200 group-open:rotate-180"
						/>
					</summary>

					<div class="pb-5">
						<p class="max-w-2xl text-[15px] leading-relaxed text-fg-muted">
							{t(item.a)}
						</p>
					</div>
				</details>
			{/each}
		</div>
	</Container>
</Section>
