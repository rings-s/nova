<script>
	import { t } from '$lib/i18n/index.svelte.js';
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';

	/**
	 * Low-friction start: one work-email field and an inset action inside a
	 * single 58 px white shell (the brief's email conversion form). It only
	 * carries the address to the registration form, which asks for the rest;
	 * nothing is sent from here.
	 *
	 * @type {{ action?: string, class?: string }}
	 */
	let { action, class: className = '' } = $props();

	const uid = $props.id();
	let email = $state('');

	/** @param {SubmitEvent} event */
	function submit(event) {
		event.preventDefault();
		const address = email.trim();
		const query = `as=business${address ? `&email=${encodeURIComponent(address)}` : ''}`;
		// eslint-disable-next-line svelte/no-navigation-without-resolve -- resolved, plus a query
		goto(`${resolve('/register')}?${query}`);
	}
</script>

<form
	onsubmit={submit}
	class={[
		'flex h-[3.625rem] w-full max-w-sm items-center gap-1 rounded-card border border-line bg-surface ps-3 shadow-card',
		'transition-[border-color,box-shadow] duration-fast focus-within:border-brand-600 focus-within:ring-4 focus-within:ring-brand-600/12',
		className
	].join(' ')}
>
	<label for="email-start-{uid}" class="sr-only">{t('Work email')}</label>
	<input
		id="email-start-{uid}"
		type="email"
		autocomplete="email"
		bind:value={email}
		placeholder={t('Work email')}
		class="h-full min-w-0 flex-1 border-0 bg-transparent p-0 text-sm font-medium tracking-[-0.02em] text-fg placeholder:font-normal placeholder:text-fg-subtle focus:ring-0 focus:outline-none"
	/>
	<button
		type="submit"
		class="m-2 inline-flex h-10 shrink-0 items-center justify-center rounded-inset border border-brand-600 bg-brand-600 px-4 text-sm font-medium tracking-[-0.02em] text-white transition-colors duration-base hover:bg-brand-400 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[rgb(0_110_245/0.8)] active:bg-brand-500"
	>
		{action ?? t('Start free trial')}
	</button>
</form>
