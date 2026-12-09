<script>
	import { t } from '$lib/i18n/index.svelte.js';
	/**
	 * The accounting area (docs/16): the business's own books. Reading needs
	 * `view_financials`; until the books are set up, the owner or a manager
	 * (`manage_bookkeeping`) sees the setup form and everyone else a note.
	 */
	import { tenantStore } from '$lib/stores/tenant.svelte.js';
	import { businessStore } from '$lib/stores/business.svelte.js';
	import { accessStore } from '$lib/stores/access.svelte.js';
	import { accountingStore } from '$lib/stores/accounting.svelte.js';
	import { errorMessage } from '$lib/utils/errors.js';

	import AccountingNav from '$lib/components/accounting/AccountingNav.svelte';
	import SetupBooks from '$lib/components/accounting/SetupBooks.svelte';
	import Alert from '$lib/components/ui/Alert.svelte';
	import EmptyState from '$lib/components/ui/EmptyState.svelte';
	import Icon from '$lib/components/ui/Icon.svelte';
	import NoAccess from '$lib/components/ui/NoAccess.svelte';
	import PageHeader from '$lib/components/ui/PageHeader.svelte';
	import Skeleton from '$lib/components/ui/Skeleton.svelte';

	let { children } = $props();

	let tenantId = $derived(tenantStore.activeTenantId);
	let businessId = $derived(businessStore.activeBusinessId);
	let allowed = $derived(accessStore.can('view_financials'));
	let canKeep = $derived(accessStore.can('manage_bookkeeping'));

	let loadError = $state(/** @type {string|null} */ (null));
	let ready = $state(false);

	/** @param {boolean} [force] */
	async function load(force = false) {
		if (!tenantId || !businessId || !allowed) return;
		loadError = null;
		try {
			await accountingStore.load(tenantId, businessId, { full: true, force });
		} catch (err) {
			loadError = errorMessage(err);
		} finally {
			ready = true;
		}
	}

	$effect(() => {
		if (tenantId && businessId && allowed) load();
	});
</script>

<svelte:head><title>{t('Accounting')} — Nuvyra</title></svelte:head>

<PageHeader
	eyebrow={t('Business')}
	title={t('Accounting')}
	subtitle={t('Your books: sales, expenses, VAT and the statements, kept as you work.')}
/>

{#if !accessStore.loaded}
	<Skeleton class="h-40 rounded-card" />
{:else if !allowed}
	<NoAccess what={t('the books')} />
{:else if !businessId}
	<EmptyState title={t('Create your business first')}>
		{#snippet icon()}<Icon name="building" class="size-6" />{/snippet}
	</EmptyState>
{:else if loadError}
	<Alert tone="error">{loadError}</Alert>
{:else if !ready}
	<Skeleton class="h-40 rounded-card" />
{:else if !accountingStore.setUp}
	{#if canKeep && tenantId}
		<SetupBooks {tenantId} {businessId} ondone={() => load(true)} />
	{:else}
		<EmptyState
			title={t('The books are not set up yet')}
			description={t('The owner or a manager sets them up here.')}
		>
			{#snippet icon()}<Icon name="table" class="size-6" />{/snippet}
		</EmptyState>
	{/if}
{:else}
	<AccountingNav />
	{@render children?.()}
{/if}
