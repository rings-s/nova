<script>
	import { t } from '$lib/i18n/index.svelte.js';
	/**
	 * Checking a customer out at the counter: the service with its VAT, any
	 * deposit already paid online, a discount, how they pay and their tip. On
	 * success it shows the receipt to print, with the change to give back.
	 *
	 * A booking already invoiced (by the nightly sweep, say) takes payment
	 * against that invoice instead. Cash needs the branch's drawer open; the
	 * server says so if it is not.
	 */
	import { tenantStore } from '$lib/stores/tenant.svelte.js';
	import { toastStore } from '$lib/stores/toast.svelte.js';
	import {
		checkOutBooking,
		getCheckoutQuote,
		getSalesDocument,
		takeInvoicePayment
	} from '$lib/api/accounting.js';
	import { errorMessage } from '$lib/utils/errors.js';
	import { formatMoney } from '$lib/utils/money.js';
	import { pickBilingual } from '$lib/utils/bilingual.js';
	import { amountOrNull, fromCents, toCents } from './dates.js';
	import { tendersFrom, tipsFrom } from './payload.js';

	import ReceiptView from './ReceiptView.svelte';
	import TenderFields from './TenderFields.svelte';
	import MoreFields from './MoreFields.svelte';
	import Alert from '$lib/components/ui/Alert.svelte';
	import Button from '$lib/components/ui/Button.svelte';
	import Input from '$lib/components/ui/Input.svelte';
	import Modal from '$lib/components/ui/Modal.svelte';
	import Skeleton from '$lib/components/ui/Skeleton.svelte';

	/**
	 * @type {{
	 *   booking: import('$lib/api/booking.js').Booking|null,
	 *   onclose: () => void,
	 *   ondone?: (bookingId: string) => void
	 * }}
	 */
	let { booking, onclose, ondone } = $props();

	let tenantId = $derived(/** @type {string} */ (tenantStore.activeTenantId));

	let quote = $state(/** @type {import('$lib/api/accounting.js').CheckoutQuote|null} */ (null));
	let invoice = $state(/** @type {import('$lib/api/accounting.js').InvoiceView|null} */ (null));
	let loadError = $state(/** @type {string|null} */ (null));
	let discount = $state('');
	let rows = $state(
		/** @type {{ tender: import('$lib/api/accounting.js').CounterTender, amount: string, reference: string }[]} */ ([])
	);
	let tip = $state('');
	let tipTender = $state(/** @type {import('$lib/api/accounting.js').CounterTender} */ ('cash'));
	let submitting = $state(false);
	let result = $state(/** @type {import('$lib/api/accounting.js').CheckoutResult|null} */ (null));

	$effect(() => {
		if (!booking || !tenantId) return;
		const id = booking.id;
		let cancelled = false;
		quote = null;
		invoice = null;
		result = null;
		loadError = null;
		discount = '';
		tip = '';
		getCheckoutQuote(tenantId, id)
			.then(async (q) => {
				if (cancelled) return;
				quote = q;
				if (q.invoice_id) {
					invoice = await getSalesDocument(tenantId, q.invoice_id);
					if (cancelled) return;
				}
				const due = invoice ? invoice.outstanding : q.to_pay;
				rows = [{ tender: 'cash', amount: due, reference: '' }];
			})
			.catch((err) => {
				if (!cancelled) loadError = errorMessage(err);
			});
		return () => {
			cancelled = true;
		};
	});

	let toPay = $derived(
		invoice
			? invoice.outstanding
			: quote
				? fromCents(Math.max(0, toCents(quote.total) - toCents(discount) - toCents(quote.deposits)))
				: '0.00'
	);
	let currency = $derived(invoice?.document.currency ?? 'SAR');
	/** Already invoiced and paid: nothing to take, only the receipt to show. */
	let settled = $derived(invoice !== null && Number(invoice.outstanding) === 0);
	let overLimit = $derived(
		quote
			? Number(discount || 0) * 100 > Number(quote.discount_limit_pct) * Number(quote.total)
			: false
	);

	async function submit() {
		if (!booking || !quote) return;
		submitting = true;
		try {
			const tenders = tendersFrom(rows);
			const tips = tipsFrom(tip, tipTender);
			result = invoice
				? await takeInvoicePayment(tenantId, invoice.document.id, { tenders, tips })
				: await checkOutBooking(tenantId, booking.id, {
						discount: amountOrNull(discount) ?? '0.00',
						tenders,
						tips
					});
			ondone?.(booking.id);
		} catch (err) {
			toastStore.fromError(err);
		} finally {
			submitting = false;
		}
	}
</script>

<Modal
	open={booking !== null}
	title={result ? t('Checked out') : t('Check out')}
	size="md"
	{onclose}
>
	{#if loadError}
		<Alert tone="error">{loadError}</Alert>
	{:else if result}
		<div class="flex flex-col gap-4">
			{#if Number(result.change_due) > 0}
				<Alert
					tone="success"
					title={t('Give back {amount}', { amount: formatMoney(result.change_due, currency) })}
				>
					{t('Change from the cash handed over.')}
				</Alert>
			{/if}
			<ReceiptView view={result.invoice} />
		</div>
	{:else if !quote}
		<Skeleton class="h-48 rounded-card" />
	{:else if settled && invoice}
		<ReceiptView view={invoice} />
	{:else}
		<div class="flex flex-col gap-5">
			<ul class="divide-y divide-line-subtle rounded-control border border-line text-sm">
				{#each quote.lines as line, index (index)}
					<li class="flex items-center justify-between gap-3 px-4 py-2.5">
						<span>{pickBilingual(line, 'description')}</span>
						<span class="tabular-nums">{formatMoney(line.total, currency)}</span>
					</li>
				{/each}
				{#if Number(quote.deposits) > 0 && !invoice}
					<li class="flex items-center justify-between gap-3 px-4 py-2.5 text-fg-muted">
						<span>{t('Paid online already')}</span>
						<span class="tabular-nums">−{formatMoney(quote.deposits, currency)}</span>
					</li>
				{/if}
			</ul>

			{#if invoice}
				<Alert tone="info">
					{t('This visit is already invoiced ({number}). Take the rest of the payment.', {
						number: invoice.document.number
					})}
				</Alert>
			{:else}
				<MoreFields
					label={t('Discount')}
					hint={amountOrNull(discount)
						? formatMoney(discount, currency)
						: t('up to {limit}%', { limit: quote.discount_limit_pct })}
					open={Boolean(amountOrNull(discount))}
				>
					<Input
						type="number"
						min="0"
						step="0.01"
						inputmode="decimal"
						label={t('Discount, VAT included')}
						bind:value={discount}
						hint={overLimit
							? t('Over {limit}% needs a manager or the owner.', {
									limit: quote.discount_limit_pct
								})
							: t('Up to {limit}% at the front desk.', { limit: quote.discount_limit_pct })}
						class="w-40"
					/>
				</MoreFields>
			{/if}

			<TenderFields {toPay} {currency} bind:tenders={rows} bind:tip bind:tipTender />
		</div>
	{/if}

	{#snippet footer()}
		{#if result || settled}
			<Button variant="outline" onclick={() => window.print()}>{t('Print receipt')}</Button>
			<Button onclick={onclose}>{t('Done')}</Button>
		{:else}
			<Button variant="ghost" onclick={onclose}>{t('Cancel')}</Button>
			<Button loading={submitting} disabled={!quote} onclick={submit}>
				{invoice ? t('Record payment') : t('Complete and check out')}
			</Button>
		{/if}
	{/snippet}
</Modal>
