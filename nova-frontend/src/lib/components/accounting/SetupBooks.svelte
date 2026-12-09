<script>
	import { t } from '$lib/i18n/index.svelte.js';
	/**
	 * Opens a business's books. Only two answers are needed: when they start,
	 * and whether the business is registered for VAT. The name on invoices is
	 * the business's own and the timezone its branches', both read from the
	 * catalog; a different registered name, the CR and the national address
	 * are optional and folded away. Seeds the standard Saudi chart of accounts.
	 */
	import { setUpBooks } from '$lib/api/accounting.js';
	import { errorMessage } from '$lib/utils/errors.js';
	import { toastStore } from '$lib/stores/toast.svelte.js';
	import { monthStart } from './dates.js';

	import Alert from '$lib/components/ui/Alert.svelte';
	import Button from '$lib/components/ui/Button.svelte';
	import Card from '$lib/components/ui/Card.svelte';
	import Checkbox from '$lib/components/ui/Checkbox.svelte';
	import MoreFields from './MoreFields.svelte';
	import Input from '$lib/components/ui/Input.svelte';
	import Select from '$lib/components/ui/Select.svelte';

	/** @type {{ tenantId: string, businessId: string, ondone: () => void }} */
	let { tenantId, businessId, ondone } = $props();

	let startDate = $state(monthStart());
	let legalNameEn = $state('');
	let legalNameAr = $state('');
	let crNumber = $state('');
	let vatRegistered = $state(false);
	let vatNumber = $state('');
	let vatFrom = $state(monthStart());
	let frequency = $state('quarterly');
	let city = $state('');
	let district = $state('');
	let street = $state('');
	let buildingNumber = $state('');
	let postalCode = $state('');

	let saving = $state(false);
	let error = $state(/** @type {string|null} */ (null));

	/** @param {SubmitEvent} event */
	async function submit(event) {
		event.preventDefault();
		saving = true;
		error = null;
		/** @type {Record<string, unknown>} */
		const body = {
			books_start_date: startDate,
			cr_number: crNumber.trim() || undefined,
			city: city.trim() || undefined,
			district: district.trim() || undefined,
			street: street.trim() || undefined,
			building_number: buildingNumber.trim() || undefined,
			postal_code: postalCode.trim() || undefined,
			vat_filing_frequency: frequency
		};
		if (legalNameEn.trim()) body.legal_name_en = legalNameEn.trim();
		if (legalNameAr.trim()) body.legal_name_ar = legalNameAr.trim();
		if (vatRegistered) {
			body.vat_registered = true;
			body.vat_number = vatNumber.trim();
			body.vat_effective_from = vatFrom;
		}
		try {
			await setUpBooks(tenantId, businessId, body);
			toastStore.success(t('Your books are set up.'));
			ondone();
		} catch (err) {
			error = errorMessage(err);
		} finally {
			saving = false;
		}
	}
</script>

<Card padding="lg">
	<form class="flex flex-col gap-6" onsubmit={submit}>
		<div>
			<h2 class="text-lg font-medium text-fg">{t('Set up your books')}</h2>
			<p class="mt-1 text-sm text-fg-muted">
				{t(
					'From the start date, every sale, payment, expense and Nuvyra payout is recorded for you. There is nothing else to fill in to begin.'
				)}
			</p>
		</div>

		{#if error}<Alert tone="error">{error}</Alert>{/if}

		<Input
			type="date"
			label={t('Books start on')}
			bind:value={startDate}
			required
			hint={t('Usually the first day of this month.')}
			class="sm:max-w-xs"
		/>

		<fieldset class="flex flex-col gap-4 rounded-control border border-line p-4">
			<legend class="px-1 text-sm font-medium text-fg">{t('VAT')}</legend>
			<Checkbox
				bind:checked={vatRegistered}
				label={t('The business is registered for VAT with ZATCA')}
			/>
			{#if vatRegistered}
				<div class="grid gap-4 sm:grid-cols-3">
					<Input
						label={t('VAT number')}
						bind:value={vatNumber}
						required
						inputmode="numeric"
						maxlength="15"
						hint={t('15 digits, starting and ending with 3.')}
					/>
					<Input type="date" label={t('Registered from')} bind:value={vatFrom} required />
					<Select
						label={t('Returns are filed')}
						bind:value={frequency}
						options={[
							{ value: 'quarterly', label: t('Quarterly') },
							{ value: 'monthly', label: t('Monthly') }
						]}
					/>
				</div>
			{:else}
				<p class="text-sm text-fg-muted">
					{t(
						'Not registered: receipts carry no VAT and no QR code. Nuvyra warns you when your sales near the registration threshold.'
					)}
				</p>
			{/if}
		</fieldset>

		<MoreFields label={t('Invoice details')} hint={t('optional, can be added later')}>
			<p class="text-sm text-fg-muted">
				{t(
					'Invoices carry your business name. Fill these in only if your commercial registration is under another name.'
				)}
			</p>
			<div class="grid gap-4 sm:grid-cols-3">
				<Input label={t('Commercial registration (CR)')} bind:value={crNumber} />
				<Input label={t('Legal name (English)')} bind:value={legalNameEn} />
				<Input label={t('Legal name (Arabic)')} bind:value={legalNameAr} dir="rtl" />
			</div>
			<p class="text-sm font-medium text-fg">{t('National address')}</p>
			<div class="grid gap-4 sm:grid-cols-3">
				<Input label={t('City')} bind:value={city} />
				<Input label={t('District')} bind:value={district} />
				<Input label={t('Street')} bind:value={street} />
				<Input label={t('Building number')} bind:value={buildingNumber} />
				<Input label={t('Postal code')} bind:value={postalCode} />
			</div>
		</MoreFields>

		<div class="flex justify-end">
			<Button type="submit" loading={saving}>{t('Set up books')}</Button>
		</div>
	</form>
</Card>
