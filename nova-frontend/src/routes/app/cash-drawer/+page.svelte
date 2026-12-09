<script>
	import { t, m, i18n } from '$lib/i18n/index.svelte.js';
	/**
	 * The till, for whoever takes payment (`take_payments`): open it with a
	 * float, take cash to the bank or pay a small expense out of it, and count
	 * it at the end of the day. A difference from what it should hold is posted
	 * to cash over and short, so the books always match the count.
	 */
	import { tenantStore } from '$lib/stores/tenant.svelte.js';
	import { businessStore } from '$lib/stores/business.svelte.js';
	import { accessStore } from '$lib/stores/access.svelte.js';
	import { accountingStore } from '$lib/stores/accounting.svelte.js';
	import { toastStore } from '$lib/stores/toast.svelte.js';
	import { listLocations } from '$lib/api/catalog.js';
	import {
		closeDrawer,
		getCurrentDrawer,
		listDrawers,
		moveDrawerCash,
		openDrawer
	} from '$lib/api/accounting.js';
	import { errorMessage } from '$lib/utils/errors.js';
	import { formatMoney } from '$lib/utils/money.js';
	import { formatDateTime } from '$lib/utils/datetime.js';
	import { amountOrNull, fromCents } from '$lib/components/accounting/dates.js';

	import Alert from '$lib/components/ui/Alert.svelte';
	import Badge from '$lib/components/ui/Badge.svelte';
	import Button from '$lib/components/ui/Button.svelte';
	import Card from '$lib/components/ui/Card.svelte';
	import EmptyState from '$lib/components/ui/EmptyState.svelte';
	import Icon from '$lib/components/ui/Icon.svelte';
	import Input from '$lib/components/ui/Input.svelte';
	import NoAccess from '$lib/components/ui/NoAccess.svelte';
	import PageHeader from '$lib/components/ui/PageHeader.svelte';
	import Select from '$lib/components/ui/Select.svelte';
	import Skeleton from '$lib/components/ui/Skeleton.svelte';
	import MoreFields from '$lib/components/accounting/MoreFields.svelte';

	let tenantId = $derived(/** @type {string} */ (tenantStore.activeTenantId));
	let businessId = $derived(businessStore.activeBusinessId);
	let allowed = $derived(accessStore.can('take_payments'));
	let currency = $derived(accountingStore.settings?.currency ?? 'SAR');

	/** @type {{ id: string, name_en: string, name_ar: string }[]} */
	let locations = $state([]);
	let locationId = $state('');
	let drawer = $state(/** @type {import('$lib/api/accounting.js').CashDrawer|null} */ (null));
	let history = $state(/** @type {import('$lib/api/accounting.js').CashDrawer[]} */ ([]));
	let loading = $state(true);
	let error = $state(/** @type {string|null} */ (null));
	let saving = $state(false);

	$effect(() => {
		if (!tenantId || !businessId || !allowed) return;
		const business = businessId;
		accountingStore.load(tenantId, business).catch(() => {});
		listLocations(tenantId, business)
			.then((page) => {
				locations = page.items;
				if (!locationId && locations[0]) locationId = locations[0].id;
			})
			.catch((err) => (error = errorMessage(err)))
			.finally(() => (loading = false));
	});

	async function loadDrawer() {
		if (!businessId || !locationId) return;
		try {
			drawer = await getCurrentDrawer(tenantId, businessId, locationId);
			if (accessStore.can('view_financials')) {
				history = (await listDrawers(tenantId, businessId)).items.filter(
					(d) => d.location_id === locationId && d.status === 'closed'
				);
			}
		} catch (err) {
			error = errorMessage(err);
		}
	}

	$effect(() => {
		if (locationId && accountingStore.setUp) loadDrawer();
	});

	let float = $state('0.00');
	async function open() {
		if (!businessId) return;
		saving = true;
		try {
			drawer = await openDrawer(tenantId, businessId, {
				location_id: locationId,
				opening_float: amountOrNull(float) ?? '0.00'
			});
			toastStore.success(t('The drawer is open.'));
		} catch (err) {
			toastStore.fromError(err);
		} finally {
			saving = false;
		}
	}

	let moveKind = $state(/** @type {'drop_to_bank'|'paid_out'|'pay_in'} */ ('drop_to_bank'));
	let moveAmount = $state('');
	let moveAccount = $state('');
	let moveMemo = $state('');
	let expenseOptions = $derived(
		accountingStore.accounts
			.filter((a) => a.account_type === 'expense' && a.is_active)
			.map((a) => ({ value: a.id, label: i18n.locale === 'ar' ? a.name_ar : a.name_en }))
	);

	async function move() {
		const amount = amountOrNull(moveAmount);
		if (!drawer || !amount) return;
		saving = true;
		try {
			drawer = await moveDrawerCash(tenantId, drawer.id, {
				kind: moveKind,
				amount,
				account_id: moveKind === 'paid_out' && moveAccount ? moveAccount : null,
				memo: moveMemo.trim() || null
			});
			moveAmount = '';
			moveMemo = '';
		} catch (err) {
			toastStore.fromError(err);
		} finally {
			saving = false;
		}
	}

	const NOTES = ['500', '200', '100', '50', '10', '5', '1', '0.50', '0.25', '0.10', '0.05'];
	let counts = $state(/** @type {Record<string, string>} */ ({}));
	/** The total counted, typed as one amount; counting by notes, when used, wins. */
	let countedTotal = $state('');
	let byNotes = $derived(
		NOTES.reduce(
			(sum, note) => sum + Math.round(Number(note) * 100) * (Number(counts[note]) || 0),
			0
		)
	);
	let counted = $derived(byNotes || Math.round((Number(countedTotal) || 0) * 100));
	let difference = $derived(drawer ? counted - Math.round(Number(drawer.expected) * 100) : 0);
	let closeNote = $state('');

	async function close() {
		if (!drawer) return;
		saving = true;
		try {
			/** @type {Record<string, number>} */
			const denominations = {};
			for (const note of NOTES) {
				const n = Number(counts[note]);
				if (n > 0) denominations[note] = n;
			}
			const closed = await closeDrawer(tenantId, drawer.id, {
				...(byNotes ? { denominations } : { counted: fromCents(counted) }),
				note: closeNote.trim() || null
			});
			const diff = Number(closed.difference ?? 0);
			toastStore.success(
				diff === 0
					? t('Drawer closed. The count matches.')
					: t('Drawer closed {direction} {amount}.', {
							direction: diff > 0 ? t('over by') : t('short by'),
							amount: formatMoney(Math.abs(diff), currency)
						})
			);
			counts = {};
			countedTotal = '';
			closeNote = '';
			drawer = null;
			await loadDrawer();
		} catch (err) {
			toastStore.fromError(err);
		} finally {
			saving = false;
		}
	}

	/** @type {Record<string, string>} */
	const MOVES = {
		drop_to_bank: m('Taken to the bank'),
		paid_out: m('Paid out'),
		pay_in: m('Paid in')
	};
</script>

<svelte:head><title>{t('Cash drawer')} — Nuvyra</title></svelte:head>

<PageHeader
	eyebrow={t('Operate')}
	title={t('Cash drawer')}
	subtitle={t('Open the till with its float, and count it at the end of the day.')}
/>

{#if !allowed}
	<NoAccess what={t('the cash drawer')} />
{:else if error}
	<Alert tone="error">{error}</Alert>
{:else if loading}
	<Skeleton class="h-48 rounded-card" />
{:else if !accountingStore.setUp}
	<EmptyState
		title={t('The books are not set up yet')}
		description={t('The owner or a manager sets them up in Accounting.')}
	>
		{#snippet icon()}<Icon name="table" class="size-6" />{/snippet}
	</EmptyState>
{:else}
	{#if locations.length > 1}
		<div class="mb-5">
			<Select
				label={t('Branch')}
				bind:value={locationId}
				options={locations.map((l) => ({
					value: l.id,
					label: i18n.locale === 'ar' ? l.name_ar : l.name_en
				}))}
				class="w-64"
			/>
		</div>
	{/if}

	{#if !drawer}
		<Card padding="lg" class="max-w-md">
			<h2 class="text-sm font-medium text-fg">{t('The drawer is closed')}</h2>
			<p class="mt-1 text-sm text-fg-muted">
				{t('Count the change in the till and open it to take cash today.')}
			</p>
			<div class="mt-4 flex items-end gap-2">
				<Input
					type="number"
					min="0"
					step="0.01"
					label={t('Float')}
					bind:value={float}
					class="w-36"
				/>
				<Button loading={saving} onclick={open}>{t('Open drawer')}</Button>
			</div>
		</Card>
	{:else}
		<div class="grid gap-6 lg:grid-cols-2">
			<Card padding="lg">
				<div class="flex items-start justify-between gap-3">
					<div>
						<p class="text-xs text-fg-muted">{t('Should be in the till')}</p>
						<p class="text-3xl font-semibold tabular-nums">
							{formatMoney(drawer.expected, currency)}
						</p>
						<p class="mt-1 text-xs text-fg-muted">
							{t('Open since {time}', { time: formatDateTime(drawer.opened_at) })}
						</p>
					</div>
					<Badge tone="success">{t('Open')}</Badge>
				</div>
				<dl class="mt-4 grid grid-cols-2 gap-2 text-sm">
					<dt class="text-fg-muted">{t('Float')}</dt>
					<dd class="text-end tabular-nums">{formatMoney(drawer.opening_float, currency)}</dd>
					<dt class="text-fg-muted">{t('Cash sales')}</dt>
					<dd class="text-end tabular-nums">
						{formatMoney(drawer.totals.sale_payment ?? '0', currency)}
					</dd>
					<dt class="text-fg-muted">{t('Cash tips')}</dt>
					<dd class="text-end tabular-nums">{formatMoney(drawer.totals.tips ?? '0', currency)}</dd>
					<dt class="text-fg-muted">{t('Cash refunds')}</dt>
					<dd class="text-end tabular-nums">
						−{formatMoney(drawer.totals.sale_refund ?? '0', currency)}
					</dd>
				</dl>
				{#if drawer.movements.length}
					<ul class="mt-4 divide-y divide-line-subtle border-t border-line text-sm">
						{#each drawer.movements as movement (movement.id)}
							<li class="flex justify-between gap-3 py-2">
								<span>
									{t(MOVES[movement.kind] ?? movement.kind)}
									{#if movement.memo}<span class="text-xs text-fg-muted">
											· {movement.memo}</span
										>{/if}
								</span>
								<span class="tabular-nums">
									{movement.kind === 'pay_in' ? '' : '−'}{formatMoney(movement.amount, currency)}
								</span>
							</li>
						{/each}
					</ul>
				{/if}

				<div class="mt-5 flex flex-wrap items-end gap-2 border-t border-line-subtle pt-4">
					<Select
						label={t('Move cash')}
						bind:value={moveKind}
						options={[
							{ value: 'drop_to_bank', label: t('Take to the bank') },
							{ value: 'paid_out', label: t('Pay out an expense') },
							{ value: 'pay_in', label: t('Put cash in') }
						]}
						class="w-48"
					/>
					<Input
						type="number"
						min="0"
						step="0.01"
						label={t('Amount')}
						bind:value={moveAmount}
						class="w-28"
					/>
					{#if moveKind === 'paid_out'}
						<Select
							label={t('For')}
							bind:value={moveAccount}
							options={[{ value: '', label: t('Other expenses') }, ...expenseOptions]}
							class="w-48"
						/>
						<Input label={t('Note')} bind:value={moveMemo} class="w-40" />
					{/if}
					<Button variant="outline" loading={saving} onclick={move}>{t('Record')}</Button>
				</div>
			</Card>

			<Card padding="lg">
				<h2 class="text-sm font-medium text-fg">{t('Count and close')}</h2>
				<div class="mt-4 flex flex-col gap-4">
					<Input
						type="number"
						min="0"
						step="0.01"
						inputmode="decimal"
						label={t('Cash in the till')}
						bind:value={countedTotal}
						disabled={byNotes > 0}
						placeholder={byNotes ? fromCents(byNotes) : null}
					/>
					<MoreFields label={t('Count by notes and coins')} hint={t('adds them up for you')}>
						<div class="grid grid-cols-3 gap-3 sm:grid-cols-4">
							{#each NOTES as note (note)}
								<Input
									type="number"
									min="0"
									step="1"
									label={formatMoney(note, currency)}
									bind:value={counts[note]}
									inputmode="numeric"
								/>
							{/each}
						</div>
					</MoreFields>
				</div>
				<div class="mt-4 flex items-baseline justify-between border-t border-line pt-3 text-sm">
					<span class="text-fg-muted">{t('Counted')}</span>
					<span class="text-lg font-medium tabular-nums"
						>{formatMoney(fromCents(counted), currency)}</span
					>
				</div>
				<p class="mt-1 text-end text-xs text-fg-muted tabular-nums">
					{#if difference === 0}
						{t('Matches what should be there.')}
					{:else}
						{t('Difference: {amount}', { amount: formatMoney(fromCents(difference), currency) })}
					{/if}
				</p>
				{#if counted > 0 && difference !== 0}
					<Input label={t('Why is it different?')} bind:value={closeNote} class="mt-3" />
				{/if}
				<div class="mt-4 flex justify-end">
					<Button loading={saving} onclick={close}>{t('Close drawer')}</Button>
				</div>
			</Card>
		</div>
	{/if}

	{#if history.length}
		<section class="mt-8">
			<h2 class="mb-3 text-sm font-medium text-fg">{t('Earlier days')}</h2>
			<ul
				class="divide-y divide-line-subtle rounded-card border border-line bg-surface shadow-card"
			>
				{#each history.slice(0, 14) as day (day.id)}
					<li class="flex flex-wrap items-center justify-between gap-3 px-5 py-2.5 text-sm">
						<span>{formatDateTime(day.opened_at)}</span>
						<span class="flex items-center gap-3 tabular-nums">
							{formatMoney(day.counted_amount ?? '0', currency)}
							{#if Number(day.difference ?? 0) !== 0}
								<Badge tone={Number(day.difference) > 0 ? 'warning' : 'error'} size="sm">
									{Number(day.difference) > 0 ? '+' : ''}{formatMoney(
										day.difference ?? '0',
										currency
									)}
								</Badge>
							{/if}
						</span>
					</li>
				{/each}
			</ul>
		</section>
	{/if}
{/if}
