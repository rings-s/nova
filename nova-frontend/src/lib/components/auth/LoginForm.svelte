<script>
	import { t } from '$lib/i18n/index.svelte.js';
	import { resolve } from '$app/paths';
	import Input from '../ui/Input.svelte';
	import Button from '../ui/Button.svelte';
	import Alert from '../ui/Alert.svelte';
	import { authStore } from '../../stores/auth.svelte.js';
	import { errorMessage } from '../../utils/errors.js';

	/** @type {{ onsuccess?: () => void }} */
	let { onsuccess } = $props();

	let email = $state('');
	let password = $state('');
	let error = $state(/** @type {string|null} */ (null));
	let loading = $state(false);

	// Two-factor sign-in (ADR-0024): set once the password was right.
	let mfaToken = $state(/** @type {string|null} */ (null));
	let code = $state('');
	let useRecovery = $state(false);

	/** @param {SubmitEvent} event */
	async function handleSubmit(event) {
		event.preventDefault();
		error = null;
		loading = true;
		try {
			const challenge = await authStore.login({ email, password });
			if (challenge) {
				mfaToken = challenge.mfaToken;
				password = '';
				return;
			}
			onsuccess?.();
		} catch (err) {
			// The backend answers every login refusal — bad password, or a
			// locked account — with the same `invalid_credentials` message, on
			// purpose (CLAUDE.md, "Login"): it must not tell an attacker which.
			error = errorMessage(err);
		} finally {
			loading = false;
		}
	}

	/** @param {SubmitEvent} event */
	async function handleCode(event) {
		event.preventDefault();
		if (!mfaToken) return;
		error = null;
		loading = true;
		try {
			await authStore.completeTotpLogin({
				mfaToken,
				code: useRecovery ? null : code,
				recoveryCode: useRecovery ? code : null
			});
			onsuccess?.();
		} catch (err) {
			error = errorMessage(err);
			code = '';
		} finally {
			loading = false;
		}
	}

	function startOver() {
		mfaToken = null;
		code = '';
		useRecovery = false;
		error = null;
	}
</script>

{#if mfaToken}
	<form class="flex flex-col gap-4" onsubmit={handleCode}>
		<p class="text-sm leading-6 text-fg-muted">
			{useRecovery
				? t('Enter one of the recovery codes you saved when you turned on two-factor sign-in.')
				: t('Enter the 6-digit code from your authenticator app.')}
		</p>
		{#if error}
			<Alert tone="error">{error}</Alert>
		{/if}
		{#if useRecovery}
			<Input
				label={t('Recovery code')}
				required
				autocomplete="off"
				spellcheck="false"
				bind:value={code}
			/>
		{:else}
			<Input
				label={t('Authentication code')}
				required
				inputmode="numeric"
				autocomplete="one-time-code"
				pattern="[0-9 ]*"
				maxlength={7}
				bind:value={code}
			/>
		{/if}
		<Button type="submit" {loading} fullWidth>{t('Verify and sign in')}</Button>
		<div class="flex items-center justify-between text-xs font-medium">
			<button
				type="button"
				class="text-accent hover:underline"
				onclick={() => {
					useRecovery = !useRecovery;
					code = '';
					error = null;
				}}
			>
				{useRecovery ? t('Use the authenticator app') : t('Use a recovery code')}
			</button>
			<button type="button" class="text-fg-muted hover:underline" onclick={startOver}>
				{t('Start over')}
			</button>
		</div>
	</form>
{:else}
	<form class="flex flex-col gap-4" onsubmit={handleSubmit}>
		{#if error}
			<Alert tone="error">{error}</Alert>
		{/if}
		<Input type="email" label={t('Email')} required autocomplete="email" bind:value={email} />
		<Input
			type="password"
			label={t('Password')}
			required
			autocomplete="current-password"
			bind:value={password}
		/>
		<a
			href={resolve('/forgot-password')}
			class="-mt-2 self-end text-xs font-medium text-accent hover:underline"
		>
			{t('Forgot password?')}
		</a>
		<Button type="submit" {loading} fullWidth>{t('Sign in')}</Button>
	</form>
{/if}
