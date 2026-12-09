<script>
	import { t, m } from '$lib/i18n/index.svelte.js';
	/**
	 * How the customer pays: one or more tenders (cash, the card terminal, a
	 * bank transfer) and an optional tip. Shows what is left to pay, or the
	 * change to give back, as the amounts are typed. Only cash gives change;
	 * the server refuses a card for more than is owed. A card's approval code is
	 * optional and folded away.
	 */
	import { formatMoney } from '$lib/utils/money.js';
	import { amountOrNull, fromCents, toCents } from './dates.js';

	import Button from '$lib/components/ui/Button.svelte';
	import Icon from '$lib/components/ui/Icon.svelte';
	import Input from '$lib/components/ui/Input.svelte';
	import Select from '$lib/components/ui/Select.svelte';
	import MoreFields from './MoreFields.svelte';

	/**
	 * @type {{
	 *   toPay: string,
	 *   currency: string,
	 *   tenders: { tender: import('$lib/api/accounting.js').CounterTender, amount: string, reference: string }[],
	 *   tip: string,
	 *   tipTender: import('$lib/api/accounting.js').CounterTender,
	 *   allowTip?: boolean
	 * }}
	 */
	let {
		toPay,
		currency,
		tenders = $bindable(),
		tip = $bindable(''),
		tipTender = $bindable('cash'),
		allowTip = true
	} = $props();

	const OPTIONS = [
		{ value: 'cash', label: m('Cash') },
		{ value: 'card_terminal', label: m('Card (terminal)') },
		{ value: 'bank_transfer', label: m('Bank transfer') }
	];

	let paidCents = $derived(tenders.reduce((total, row) => total + toCents(row.amount), 0));
	let owedCents = $derived(toCents(toPay));
	let cashCents = $derived(
		tenders
			.filter((row) => row.tender === 'cash')
			.reduce((total, row) => total + toCents(row.amount), 0)
	);
	let changeCents = $derived(Math.max(0, Math.min(paidCents - owedCents, cashCents)));
	let leftCents = $derived(Math.max(0, owedCents - paidCents));

	function addRow() {
		const remaining = fromCents(Math.max(0, owedCents - paidCents));
		tenders = [...tenders, { tender: 'card_terminal', amount: remaining, reference: '' }];
	}

	/** @param {number} index */
	function removeRow(index) {
		tenders = tenders.filter((_, i) => i !== index);
	}

	let options = $derived(OPTIONS.map((o) => ({ value: o.value, label: t(o.label) })));
</script>

<div class="flex flex-col gap-3">
	{#each tenders as row, index (index)}
		<div class="flex flex-wrap items-end gap-2">
			<Select
				label={index === 0 ? t('Paid by') : null}
				bind:value={row.tender}
				{options}
				class="w-40"
			/>
			<Input
				label={index === 0 ? t('Amount') : null}
				type="number"
				min="0"
				step="0.01"
				inputmode="decimal"
				bind:value={row.amount}
				class="w-32"
			/>
			{#if tenders.length > 1}
				<Button
					variant="ghost"
					size="icon-sm"
					onclick={() => removeRow(index)}
					aria-label={t('Remove payment')}
				>
					<Icon name="x" class="size-4" />
				</Button>
			{/if}
		</div>
	{/each}
	<div>
		<Button variant="ghost" size="sm" onclick={addRow}>
			<Icon name="plus" class="size-4" />
			{t('Split the payment')}
		</Button>
	</div>

	{#if tenders.some((row) => row.tender !== 'cash')}
		<MoreFields label={t('Reference')} hint={t('the approval code, if you keep it')}>
			{#each tenders as row, index (index)}
				{#if row.tender !== 'cash'}
					<Input
						label={tenders.length > 1
							? t(OPTIONS.find((o) => o.value === row.tender)?.label ?? '')
							: null}
						aria-label={t('Reference')}
						bind:value={row.reference}
						placeholder={t('Approval code')}
						class="w-48"
					/>
				{/if}
			{/each}
		</MoreFields>
	{/if}

	{#if allowTip}
		<div class="flex flex-wrap items-end gap-2 border-t border-line-subtle pt-3">
			<Input
				label={t('Tip for the provider')}
				type="number"
				min="0"
				step="0.01"
				inputmode="decimal"
				bind:value={tip}
				class="w-32"
			/>
			{#if amountOrNull(tip)}
				<Select label={t('Tip paid by')} bind:value={tipTender} {options} class="w-40" />
			{/if}
		</div>
	{/if}

	<p class="rounded-control bg-surface-sunken px-3 py-2 text-sm" aria-live="polite">
		{#if changeCents > 0}
			<span class="font-medium text-fg">
				{t('Change to give back: {amount}', {
					amount: formatMoney(fromCents(changeCents), currency)
				})}
			</span>
		{:else if leftCents > 0}
			<span class="text-fg-secondary">
				{t('Still to pay: {amount}. It stays on the invoice.', {
					amount: formatMoney(fromCents(leftCents), currency)
				})}
			</span>
		{:else}
			<span class="text-fg-secondary">{t('Paid in full.')}</span>
		{/if}
	</p>
</div>
