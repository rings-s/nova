<script>
	import { i18n, t } from '$lib/i18n/index.svelte.js';
	// The form's own stylesheet, scoped by Moyasar to `div#mysr`. Safe to import
	// here: it is CSS, and the library itself is only loaded in the browser.
	import 'moyasar-payment-form/dist/moyasar.css';
	// Nuvyra's look on top of it (tokens, radii, focus ring, dark mode).
	import './moyasar-theme.css';
	import { onMount } from 'svelte';
	import { toastStore } from '$lib/stores/toast.svelte.js';
	import Alert from '$lib/components/ui/Alert.svelte';
	import Icon from '$lib/components/ui/Icon.svelte';
	import Skeleton from '$lib/components/ui/Skeleton.svelte';

	/**
	 * Moyasar's Payment Form (docs.moyasar.com, "Basic Integration"), paying the
	 * invoice the API opened for this payment.
	 *
	 * Every option that matters comes from the server (`PaymentIntent.checkout`):
	 * the invoice id binds the form to that invoice, and Moyasar refuses a
	 * payment whose amount differs from it. Card details go from this form
	 * straight to Moyasar with the publishable key, never through Nuvyra.
	 *
	 * On submit Moyasar runs 3-D Secure as a full-page redirect, then sends the
	 * payer to `callback_url` with its own `id`, `status` and `message` added.
	 * That page asks the API to check the payment with Moyasar (`/sync`); nothing
	 * the redirect says is trusted.
	 *
	 * Cards always; Apple Pay too when the server sends `apple_pay_label`
	 * (`MOYASAR_APPLE_PAY_LABEL`). Apple Pay uses Safari's own `ApplePaySession`,
	 * so no third-party script loads; the form asks Moyasar to validate the
	 * merchant (`validate_merchant_url`, on `api.moyasar.com`, already in the
	 * CSP), and the domain must be verified with Apple through the Moyasar
	 * dashboard (`/.well-known/apple-developer-merchantid-domain-association`).
	 * The button only appears in a browser that supports Apple Pay. An Apple Pay
	 * payment lands on the same invoice, and `/sync` checks it like a card. STC
	 * Pay, Google Pay and Samsung Pay are left off.
	 *
	 * @type {{ config: import('$lib/api/payment.js').PaymentFormConfig }}
	 */
	let { config } = $props();

	/** @type {HTMLDivElement | undefined} */
	let container = $state();
	let ready = $state(false);
	let failed = $state(false);

	onMount(() => {
		let disposed = false;
		(async () => {
			try {
				const { default: Moyasar } = await import('moyasar-payment-form');
				if (disposed || !container) return;
				Moyasar.init({
					element: container,
					publishable_api_key: config.publishable_api_key,
					invoice_id: config.invoice_id,
					amount: config.amount,
					currency: config.currency,
					description: config.description,
					callback_url: config.callback_url,
					language: i18n.locale,
					methods: config.apple_pay_label ? ['applepay', 'creditcard'] : ['creditcard'],
					supported_networks: ['mada', 'visa', 'mastercard'],
					...(config.apple_pay_label
						? {
								apple_pay: {
									country: 'SA',
									label: config.apple_pay_label,
									validate_merchant_url: 'https://api.moyasar.com/v1/applepay/initiate'
								}
							}
						: {}),
					/** @param {unknown} error */
					on_failure: async (error) => {
						// Moyasar's own wording, in the form's language; nothing charged.
						toastStore.error(
							typeof error === 'string' && error
								? error
								: t("The payment didn't go through and nothing was charged.")
						);
					}
				});
				ready = true;
			} catch (err) {
				console.error(err);
				failed = true;
			}
		})();
		return () => {
			disposed = true;
		};
	});
</script>

{#if failed}
	<Alert tone="error">
		{t("The payment form couldn't load. Check your connection and try again.")}
	</Alert>
{:else}
	<div class="nova-pay space-y-3">
		{#if !ready}
			<div class="space-y-3" aria-hidden="true">
				<Skeleton class="h-10 w-full rounded-control" />
				<Skeleton class="h-10 w-full rounded-control" />
				<Skeleton class="h-11 w-full rounded-control" />
			</div>
		{/if}
		<!-- Moyasar renders into this; it follows the page's `dir` for Arabic. -->
		<div bind:this={container} class="moyasar-form"></div>
		<p class="flex items-center justify-center gap-1.5 text-xs text-fg-muted">
			<Icon name="lock" class="size-3.5" />
			{t('Secured by Moyasar. Your card details never reach Nuvyra.')}
		</p>
	</div>
{/if}
