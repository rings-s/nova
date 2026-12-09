<script>
	import { t, i18n } from '$lib/i18n/index.svelte.js';
	/**
	 * One section of a statement (revenue, current assets…): its accounts and
	 * total. Account names follow the app's language; amounts are right-aligned
	 * figures, negative in parentheses as accountants print them.
	 */
	import { formatMoney } from '$lib/utils/money.js';

	/** @type {{ section: import('$lib/api/accounting.js').ReportSection, currency: string, totalLabel?: string|null }} */
	let { section, currency, totalLabel = null } = $props();

	/** @param {string} amount */
	function figure(amount) {
		const value = Number(amount);
		const text = formatMoney(Math.abs(value), currency);
		return value < 0 ? `(${text})` : text;
	}
</script>

<tbody>
	<tr>
		<th
			colspan="3"
			scope="colgroup"
			class="px-5 pt-5 pb-2 text-start text-xs font-medium text-fg-muted uppercase"
		>
			{i18n.locale === 'ar' ? section.title_ar : section.title_en}
		</th>
	</tr>
	{#each section.rows as row (row.account_id)}
		<tr class="border-t border-line-subtle">
			<td class="w-20 px-5 py-2 text-xs text-fg-subtle tabular-nums">{row.code}</td>
			<td class="px-2 py-2 text-fg">{i18n.locale === 'ar' ? row.name_ar : row.name_en}</td>
			<td class="px-5 py-2 text-end text-fg tabular-nums">{figure(row.amount)}</td>
		</tr>
	{/each}
	<tr class="border-t border-line">
		<td></td>
		<td class="px-2 py-2 font-medium text-fg">
			{totalLabel ?? t('Total')}
		</td>
		<td class="px-5 py-2 text-end font-medium text-fg tabular-nums">{figure(section.total)}</td>
	</tr>
</tbody>
