<script>
	import { i18n, t } from '$lib/i18n/index.svelte.js';
	import { resolve } from '$app/paths';
	import { forgotPassword } from '$lib/api/auth.js';
	import { errorMessage } from '$lib/utils/errors.js';
	import Logo from '$lib/components/layout/Logo.svelte';
	import Input from '$lib/components/ui/Input.svelte';
	import Button from '$lib/components/ui/Button.svelte';
	import Alert from '$lib/components/ui/Alert.svelte';

	let email = $state('');
	let loading = $state(false);
	let sent = $state(false);
	let error = $state(/** @type {string|null} */ (null));

	/** @param {SubmitEvent} event */
	async function handleSubmit(event) {
		event.preventDefault();
		error = null;
		loading = true;
		try {
			await forgotPassword({ email, locale: i18n.locale });
			sent = true;
		} catch (err) {
			error = errorMessage(err);
		} finally {
			loading = false;
		}
	}
</script>

<svelte:head>
	<title>{t('Reset your password')} — Nuvyra</title>
</svelte:head>

<div class="animate-scale-in rounded-panel border border-line bg-surface p-7 shadow-overlay sm:p-9">
	<Logo />

	<div class="mt-8">
		<h1 class="text-display-md text-fg">{t('Reset your password')}</h1>
		<p class="mt-2 max-w-sm text-sm leading-6 text-fg-muted">
			{t("Enter your account's email and we'll send you a link to choose a new password.")}
		</p>
	</div>

	<div class="mt-7">
		{#if sent}
			<Alert tone="success">
				{t(
					'If an account uses that address, a reset link is on its way. It works once and expires in 30 minutes.'
				)}
			</Alert>
		{:else}
			<form class="flex flex-col gap-4" onsubmit={handleSubmit}>
				{#if error}
					<Alert tone="error">{error}</Alert>
				{/if}
				<Input type="email" label={t('Email')} required autocomplete="email" bind:value={email} />
				<Button type="submit" {loading} fullWidth>{t('Send reset link')}</Button>
			</form>
		{/if}
	</div>

	<div class="mt-8 border-t border-line-subtle pt-6 text-center">
		<a href={resolve('/login')} class="text-sm font-semibold text-accent hover:underline">
			{t('Back to sign in')}
		</a>
	</div>
</div>
