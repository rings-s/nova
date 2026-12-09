<script>
	import { t, i18n } from '$lib/i18n/index.svelte.js';
	/**
	 * Provider commission: each provider's rule (a percent of what each service
	 * earned, without VAT, or a fixed amount per service, optionally per
	 * service), what they are owed, and paying it with their tips.
	 */
	import { tenantStore } from '$lib/stores/tenant.svelte.js';
	import { businessStore } from '$lib/stores/business.svelte.js';
	import { accessStore } from '$lib/stores/access.svelte.js';
	import { accountingStore } from '$lib/stores/accounting.svelte.js';
	import { toastStore } from '$lib/stores/toast.svelte.js';
	import { listLocations, listProviders, listServices } from '$lib/api/catalog.js';
	import {
		getProviderStatement,
		listCommissionRules,
		payProvider,
		setCommissionRules
	} from '$lib/api/accounting.js';
	import { errorMessage } from '$lib/utils/errors.js';
	import { formatMoney } from '$lib/utils/money.js';
	import { formatDate } from '$lib/utils/datetime.js';
	import { amountOrNull, today } from '$lib/components/accounting/dates.js';

	import Alert from '$lib/components/ui/Alert.svelte';
	import Button from '$lib/components/ui/Button.svelte';
	import Card from '$lib/components/ui/Card.svelte';
	import EmptyState from '$lib/components/ui/EmptyState.svelte';
	import Icon from '$lib/components/ui/Icon.svelte';
	import Input from '$lib/components/ui/Input.svelte';
	import Select from '$lib/components/ui/Select.svelte';
	import Skeleton from '$lib/components/ui/Skeleton.svelte';
	import MoreFields from '$lib/components/accounting/MoreFields.svelte';

	let tenantId = $derived(/** @type {string} */ (tenantStore.activeTenantId));
	let businessId = $derived(/** @type {string} */ (businessStore.activeBusinessId));
	let currency = $derived(accountingStore.settings?.currency ?? 'SAR');
	let canKeep = $derived(accessStore.can('manage_bookkeeping'));

	/** @type {{ id: string, name_en: string, name_ar: string }[]} */
	let providers = $state([]);
	/** @type {{ id: string, name_en: string, name_ar: string }[]} */
	let services = $state([]);
	let providerId = $state('');
	let loading = $state(true);
	let error = $state(/** @type {string|null} */ (null));

	$effect(() => {
		if (!tenantId || !businessId) return;
		let cancelled = false;
		(async () => {
			try {
				const locations = (await listLocations(tenantId, businessId)).items;
				const [provPages, servPages] = await Promise.all([
					Promise.all(locations.map((l) => listProviders(tenantId, l.id))),
					Promise.all(locations.map((l) => listServices(tenantId, l.id)))
				]);
				if (cancelled) return;
				providers = provPages.flatMap((p) => p.items);
				services = servPages.flatMap((p) => p.items);
				if (!providerId && providers[0]) providerId = providers[0].id;
			} catch (err) {
				if (!cancelled) error = errorMessage(err);
			} finally {
				if (!cancelled) loading = false;
			}
		})();
		return () => {
			cancelled = true;
		};
	});

	/** @param {{ name_en: string, name_ar: string }} item */
	const name = (item) => (i18n.locale === 'ar' ? item.name_ar : item.name_en);

	// --- rules ------------------------------------------------------------------------

	/** @typedef {{ basis: 'percent_of_net'|'fixed_per_service', service_id: string, value: string }} RuleRow */
	let rows = $state(/** @type {RuleRow[]} */ ([]));
	let effectiveFrom = $state(today());
	/** @type {any} */
	let statement = $state(null);
	let through = $state(today());
	let saving = $state(false);

	async function loadProvider() {
		if (!providerId) return;
		try {
			const [rules, owed] = await Promise.all([
				listCommissionRules(tenantId, businessId, providerId),
				getProviderStatement(tenantId, businessId, providerId, through)
			]);
			rows = rules
				.filter((/** @type {any} */ r) => !r.superseded_on)
				.map((/** @type {any} */ r) => ({
					basis: r.basis,
					service_id: r.service_id ?? '',
					value: r.basis === 'percent_of_net' ? r.rate_pct : r.fixed_amount
				}));
			statement = owed;
		} catch (err) {
			toastStore.fromError(err);
		}
	}

	$effect(() => {
		if (tenantId && businessId && providerId) {
			void through;
			loadProvider();
		}
	});

	function addRow() {
		rows = [
			...rows,
			{ basis: 'percent_of_net', service_id: rows.length ? (services[0]?.id ?? '') : '', value: '' }
		];
	}

	async function saveRules() {
		saving = true;
		try {
			await setCommissionRules(tenantId, businessId, providerId, {
				effective_from: effectiveFrom,
				rules: rows
					.filter((row) => amountOrNull(row.value) !== null)
					.map((row) => ({
						basis: row.basis,
						service_id: row.service_id || null,
						rate_pct: row.basis === 'percent_of_net' ? amountOrNull(row.value) : null,
						fixed_amount: row.basis === 'fixed_per_service' ? amountOrNull(row.value) : null
					}))
			});
			toastStore.success(
				t('Commission saved. Sales from {date} use it.', { date: formatDate(effectiveFrom) })
			);
			await loadProvider();
		} catch (err) {
			toastStore.fromError(err);
		} finally {
			saving = false;
		}
	}

	let payFrom = $state('');
	async function pay() {
		const from = payFrom || accountingStore.account('cash')?.id;
		if (!from) return;
		saving = true;
		try {
			await payProvider(tenantId, businessId, {
				provider_id: providerId,
				through,
				paid_from_account_id: from,
				paid_on: today()
			});
			toastStore.success(t('Payout recorded.'));
			await loadProvider();
		} catch (err) {
			toastStore.fromError(err);
		} finally {
			saving = false;
		}
	}

	let serviceOptions = $derived([
		{ value: '', label: t('All services') },
		...services.map((s) => ({ value: s.id, label: name(s) }))
	]);
</script>

{#if error}
	<Alert tone="error">{error}</Alert>
{:else if loading}
	<Skeleton class="h-64 rounded-card" />
{:else if providers.length === 0}
	<EmptyState title={t('No providers yet')} description={t('Add your team in Catalog first.')}>
		{#snippet icon()}<Icon name="users" class="size-6" />{/snippet}
	</EmptyState>
{:else}
	<div class="mb-5 flex flex-wrap items-end gap-3">
		<Select
			label={t('Provider')}
			bind:value={providerId}
			options={providers.map((p) => ({ value: p.id, label: name(p) }))}
			class="w-64"
		/>
	</div>

	<div class="grid gap-6 lg:grid-cols-2">
		<Card padding="md">
			<h2 class="text-sm font-medium text-fg">{t('Commission rule')}</h2>
			<p class="mt-1 text-xs text-fg-muted">
				{t(
					'A percent of what each service earned, without VAT and after discounts, or a fixed amount per service. A rule for one service overrides the general one.'
				)}
			</p>
			<div class="mt-4 flex flex-col gap-3">
				{#each rows as row, index (index)}
					<div class="flex flex-wrap items-end gap-2">
						<Select
							label={index === 0 ? t('Service') : null}
							bind:value={row.service_id}
							options={serviceOptions}
							class="w-48"
						/>
						<Select
							label={index === 0 ? t('Basis') : null}
							bind:value={row.basis}
							options={[
								{ value: 'percent_of_net', label: t('Percent') },
								{ value: 'fixed_per_service', label: t('Fixed per service') }
							]}
							class="w-40"
						/>
						<Input
							label={index === 0 ? t('Value') : null}
							type="number"
							min="0"
							step="0.01"
							bind:value={row.value}
							class="w-28"
						/>
						<Button
							variant="ghost"
							size="icon-sm"
							aria-label={t('Remove rule')}
							onclick={() => (rows = rows.filter((_, i) => i !== index))}
						>
							<Icon name="x" class="size-4" />
						</Button>
					</div>
				{/each}
				{#if canKeep}
					<div>
						<Button variant="ghost" size="sm" onclick={addRow}>
							<Icon name="plus" class="size-4" />{t('Add rule')}
						</Button>
					</div>
					<div class="flex flex-col gap-3 border-t border-line-subtle pt-3">
						<MoreFields label={t('Starts on')} hint={formatDate(effectiveFrom)}>
							<Input type="date" label={t('From')} bind:value={effectiveFrom} class="w-44" />
						</MoreFields>
						<div class="flex justify-end">
							<Button loading={saving} onclick={saveRules}>{t('Save commission')}</Button>
						</div>
					</div>
				{/if}
			</div>
		</Card>

		<Card padding="md">
			<div class="flex flex-wrap items-end justify-between gap-3">
				<h2 class="text-sm font-medium text-fg">{t('Owed to this provider')}</h2>
				<Input type="date" label={t('Up to')} bind:value={through} class="w-44" />
			</div>
			{#if statement}
				<dl class="mt-4 flex flex-col gap-2 text-sm">
					<div class="flex justify-between">
						<dt class="text-fg-muted">
							{t('Commission ({count} lines)', { count: statement.accruals.length })}
						</dt>
						<dd class="tabular-nums">{formatMoney(statement.commission, currency)}</dd>
					</div>
					<div class="flex justify-between">
						<dt class="text-fg-muted">{t('Tips ({count})', { count: statement.tips.length })}</dt>
						<dd class="tabular-nums">{formatMoney(statement.tips_total, currency)}</dd>
					</div>
					<div class="flex justify-between border-t border-line pt-2 text-base font-medium">
						<dt>{t('To pay')}</dt>
						<dd class="tabular-nums">{formatMoney(statement.total, currency)}</dd>
					</div>
				</dl>
				{#if canKeep && Number(statement.total) > 0}
					<div class="mt-4 flex flex-wrap items-end gap-2">
						<Select
							label={t('Paid from')}
							bind:value={payFrom}
							options={accountingStore.cashAccounts.map((a) => ({ value: a.id, label: name(a) }))}
							class="w-48"
						/>
						<Button loading={saving} onclick={pay}>{t('Pay provider')}</Button>
					</div>
				{/if}
			{:else}
				<Skeleton class="mt-4 h-24 rounded-control" />
			{/if}
		</Card>
	</div>
{/if}
