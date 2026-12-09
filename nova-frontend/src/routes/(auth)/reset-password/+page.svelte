<script>
	import { i18n, t } from '$lib/i18n/index.svelte.js';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import { resetPassword } from '$lib/api/auth.js';
	import { errorMessage } from '$lib/utils/errors.js';
	import Logo from '$lib/components/layout/Logo.svelte';
	import Input from '$lib/components/ui/Input.svelte';
	import Button from '$lib/components/ui/Button.svelte';
	import Alert from '$lib/components/ui/Alert.svelte';

	const MIN_LENGTH = 12;

	// Read once: the token is a credential, so it is not kept in the address bar.
	const token = page.url.searchParams.get('token') ?? '';

	let password = $state('');
	let confirm = $state('');
	let loading = $state(false);
	let done = $state(false);
	let error = $state(/** @type {string|null} */ (null));

	$effect(() => {
		if (token && typeof window !== 'undefined') {
			window.history.replaceState(window.history.state, '', page.url.pathname);
		}
	});

	/** @param {SubmitEvent} event */
	async function handleSubmit(event) {
		event.preventDefault();
		error = null;
		if (password !== confirm) {
			error = t("The two passwords don't match.");
			return;
		}
		loading = true;
		try {
			await resetPassword({ token, password, locale: i18n.locale });
			done = true;
		} catch (err) {
			error = errorMessage(err);
		} finally {
			loading = false;
		}
	}
</script>

<svelte:head>
	<title>{t('Choose a new password')} — Nuvyra</title>
</svelte:head>

<div class="animate-scale-in rounded-panel border border-line bg-surface p-7 shadow-overlay sm:p-9">
	<Logo />

	<div class="mt-8">
		<h1 class="text-display-md text-fg">{t('Choose a new password')}</h1>
	</div>

	<div class="mt-7">
		{#if done}
			<Alert tone="success">
				{t('Your password was changed and every device was signed out. Sign in with the new one.')}
			</Alert>
			<div class="mt-5">
				<Button href={resolve('/login')} fullWidth>{t('Sign in')}</Button>
			</div>
		{:else if !token}
			<Alert tone="error">
				{t('This reset link is incomplete. Ask for a new one.')}
			</Alert>
		{:else}
			<form class="flex flex-col gap-4" onsubmit={handleSubmit}>
				{#if error}
					<Alert tone="error">{error}</Alert>
				{/if}
				<Input
					type="password"
					label={t('New password')}
					required
					minlength={MIN_LENGTH}
					autocomplete="new-password"
					hint={t('At least 12 characters.')}
					bind:value={password}
				/>
				<Input
					type="password"
					label={t('Confirm new password')}
					required
					minlength={MIN_LENGTH}
					autocomplete="new-password"
					bind:value={confirm}
				/>
				<Button type="submit" {loading} fullWidth>{t('Set new password')}</Button>
			</form>
		{/if}
	</div>

	<div class="mt-8 border-t border-line-subtle pt-6 text-center">
		<a href={resolve('/forgot-password')} class="text-sm font-semibold text-accent hover:underline">
			{t('Ask for a new link')}
		</a>
	</div>
</div>
