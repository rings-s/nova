<script>
	import { t, m } from '$lib/i18n/index.svelte.js';
	/**
	 * One invoice or credit note: the receipt as it prints, what was paid and
	 * credited against it, and the two things that can still happen to it —
	 * taking the rest of the payment, and crediting part or all of it. An
	 * issued invoice is never edited.
	 */
	import { page } from '$app/state';
	import { resolve } from '$app/paths';
	import { tenantStore } from '$lib/stores/tenant.svelte.js';
	import { accessStore } from '$lib/stores/access.svelte.js';
	import { toastStore } from '$lib/stores/toast.svelte.js';
	import { getSalesDocument, issueCreditNote, takeInvoicePayment } from '$lib/api/accounting.js';
	import { errorMessage } from '$lib/utils/errors.js';
	import { formatMoney } from '$lib/utils/money.js';
	import { formatDateTime } from '$lib/utils/datetime.js';
	import { amountOrNull } from '$lib/components/accounting/dates.js';
	import { tendersFrom, tipsFrom } from '$lib/components/accounting/payload.js';

	import ReceiptView from '$lib/components/accounting/ReceiptView.svelte';
	import TenderFields from '$lib/components/accounting/TenderFields.svelte';
	import Alert from '$lib/components/ui/Alert.svelte';
	import Button from '$lib/components/ui/Button.svelte';
	import Card from '$lib/components/ui/Card.svelte';
	import Icon from '$lib/components/ui/Icon.svelte';
	import Input from '$lib/components/ui/Input.svelte';
	import Modal from '$lib/components/ui/Modal.svelte';
	import Select from '$lib/components/ui/Select.svelte';
	import Skeleton from '$lib/components/ui/Skeleton.svelte';

	let tenantId = $derived(/** @type {string} */ (tenantStore.activeTenantId));
	let documentId = $derived(page.params.id ?? '');

	let view = $state(/** @type {import('$lib/api/accounting.js').InvoiceView|null} */ (null));
	let error = $state(/** @type {string|null} */ (null));

	async function load() {
		error = null;
		try {
			view = await getSalesDocument(tenantId, documentId);
		} catch (err) {
			error = errorMessage(err);
		}
	}

	$effect(() => {
		if (tenantId && documentId) load();
	});

	let doc = $derived(view?.document);
	let isInvoice = $derived(doc?.doc_type === 'invoice');

	/** @type {Record<string, string>} */
	const TENDERS = {
		cash: m('Cash'),
		card_terminal: m('Card'),
		bank_transfer: m('Bank transfer'),
		online: m('Online')
	};

	// --- take payment --------------------------------------------------------------

	let paying = $state(false);
	let payRows = $state(
		/** @type {{ tender: import('$lib/api/accounting.js').CounterTender, amount: string, reference: string }[]} */ ([])
	);
	let tip = $state('');
	let tipTender = $state(/** @type {import('$lib/api/accounting.js').CounterTender} */ ('cash'));
	let submitting = $state(false);

	function openPayment() {
		payRows = [{ tender: 'cash', amount: view?.outstanding ?? '', reference: '' }];
		tip = '';
		paying = true;
	}

	async function submitPayment() {
		if (!view) return;
		submitting = true;
		try {
			const result = await takeInvoicePayment(tenantId, view.document.id, {
				tenders: tendersFrom(payRows),
				tips: tipsFrom(tip, tipTender)
			});
			view = result.invoice;
			paying = false;
			toastStore.success(
				Number(result.change_due) > 0
					? t('Payment recorded. Give back {amount}.', {
							amount: formatMoney(result.change_due, view.document.currency)
						})
					: t('Payment recorded.')
			);
		} catch (err) {
			toastStore.fromError(err);
		} finally {
			submitting = false;
		}
	}

	// --- credit note -----------------------------------------------------------------

	let crediting = $state(false);
	let creditAmount = $state('');
	let creditReason = $state('');
	let refundTender = $state('');

	function openCredit() {
		if (!view) return;
		creditAmount = (Number(view.document.total) - Number(view.credited)).toFixed(2);
		creditReason = '';
		refundTender = Number(view.paid) > 0 ? 'cash' : '';
		crediting = true;
	}

	async function submitCredit() {
		if (!view) return;
		const amount = amountOrNull(creditAmount);
		if (!amount || !creditReason.trim()) return;
		submitting = true;
		try {
			view = await issueCreditNote(tenantId, view.document.id, {
				amount,
				reason: creditReason.trim(),
				refund_tender: /** @type {import('$lib/api/accounting.js').CounterTender|null} */ (
					refundTender || null
				)
			});
			crediting = false;
			toastStore.success(t('Credit note issued.'));
		} catch (err) {
			toastStore.fromError(err);
		} finally {
			submitting = false;
		}
	}
</script>

<svelte:head><title>{doc?.number ?? t('Sale')} — Nuvyra</title></svelte:head>

<div class="mb-4">
	<Button variant="ghost" size="sm" href={resolve('/app/accounting/sales')}>
		<Icon name="chevron-left" class="size-4 rtl:rotate-180" />
		{t('All sales')}
	</Button>
</div>

{#if error}
	<Alert tone="error">{error}</Alert>
{:else if !view || !doc}
	<Skeleton class="h-96 rounded-card" />
{:else}
	<div class="grid gap-6 lg:grid-cols-[minmax(0,24rem)_1fr]">
		<div class="flex flex-col gap-3">
			<ReceiptView {view} />
			<Button variant="outline" onclick={() => window.print()}>
				<Icon name="receipt" class="size-4" />
				{t('Print')}
			</Button>
		</div>

		<div class="flex flex-col gap-4">
			{#if isInvoice}
				<Card padding="md">
					<dl class="grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
						<div>
							<dt class="text-xs text-fg-muted">{t('Total')}</dt>
							<dd class="font-medium tabular-nums">{formatMoney(doc.total, doc.currency)}</dd>
						</div>
						<div>
							<dt class="text-xs text-fg-muted">{t('Paid')}</dt>
							<dd class="font-medium tabular-nums">{formatMoney(view.paid, doc.currency)}</dd>
						</div>
						<div>
							<dt class="text-xs text-fg-muted">{t('Credited')}</dt>
							<dd class="font-medium tabular-nums">{formatMoney(view.credited, doc.currency)}</dd>
						</div>
						<div>
							<dt class="text-xs text-fg-muted">{t('Still owed')}</dt>
							<dd class="font-medium tabular-nums">
								{formatMoney(view.outstanding, doc.currency)}
							</dd>
						</div>
					</dl>
					<div class="mt-4 flex flex-wrap gap-2">
						{#if Number(view.outstanding) > 0 && accessStore.can('take_payments')}
							<Button onclick={openPayment}>{t('Take payment')}</Button>
						{/if}
						{#if accessStore.can('refund_payments') && Number(doc.total) > Number(view.credited)}
							<Button variant="outline" onclick={openCredit}>{t('Issue a credit note')}</Button>
						{/if}
					</div>
				</Card>
			{:else if doc.original_invoice_id}
				<Card padding="md">
					<p class="text-sm text-fg-secondary">
						{t('Credits invoice')}
						<a
							class="font-medium text-accent hover:underline"
							href={resolve('/app/accounting/sales/[id]', { id: doc.original_invoice_id })}
						>
							{t('open it')}
						</a>
					</p>
				</Card>
			{/if}

			{#if view.payments.length}
				<Card padding="none">
					<h2 class="px-5 pt-4 pb-2 text-sm font-medium text-fg">{t('Payments')}</h2>
					<ul class="divide-y divide-line-subtle">
						{#each view.payments as payment (payment.id)}
							<li class="flex items-center justify-between gap-3 px-5 py-2.5 text-sm">
								<span>
									{t(TENDERS[payment.tender] ?? payment.tender)}
									{#if payment.kind === 'refund'}<span class="text-fg-muted">· {t('refund')}</span
										>{/if}
									<span class="block text-xs text-fg-muted">
										{formatDateTime(payment.received_at)}{payment.reference
											? ` · ${payment.reference}`
											: ''}
									</span>
								</span>
								<span class="font-medium tabular-nums">
									{payment.kind === 'refund' ? '−' : ''}{formatMoney(payment.amount, doc.currency)}
								</span>
							</li>
						{/each}
					</ul>
				</Card>
			{/if}

			{#if view.credit_notes.length}
				<Card padding="none">
					<h2 class="px-5 pt-4 pb-2 text-sm font-medium text-fg">{t('Credit notes')}</h2>
					<ul class="divide-y divide-line-subtle">
						{#each view.credit_notes as note (note.id)}
							<li>
								<a
									href={resolve('/app/accounting/sales/[id]', { id: note.id })}
									class="flex items-center justify-between gap-3 px-5 py-2.5 text-sm focus-ring hover:bg-surface-sunken"
								>
									<span>
										{note.number}
										<span class="block text-xs text-fg-muted">{note.credit_reason}</span>
									</span>
									<span class="font-medium tabular-nums">
										−{formatMoney(note.total, doc.currency)}
									</span>
								</a>
							</li>
						{/each}
					</ul>
				</Card>
			{/if}
		</div>
	</div>

	<Modal open={paying} title={t('Take payment')} onclose={() => (paying = false)}>
		<TenderFields
			toPay={view.outstanding}
			currency={doc.currency}
			bind:tenders={payRows}
			bind:tip
			bind:tipTender
		/>
		{#snippet footer()}
			<Button variant="ghost" onclick={() => (paying = false)}>{t('Cancel')}</Button>
			<Button loading={submitting} onclick={submitPayment}>{t('Record payment')}</Button>
		{/snippet}
	</Modal>

	<Modal
		open={crediting}
		title={t('Issue a credit note')}
		description={t('It gets its own number. The invoice itself is never changed.')}
		onclose={() => (crediting = false)}
	>
		<div class="flex flex-col gap-4">
			<Input
				type="number"
				min="0"
				step="0.01"
				label={t('Amount to credit, VAT included')}
				bind:value={creditAmount}
				required
			/>
			<Input label={t('Reason')} bind:value={creditReason} required />
			<Select
				label={t('Give the money back')}
				bind:value={refundTender}
				options={[
					{ value: '', label: t('No, keep it as credit') },
					{ value: 'cash', label: t('In cash') },
					{ value: 'card_terminal', label: t('To the card') },
					{ value: 'bank_transfer', label: t('By bank transfer') }
				]}
			/>
		</div>
		{#snippet footer()}
			<Button variant="ghost" onclick={() => (crediting = false)}>{t('Cancel')}</Button>
			<Button
				variant="danger"
				loading={submitting}
				disabled={!amountOrNull(creditAmount) || !creditReason.trim()}
				onclick={submitCredit}
			>
				{t('Issue credit note')}
			</Button>
		{/snippet}
	</Modal>
{/if}
