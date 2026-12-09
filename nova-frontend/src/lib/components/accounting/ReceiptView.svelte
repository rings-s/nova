<script>
	import { t } from '$lib/i18n/index.svelte.js';
	/**
	 * A sales document as it prints: a simplified tax invoice (or credit note)
	 * with ZATCA's QR code for a VAT-registered seller, a plain receipt
	 * otherwise. Bilingual on purpose, whatever the app's language: a Saudi tax
	 * invoice carries Arabic, and a customer may read either.
	 *
	 * The QR encodes the document's `qr` payload exactly as the server built it
	 * (base64 of ZATCA's TLV fields); scanning it with ZATCA's VAT app shows the
	 * seller, VAT number, time, total and VAT.
	 */
	import TicketQr from '$lib/components/ticket/TicketQr.svelte';
	import { formatMoney } from '$lib/utils/money.js';

	/** @type {{ view: import('$lib/api/accounting.js').InvoiceView }} */
	let { view } = $props();

	let doc = $derived(view.document);
	let credit = $derived(doc.doc_type === 'credit_note');
	let titleAr = $derived(
		doc.is_simplified_tax_invoice
			? credit
				? 'إشعار دائن مبسط'
				: 'فاتورة ضريبية مبسطة'
			: credit
				? 'إشعار دائن'
				: 'إيصال'
	);
	let titleEn = $derived(
		doc.is_simplified_tax_invoice
			? credit
				? 'Simplified credit note'
				: 'Simplified tax invoice'
			: credit
				? 'Credit note'
				: 'Receipt'
	);

	/** @param {string} amount */
	const money = (amount) => formatMoney(amount, doc.currency, 'en');
	/** Saudi documents read the time in Riyadh. @param {string} value */
	const issued = (value) =>
		new Intl.DateTimeFormat('en-GB', {
			dateStyle: 'medium',
			timeStyle: 'short',
			timeZone: 'Asia/Riyadh'
		}).format(new Date(value));
</script>

<article
	class="receipt mx-auto w-full max-w-sm rounded-card border border-line bg-white p-6 text-sm text-black shadow-card print:max-w-none print:border-0 print:shadow-none"
	aria-label={t('Receipt {number}', { number: doc.number })}
>
	<header class="text-center">
		<p class="text-base font-semibold" dir="rtl">{doc.seller.name_ar}</p>
		<p class="text-sm">{doc.seller.name_en}</p>
		{#if doc.seller.address}<p class="mt-1 text-xs text-neutral-600">{doc.seller.address}</p>{/if}
		{#if doc.seller.vat_number}
			<p class="mt-1 text-xs">
				<span dir="rtl">الرقم الضريبي</span> · VAT No. {doc.seller.vat_number}
			</p>
		{/if}
		{#if doc.seller.cr_number}
			<p class="text-xs"><span dir="rtl">السجل التجاري</span> · CR {doc.seller.cr_number}</p>
		{/if}
		<p class="mt-3 text-base font-semibold"><span dir="rtl">{titleAr}</span> · {titleEn}</p>
		<p class="text-xs">{doc.number} · {issued(doc.issued_at)}</p>
		{#if credit && doc.credit_reason}
			<p class="mt-1 text-xs text-neutral-600">{doc.credit_reason}</p>
		{/if}
	</header>

	<table class="mt-4 w-full text-xs">
		<thead>
			<tr class="border-y border-neutral-300">
				<th class="py-1.5 text-start font-medium">Item · <span dir="rtl">البند</span></th>
				<th class="py-1.5 text-end font-medium">Qty</th>
				<th class="py-1.5 text-end font-medium">Total</th>
			</tr>
		</thead>
		<tbody>
			{#each doc.lines as line, index (index)}
				<tr class="align-top">
					<td class="py-1.5">
						<span class="block" dir="rtl">{line.description_ar}</span>
						<span class="block text-neutral-600">{line.description_en}</span>
						{#if Number(line.discount) > 0}
							<span class="block text-neutral-600">
								Discount · <span dir="rtl">خصم</span> −{money(line.discount)}
							</span>
						{/if}
					</td>
					<td class="py-1.5 text-end tabular-nums">{line.quantity}</td>
					<td class="py-1.5 text-end tabular-nums">{money(line.total)}</td>
				</tr>
			{/each}
		</tbody>
	</table>

	<dl class="mt-3 space-y-1 border-t border-neutral-300 pt-3 text-xs">
		<div class="flex justify-between">
			<dt>Total excl. VAT · <span dir="rtl">الإجمالي غير شامل الضريبة</span></dt>
			<dd class="tabular-nums">{money(doc.subtotal)}</dd>
		</div>
		{#if doc.seller.vat_registered}
			<div class="flex justify-between">
				<dt>VAT 15% · <span dir="rtl">ضريبة القيمة المضافة</span></dt>
				<dd class="tabular-nums">{money(doc.vat_total)}</dd>
			</div>
		{/if}
		<div class="flex justify-between text-sm font-semibold">
			<dt>Total · <span dir="rtl">الإجمالي</span></dt>
			<dd class="tabular-nums">{money(doc.total)}</dd>
		</div>
		{#if !credit && Number(view.tips_total) > 0}
			<div class="flex justify-between text-neutral-600">
				<dt>Tip · <span dir="rtl">إكرامية</span></dt>
				<dd class="tabular-nums">{money(view.tips_total)}</dd>
			</div>
		{/if}
		{#if !credit}
			<div class="flex justify-between">
				<dt>Paid · <span dir="rtl">المدفوع</span></dt>
				<dd class="tabular-nums">{money(view.paid)}</dd>
			</div>
			{#if Number(view.outstanding) > 0}
				<div class="flex justify-between font-semibold">
					<dt>Due · <span dir="rtl">المتبقي</span></dt>
					<dd class="tabular-nums">{money(view.outstanding)}</dd>
				</div>
			{/if}
		{/if}
	</dl>

	{#if doc.qr}
		<div class="mt-4 flex justify-center">
			<TicketQr payload={doc.qr} label={t('ZATCA QR code')} class="size-36" />
		</div>
	{/if}
	<p class="mt-3 text-center text-[10px] break-all text-neutral-500">{doc.uuid}</p>
</article>

<style>
	@media print {
		:global(body *) {
			visibility: hidden;
		}
		.receipt,
		.receipt :global(*) {
			visibility: visible;
		}
		.receipt {
			position: absolute;
			inset: 0 auto auto 0;
			width: 80mm;
			padding: 4mm;
		}
	}
</style>
