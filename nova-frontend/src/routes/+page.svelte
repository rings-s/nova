<script>
	import { t, m } from '$lib/i18n/index.svelte.js';
	/**
	 * The public landing page. It speaks to both audiences Nuvyra serves — salons
	 * and spas that run their day on it, and customers who book through the
	 * marketplace — and sends each to their next step. Signed-in staff get a
	 * shortcut to /app; the dashboard itself lives only there.
	 *
	 * The story follows the design brief's page flow: a short promise beside
	 * an oversized product stage → what it works with → who it is for →
	 * alternating capability chapters → the smaller capabilities → proof →
	 * how to start → one night-band invitation. There is no testimony
	 * chapter: it returns when there is a real customer to quote.
	 */
	import { resolve } from '$app/paths';
	import { authStore } from '$lib/stores/auth.svelte.js';

	import Button from '$lib/components/ui/Button.svelte';
	import Icon from '$lib/components/ui/Icon.svelte';
	import Container from '$lib/components/marketing/Container.svelte';
	import Section from '$lib/components/marketing/Section.svelte';
	import SectionHeading from '$lib/components/marketing/SectionHeading.svelte';
	import ArrowLink from '$lib/components/marketing/ArrowLink.svelte';
	import EmailStart from '$lib/components/marketing/EmailStart.svelte';
	import ProductStage from '$lib/components/marketing/ProductStage.svelte';
	import CapabilityRow from '$lib/components/marketing/CapabilityRow.svelte';
	import Exhibit from '$lib/components/marketing/Exhibit.svelte';

	/** @typedef {import('$lib/components/ui/Icon.svelte').IconName} IconName */

	// Split for the word-by-word reveal; Arabic splits on its spaces the same way.
	let titleWords = $derived(t('Beauty and wellness,').split(' '));

	/** @type {{ icon: IconName, label: string }[]} */
	const trust = [
		{ icon: 'credit-card', label: m('Mada & Apple Pay') },
		{ icon: 'chat-bubble', label: m('WhatsApp messaging') },
		{ icon: 'shield-check', label: m('PDPL-aware consent') },
		{ icon: 'globe', label: m('Arabic & English') }
	];

	/** @type {{ eyebrow: string, icon: IconName, title: string, points: string[], cta: string, href: '/register'|'/discover' }[]} */
	const audiences = [
		{
			eyebrow: m('For salons, spas & clinics'),
			icon: 'building',
			title: m('Run the whole day from one screen'),
			points: [
				m('Calendar, walk-in queue and day sheet together'),
				m('Deposits and payouts without spreadsheets'),
				m('Roles and permissions for every team member')
			],
			cta: m('Start free trial'),
			href: '/register'
		},
		{
			eyebrow: m('For customers'),
			icon: 'sparkles',
			title: m('Book a real slot in seconds'),
			points: [
				m('Live availability — no call-backs'),
				m('Confirmation and reminders on WhatsApp'),
				m('Pay a deposit with Mada or Apple Pay')
			],
			cta: m('Book a treatment'),
			href: '/discover'
		}
	];

	/** @type {{ icon: IconName, title: string, body: string }[]} */
	const tiles = [
		{
			icon: 'chat-bubble',
			title: m('WhatsApp, built in'),
			body: m('Confirmations, reminders and receipts arrive where customers already are.')
		},
		{
			icon: 'globe',
			title: m('Arabic and English'),
			body: m('Every service, branch and message is bilingual from the first record.')
		},
		{
			icon: 'chart-bar',
			title: m('Numbers you can act on'),
			body: m('Revenue, utilization, retention and busiest hours — per branch, per provider.')
		}
	];

	/** Proof from the product's own terms (docs/11), not claims about customers. */
	const proof = [
		{
			label: m('Free trial'),
			figure: m('7 days'),
			body: m('Every plan starts with a full week, the AI assistant included.')
		},
		{
			label: m('Languages'),
			figure: m('2'),
			body: m('Arabic and English on every service, branch and message.')
		},
		{
			label: m('Plans from'),
			figure: m('SAR 700'),
			body: m('A month for one branch on Solo. Pay yearly and two months are free.')
		}
	];

	/** @type {{ title: string, body: string }[]} */
	const steps = [
		{
			title: m('Set up your storefront'),
			body: m(
				'Add your branches, bilingual service menu and team. It takes minutes, not a project.'
			)
		},
		{
			title: m('Open your calendar and queue'),
			body: m('Customers book held slots online or join the walk-in line from their phone.')
		},
		{
			title: m('Run the day from one screen'),
			body: m(
				'Check in, start service, complete and get paid — with every customer kept in the loop.'
			)
		}
	];

	const slots = [
		{ time: '10:00', state: 'taken' },
		{ time: '10:30', state: 'held' },
		{ time: '11:00', state: 'open' },
		{ time: '11:30', state: 'open' },
		{ time: '12:00', state: 'taken' },
		{ time: '12:30', state: 'open' }
	];

	const queue = [
		{ ticket: 'A-13', minutes: 5 },
		{ ticket: 'A-14', minutes: 15 },
		{ ticket: 'A-15', minutes: 25 }
	];
</script>

<svelte:head>
	<title
		>{t(
			'Nuvyra — Bookings, queues and payments for GCC salons, spas, massage centres and beauty clinics'
		)}</title
	>
</svelte:head>

<!-- First screen: a short promise at the start, an oversized product stage at the end. -->
<section class="hero relative isolate overflow-hidden">
	<Container
		size="xl"
		class="grid items-center gap-6 pt-14 sm:pt-20 lg:min-h-[52.5rem] lg:grid-cols-[minmax(0,0.9fr)_minmax(0,1.1fr)] lg:gap-10 lg:pt-0"
	>
		<!-- Stacked on a tablet (md to lg), the promise centers above the stage; from lg it sits beside it. -->
		<div class="relative z-10 md:text-center lg:py-24 lg:text-start">
			<p
				class="hero-rise mb-6 max-w-sm font-label text-xs tracking-[0.04em] text-fg-muted uppercase md:mx-auto lg:mx-0"
				style:--d="0ms"
			>
				{t('Built for salons, spas, massage and beauty clinics in the GCC')}
			</p>
			<!-- Each word rises out of its own mask. -->
			<h1 class="max-w-[12ch] text-display-2xl text-fg md:mx-auto lg:mx-0">
				{#each titleWords as word, i (i)}
					<span class="word"><span class="word-in" style:--d="{120 + i * 85}ms">{word}</span></span>
					<!-- A real space, so the heading reads as words: Svelte trims the template's. -->
					<!-- eslint-disable-next-line svelte/no-useless-mustaches -->
					{' '}
				{/each}
				<span class="word"
					><span class="word-in" style:--d="{180 + titleWords.length * 85}ms"
						>{t('beautifully run.')}</span
					></span
				>
			</h1>
			<p
				class="hero-rise mt-6 max-w-md text-body-lg font-medium text-fg-muted md:mx-auto lg:mx-0"
				style:--d="620ms"
			>
				{t('Bookings, walk-ins and payments in one place, in Arabic and English.')}
			</p>
			<div class="hero-rise mt-8 md:flex md:justify-center lg:block" style:--d="740ms">
				{#if authStore.isAuthenticated && authStore.isStaff}
					<Button size="lg" href={resolve('/app')}>{t('Go to dashboard')}</Button>
				{:else}
					<EmailStart />
				{/if}
			</div>
			<div
				class="hero-rise mt-6 flex flex-wrap items-center gap-x-6 gap-y-3 md:justify-center lg:justify-start"
				style:--d="860ms"
			>
				<ArrowLink href={resolve('/discover')}>{t('Book a treatment')}</ArrowLink>
				<span class="text-xs text-fg-muted">
					{t('7-day free trial · No card required · Cancel anytime')}
				</span>
			</div>
		</div>

		<ProductStage />
	</Container>
</section>

<!-- Trust: low-contrast and monochrome, validating rather than competing. -->
<section class="relative z-10 border-y border-line bg-canvas">
	<Container
		size="xl"
		class="flex flex-col items-center gap-5 py-8 sm:flex-row sm:justify-between sm:gap-8"
	>
		<p class="font-label text-xs tracking-[0.04em] text-fg-muted uppercase">{t('Works with')}</p>
		<ul class="flex flex-wrap items-center justify-center gap-x-10 gap-y-3">
			{#each trust as item (item.label)}
				<li
					class="inline-flex items-center gap-2 text-[15px] font-medium tracking-[-0.02em] text-fg-subtle"
				>
					<Icon name={item.icon} class="size-4" />
					{t(item.label)}
				</li>
			{/each}
		</ul>
	</Container>
</section>

<!-- Reader fit: two audiences, one pale chapter. -->
<Section tone="sunken">
	<Container size="xl">
		<SectionHeading
			align="center"
			eyebrow={t('One platform, two sides')}
			title={t('Built for the business and the people it serves')}
		/>
		<div class="mt-12 grid gap-6 lg:grid-cols-2">
			{#each audiences as side (side.eyebrow)}
				<div class="flex flex-col rounded-card bg-surface p-8 sm:p-10">
					<span
						class="flex size-10 items-center justify-center rounded-control bg-accent-soft text-accent"
					>
						<Icon name={side.icon} class="size-5" />
					</span>
					<p class="mt-8 font-label text-xs tracking-[0.04em] text-fg-muted uppercase">
						{t(side.eyebrow)}
					</p>
					<h3 class="mt-3 text-display-md text-fg">{t(side.title)}</h3>
					<ul class="mt-6 flex flex-1 flex-col gap-3">
						{#each side.points as point (point)}
							<li class="flex items-start gap-3 text-fg-muted">
								<Icon name="check" class="mt-1 size-4 shrink-0 text-fg" />
								{t(point)}
							</li>
						{/each}
					</ul>
					<div class="mt-8">
						<ArrowLink
							href={side.href === '/register'
								? `${resolve('/register')}?as=business`
								: resolve(side.href)}
						>
							{t(side.cta)}
						</ArrowLink>
					</div>
				</div>
			{/each}
		</div>
	</Container>
</Section>

<!-- Capability chapters: one job and its visible result per row, alternating sides. -->
<Section>
	<Container size="lg" class="flex flex-col gap-20 sm:gap-28">
		<CapabilityRow label={t('Calendar')} title={t('Bookings that never collide')}>
			{#snippet exhibit()}
				<Exhibit>
					<div class="w-full max-w-[19rem] rounded-card bg-surface p-4 shadow-raised">
						<div class="flex items-baseline justify-between gap-3">
							<p class="text-sm font-medium text-fg">{t('Thursday')}</p>
							<p class="text-xs text-fg-muted">{t('Olaya branch')}</p>
						</div>
						<div class="mt-3 grid grid-cols-3 gap-2">
							{#each slots as slot (slot.time)}
								<span
									class={[
										'flex h-9 items-center justify-center rounded-inset text-xs font-medium tabular-nums',
										slot.state === 'taken'
											? 'bg-surface-muted text-fg-subtle line-through'
											: slot.state === 'held'
												? 'bg-brand-600 text-white'
												: 'border border-line text-fg'
									].join(' ')}
								>
									{slot.time}
								</span>
							{/each}
						</div>
					</div>
					<div
						class="absolute end-[6%] bottom-[10%] flex items-center gap-2 rounded-control bg-surface px-3 py-2 shadow-raised"
					>
						<Icon name="clock" class="size-4 text-accent" />
						<span class="text-xs font-medium text-fg">{t('Held while you pay')}</span>
					</div>
				</Exhibit>
			{/snippet}
			<p>
				{t(
					'Availability is calculated per provider, service and branch, and a slot is held the moment checkout starts.'
				)}
			</p>
			{#snippet link()}
				<ArrowLink href={resolve('/features')}>{t('Explore bookings')}</ArrowLink>
			{/snippet}
		</CapabilityRow>

		<CapabilityRow flip label={t('Walk-in queue')} title={t('One line for walk-ins')}>
			{#snippet exhibit()}
				<Exhibit>
					<div class="w-full max-w-[17rem] rounded-card bg-surface p-5 shadow-raised">
						<p class="text-xs text-fg-muted">{t('Now serving')}</p>
						<p
							class="mt-1 text-[2.5rem] leading-none font-medium tracking-[-0.03em] text-fg tabular-nums"
						>
							A-12
						</p>
						<ul class="mt-4 divide-y divide-line-subtle border-t border-line-subtle">
							{#each queue as row (row.ticket)}
								<li class="flex items-center justify-between py-2 text-xs">
									<span class="font-medium text-fg tabular-nums">{row.ticket}</span>
									<span class="text-fg-muted">{t('~{minutes} min', { minutes: row.minutes })}</span>
								</li>
							{/each}
						</ul>
					</div>
					<div
						class="absolute start-[8%] top-[12%] rounded-inset bg-ink px-3 py-2 text-xs font-medium text-reverse shadow-raised dark:bg-reverse dark:text-ink"
					>
						{t('Call next')}
					</div>
				</Exhibit>
			{/snippet}
			<p>{t('Tickets, live positions and one-click call-next, side by side with appointments.')}</p>
			{#snippet link()}
				<ArrowLink href={resolve('/features')}>{t('Explore the queue')}</ArrowLink>
			{/snippet}
		</CapabilityRow>

		<CapabilityRow label={t('Payments')} title={t('Deposits that stop no-shows')}>
			{#snippet exhibit()}
				<Exhibit>
					<div class="w-full max-w-[18rem] rounded-card bg-surface p-5 shadow-raised">
						<div class="flex items-center justify-between">
							<p class="text-sm font-medium text-fg">{t('Deposit')}</p>
							<span
								class="rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-300"
							>
								{t('Paid')}
							</span>
						</div>
						<p
							class="mt-3 text-[2rem] leading-none font-medium tracking-[-0.03em] text-fg tabular-nums"
						>
							{t('SAR {amount}', { amount: '50.00' })}
						</p>
						<p class="mt-2 text-xs text-fg-muted">{t('mada · Signature facial')}</p>
					</div>
					<div
						class="absolute end-[6%] bottom-[9%] max-w-[13rem] rounded-card rounded-ee-sm bg-surface px-3 py-2 shadow-raised"
					>
						<p class="text-[11px] text-fg-muted">WhatsApp</p>
						<p class="text-xs text-fg">{t('Your booking is confirmed. See you Thursday!')}</p>
					</div>
				</Exhibit>
			{/snippet}
			<p>{t('Take a Mada or Apple Pay deposit before a booking is confirmed.')}</p>
			{#snippet link()}
				{#if authStore.isCustomer}
					<ArrowLink href={resolve('/discover')}>{t('Book a treatment')}</ArrowLink>
				{:else}
					<ArrowLink href={resolve('/pricing')}>{t('See pricing')}</ArrowLink>
				{/if}
			{/snippet}
		</CapabilityRow>
	</Container>
</Section>

<!-- The smaller capabilities: white tiles on the pale band, one capability each. -->
<Section tone="sunken">
	<Container size="xl">
		<div class="flex flex-wrap items-end justify-between gap-6">
			<SectionHeading
				eyebrow={t("What's inside")}
				title={t('The tools a front desk actually uses')}
				subtitle={t('Each piece works on its own, and better together.')}
			/>
			<ArrowLink href={resolve('/features')}>{t('All features')}</ArrowLink>
		</div>
		<div class="mt-12 grid gap-4 md:grid-cols-3">
			{#each tiles as tile (tile.title)}
				<div class="rounded-card bg-surface p-8">
					<Icon name={tile.icon} class="size-5 text-accent" />
					<h3 class="mt-10 text-display-md text-fg">{t(tile.title)}</h3>
					<p class="mt-2 text-fg-muted">{t(tile.body)}</p>
				</div>
			{/each}
		</div>
	</Container>
</Section>

<!-- Proof as typography: label, orange figure, explanation. No cards. -->
<Section>
	<Container size="lg">
		<dl class="grid gap-12 md:grid-cols-3">
			{#each proof as item (item.label)}
				<div>
					<dt class="text-display-md text-fg">{t(item.label)}</dt>
					<dd class="mt-2 text-display-xl tracking-[-0.03em] text-accent tabular-nums">
						{t(item.figure)}
					</dd>
					<dd class="mt-4 text-fg-muted">{t(item.body)}</dd>
				</div>
			{/each}
		</dl>
		{#if !authStore.isCustomer}
			<p class="mt-12 text-center text-sm text-fg-muted">
				<a
					href={resolve('/pricing')}
					class="underline decoration-line-strong underline-offset-4 hover:text-fg"
				>
					{t('See what each plan includes')}
				</a>
			</p>
		{/if}
	</Container>
</Section>

<!-- How it works: a pale timeline. -->
<Section tone="sunken">
	<Container size="xl">
		<SectionHeading align="center" eyebrow={t('How it works')} title={t('Live in an afternoon')} />
		<ol class="mt-12 grid gap-4 md:grid-cols-3">
			{#each steps as item, index (item.title)}
				<li class="rounded-card bg-surface p-8">
					<span class="font-label text-sm text-accent tabular-nums">0{index + 1}</span>
					<h3 class="mt-8 text-display-md text-fg">{t(item.title)}</h3>
					<p class="mt-2 text-fg-muted">{t(item.body)}</p>
				</li>
			{/each}
		</ol>
	</Container>
</Section>

<!-- The night band: a decisive change of tone and one invitation. -->
<Section tone="dark" padding="band">
	<Container size="md" class="text-center">
		<h2 class="text-display-xl tracking-[-0.03em] text-reverse">
			{t('Your next customer is already looking.')}
		</h2>
		<p class="mx-auto mt-6 max-w-xl text-body-lg text-silver">
			{t('Give them a faster way to find you, book and stay connected.')}
		</p>
		<div class="mt-8 flex justify-center">
			<Button size="lg" href={`${resolve('/register')}?as=business`}>{t('Start free trial')}</Button
			>
		</div>
	</Container>
</Section>

<style>
	/* The pale scene behind the stage: cool gray falling to white at the trust strip. */
	.hero {
		background: linear-gradient(
			180deg,
			var(--nv-surface-sunken) 0%,
			var(--nv-surface-sunken) 55%,
			var(--nv-canvas) 100%
		);
	}

	/* Each word sits in a mask and rises into it. */
	.word {
		display: inline-block;
		overflow: hidden;
		/* Room for descenders inside the mask, given back to the line. */
		padding-block-end: 0.14em;
		margin-block-end: -0.14em;
		vertical-align: bottom;
	}
	.word-in {
		display: inline-block;
		animation: word-rise 1s var(--ease-out-premium) var(--d, 0ms) both;
	}
	@keyframes word-rise {
		from {
			opacity: 0;
			transform: translateY(105%);
		}
	}

	.hero-rise {
		animation: rise 0.9s var(--ease-out-premium) var(--d, 0ms) both;
	}
	@keyframes rise {
		from {
			opacity: 0;
			transform: translateY(14px);
		}
	}
</style>
