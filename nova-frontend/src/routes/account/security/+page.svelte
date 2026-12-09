<script>
	/**
	 * Two-factor sign-in (TOTP, ADR-0024), for any account. Owners and managers
	 * are sent here by the dashboard until they turn it on.
	 */
	import { t, tp } from '$lib/i18n/index.svelte.js';
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import {
		disableTotp,
		enableTotp,
		regenerateRecoveryCodes,
		setupTotp,
		totpStatus
	} from '$lib/api/auth.js';
	import { authStore } from '$lib/stores/auth.svelte.js';
	import { toastStore } from '$lib/stores/toast.svelte.js';
	import { errorMessage } from '$lib/utils/errors.js';
	import { safeNext } from '$lib/utils/landing.js';
	import Container from '$lib/components/marketing/Container.svelte';
	import PageHeader from '$lib/components/ui/PageHeader.svelte';
	import Card from '$lib/components/ui/Card.svelte';
	import Input from '$lib/components/ui/Input.svelte';
	import Button from '$lib/components/ui/Button.svelte';
	import Alert from '$lib/components/ui/Alert.svelte';
	import Badge from '$lib/components/ui/Badge.svelte';
	import Skeleton from '$lib/components/ui/Skeleton.svelte';
	import TicketQr from '$lib/components/ticket/TicketQr.svelte';

	const next = safeNext(page.url.searchParams.get('next'));

	/** @type {import('$lib/api/auth.js').TotpStatus | null} */
	let status = $state(null);
	let loadError = $state(/** @type {string|null} */ (null));

	/** @type {{ secret: string, otpauth_uri: string } | null} */
	let setup = $state(null);
	/** Shown once, right after enabling or regenerating. */
	let recoveryCodes = $state(/** @type {string[]} */ ([]));

	let code = $state('');
	let password = $state('');
	let disabling = $state(false);
	let regenerating = $state(false);
	let busy = $state(false);
	let error = $state(/** @type {string|null} */ (null));

	$effect(() => {
		if (!authStore.isAuthenticated) {
			// eslint-disable-next-line svelte/no-navigation-without-resolve
			goto(`${resolve('/login')}?next=${encodeURIComponent(page.url.pathname + page.url.search)}`, {
				replaceState: true
			});
			return;
		}
		load();
	});

	async function load() {
		try {
			status = await totpStatus();
		} catch (err) {
			loadError = errorMessage(err);
		}
	}

	/** @param {() => Promise<void>} action */
	async function run(action) {
		error = null;
		busy = true;
		try {
			await action();
		} catch (err) {
			error = errorMessage(err);
		} finally {
			busy = false;
		}
	}

	const begin = () =>
		run(async () => {
			setup = await setupTotp();
			code = '';
		});

	/** @param {SubmitEvent} event */
	function confirm(event) {
		event.preventDefault();
		return run(async () => {
			const result = await enableTotp(code);
			// Turning it on revoked every earlier token, this tab's included.
			authStore.adoptTokens(result.tokens);
			recoveryCodes = result.recovery_codes;
			setup = null;
			code = '';
			await load();
			toastStore.success(t('Two-factor sign-in is on.'));
		});
	}

	/** @param {SubmitEvent} event */
	function regenerate(event) {
		event.preventDefault();
		return run(async () => {
			recoveryCodes = (await regenerateRecoveryCodes(code)).recovery_codes;
			regenerating = false;
			code = '';
			await load();
		});
	}

	/** @param {SubmitEvent} event */
	function turnOff(event) {
		event.preventDefault();
		const typed = code.trim();
		// Six digits is an app code; anything else is taken as a recovery code.
		const isAppCode = /^\d{3}\s?\d{3}$/.test(typed);
		return run(async () => {
			await disableTotp({
				password,
				code: isAppCode ? typed : null,
				recoveryCode: isAppCode ? null : typed
			});
			disabling = false;
			code = '';
			password = '';
			recoveryCodes = [];
			await load();
			toastStore.info(t('Two-factor sign-in is off.'));
		});
	}

	async function copyCodes() {
		await navigator.clipboard.writeText(recoveryCodes.join('\n'));
		toastStore.success(t('Recovery codes copied.'));
	}

	function downloadCodes() {
		const blob = new Blob([recoveryCodes.join('\n') + '\n'], { type: 'text/plain' });
		const link = document.createElement('a');
		link.href = URL.createObjectURL(blob);
		link.download = 'nuvyra-recovery-codes.txt';
		link.click();
		URL.revokeObjectURL(link.href);
	}

	function finish() {
		recoveryCodes = [];
		// `next` is a same-site path (see `safeNext`).
		// eslint-disable-next-line svelte/no-navigation-without-resolve
		if (next) goto(next, { replaceState: true });
	}
</script>

<svelte:head>
	<title>{t('Sign-in security')} — Nuvyra</title>
</svelte:head>

<Container size="md" class="py-10 sm:py-14">
	<PageHeader
		eyebrow={t('Account')}
		title={t('Sign-in security')}
		subtitle={t('Protect your account with a code from an authenticator app.')}
	/>

	<div class="mt-8 space-y-6">
		{#if loadError}
			<Alert tone="error">{loadError}</Alert>
		{:else if !status}
			<Skeleton class="h-40 w-full rounded-card" />
		{:else}
			{#if status.required && !status.enabled}
				<Alert tone="warning">
					{t(
						'Owners and managers must turn on two-factor sign-in before using the dashboard. It takes about a minute.'
					)}
				</Alert>
			{/if}

			{#if recoveryCodes.length}
				<Card padding="lg">
					<h2 class="text-lg font-medium text-fg">{t('Save your recovery codes')}</h2>
					<p class="mt-1 text-sm leading-6 text-fg-muted">
						{t(
							"Each code signs you in once if you lose your phone. They won't be shown again, so keep them somewhere safe."
						)}
					</p>
					<ul
						class="mt-4 grid grid-cols-2 gap-2 rounded-inset bg-surface-sunken p-4 font-label text-sm text-fg"
						dir="ltr"
					>
						{#each recoveryCodes as recovery (recovery)}
							<li>{recovery}</li>
						{/each}
					</ul>
					<div class="mt-4 flex flex-wrap gap-2">
						<Button variant="secondary" size="sm" onclick={copyCodes}>{t('Copy')}</Button>
						<Button variant="secondary" size="sm" onclick={downloadCodes}>{t('Download')}</Button>
						<Button size="sm" onclick={finish}>
							{next ? t("I've saved them, continue") : t("I've saved them")}
						</Button>
					</div>
				</Card>
			{/if}

			<Card padding="lg">
				<div class="flex items-start justify-between gap-4">
					<div>
						<h2 class="text-lg font-medium text-fg">{t('Two-factor sign-in')}</h2>
						<p class="mt-1 text-sm leading-6 text-fg-muted">
							{t('After your password, Nuvyra asks for a 6-digit code from your phone.')}
						</p>
					</div>
					<Badge tone={status.enabled ? 'success' : 'neutral'} size="sm">
						{status.enabled ? t('On') : t('Off')}
					</Badge>
				</div>

				{#if error}
					<div class="mt-4"><Alert tone="error">{error}</Alert></div>
				{/if}

				{#if !status.enabled}
					{#if setup}
						<div class="mt-6 grid gap-6 sm:grid-cols-[auto_1fr] sm:items-start">
							<TicketQr
								payload={setup.otpauth_uri}
								label={t('QR code for your authenticator app')}
								class="size-48"
							/>
							<div class="space-y-4">
								<ol class="list-decimal space-y-1 ps-5 text-sm leading-6 text-fg-muted">
									<li>
										{t(
											'Open an authenticator app (Google Authenticator, Microsoft Authenticator, 1Password…).'
										)}
									</li>
									<li>{t('Scan the QR code, or type in the key below.')}</li>
									<li>{t('Enter the 6-digit code the app shows.')}</li>
								</ol>
								<p class="font-label text-xs break-all text-fg-subtle" dir="ltr">
									{setup.secret}
								</p>
								<form class="flex flex-col gap-3" onsubmit={confirm}>
									<Input
										label={t('Authentication code')}
										required
										inputmode="numeric"
										autocomplete="one-time-code"
										maxlength={7}
										bind:value={code}
									/>
									<Button type="submit" loading={busy}>{t('Turn on')}</Button>
								</form>
							</div>
						</div>
					{:else}
						<div class="mt-6">
							<Button onclick={begin} loading={busy}>{t('Set up two-factor sign-in')}</Button>
						</div>
					{/if}
				{:else}
					<p class="mt-4 text-sm text-fg-muted">
						{tp(
							status.recovery_codes_left,
							'{count} recovery code left.',
							'{count} recovery codes left.',
							{ count: status.recovery_codes_left }
						)}
					</p>

					{#if regenerating}
						<form class="mt-4 flex flex-col gap-3" onsubmit={regenerate}>
							<Input
								label={t('Authentication code')}
								required
								inputmode="numeric"
								autocomplete="one-time-code"
								maxlength={7}
								bind:value={code}
							/>
							<div class="flex gap-2">
								<Button type="submit" loading={busy}>{t('Make new codes')}</Button>
								<Button variant="ghost" onclick={() => (regenerating = false)}>
									{t('Cancel')}
								</Button>
							</div>
						</form>
					{:else if disabling}
						<form class="mt-4 flex flex-col gap-3" onsubmit={turnOff}>
							<Input
								type="password"
								label={t('Password')}
								required
								autocomplete="current-password"
								bind:value={password}
							/>
							<Input
								label={t('Authentication code or recovery code')}
								required
								autocomplete="one-time-code"
								bind:value={code}
							/>
							{#if status.required}
								<Alert tone="warning">
									{t("You won't be able to use the dashboard until you turn it on again.")}
								</Alert>
							{/if}
							<div class="flex gap-2">
								<Button type="submit" variant="danger" loading={busy}>{t('Turn off')}</Button>
								<Button variant="ghost" onclick={() => (disabling = false)}>{t('Cancel')}</Button>
							</div>
						</form>
					{:else}
						<div class="mt-4 flex flex-wrap gap-2">
							<Button
								variant="secondary"
								size="sm"
								onclick={() => {
									regenerating = true;
									code = '';
								}}
							>
								{t('New recovery codes')}
							</Button>
							<Button
								variant="danger-ghost"
								size="sm"
								onclick={() => {
									disabling = true;
									code = '';
								}}
							>
								{t('Turn off')}
							</Button>
						</div>
					{/if}
				{/if}
			</Card>
		{/if}
	</div>
</Container>
