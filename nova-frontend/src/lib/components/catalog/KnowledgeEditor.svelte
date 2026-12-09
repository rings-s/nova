<script>
	import { t } from '$lib/i18n/index.svelte.js';
	/**
	 * The business's FAQ for its AI assistant (ADR-0020), and a check of what the
	 * assistant would find for a question.
	 *
	 * - Prices, hours and services stay in the catalog, which the assistant
	 *   reads exactly; this is for what the records cannot say: parking, what to
	 *   bring, prayer-time closing, products.
	 * - Saving indexes it at once when the embedding model answers, otherwise
	 *   the worker does within minutes. The text is saved either way.
	 * - The check searches as staff do, so review comments can appear in it;
	 *   customers' assistants never see those.
	 */
	import {
		getKnowledgeDocument,
		saveKnowledgeDocument,
		searchKnowledge
	} from '../../api/knowledge.js';
	import { toastStore } from '../../stores/toast.svelte.js';
	import { errorMessage } from '../../utils/errors.js';
	import Button from '../ui/Button.svelte';
	import Card from '../ui/Card.svelte';
	import Input from '../ui/Input.svelte';
	import Skeleton from '../ui/Skeleton.svelte';
	import Textarea from '../ui/Textarea.svelte';

	/** @type {{ tenantId: string, businessId: string, canEdit?: boolean }} */
	let { tenantId, businessId, canEdit = false } = $props();

	const MAX_CHARS = 20000;

	let loading = $state(true);
	let body = $state('');
	let saved = $state('');
	let saving = $state(false);

	let question = $state('');
	let searching = $state(false);
	let hits = $state(/** @type {import('../../api/knowledge.js').KnowledgeHit[]|null} */ (null));
	let searchError = $state(/** @type {string|null} */ (null));

	$effect(() => {
		if (!tenantId || !businessId) return;
		let cancelled = false;
		loading = true;
		getKnowledgeDocument(tenantId, businessId)
			.then((doc) => {
				if (cancelled) return;
				body = doc.body;
				saved = doc.body;
			})
			.catch((err) => toastStore.fromError(err))
			.finally(() => {
				if (!cancelled) loading = false;
			});
		return () => {
			cancelled = true;
		};
	});

	async function save() {
		saving = true;
		try {
			const doc = await saveKnowledgeDocument(tenantId, businessId, body);
			body = doc.body;
			saved = doc.body;
			toastStore.success(t('Saved. The assistant answers from it within minutes.'));
		} catch (err) {
			toastStore.fromError(err);
		} finally {
			saving = false;
		}
	}

	/** @param {SubmitEvent} event */
	async function check(event) {
		event.preventDefault();
		if (!question.trim()) return;
		searching = true;
		searchError = null;
		try {
			hits = await searchKnowledge(tenantId, businessId, question.trim());
		} catch (err) {
			hits = null;
			searchError = errorMessage(err);
		} finally {
			searching = false;
		}
	}

	/** @param {string} kind */
	function kindLabel(kind) {
		return (
			{
				faq: t('FAQ'),
				business_description: t('About the business'),
				service_description: t('Service description'),
				review: t('Review (staff only)')
			}[kind] ?? kind
		);
	}
</script>

<div class="grid gap-6 lg:grid-cols-[minmax(0,1fr)_20rem]">
	<Card class="p-5">
		<h2 class="font-medium text-fg">{t('Answers for your assistant')}</h2>
		<p class="mt-1 text-sm text-fg-secondary">
			{t(
				'What customers ask that your services and hours do not answer: parking, what to bring, products, closing for prayer. One question and answer per paragraph. Prices and hours come from your catalog, exactly.'
			)}
		</p>
		{#if loading}
			<Skeleton class="mt-4 h-64 rounded-control" />
		{:else}
			<Textarea
				class="mt-4"
				rows={14}
				maxlength={MAX_CHARS}
				disabled={!canEdit}
				placeholder={t(
					'Parking: free parking behind the building.\n\nWhat should I bring? Nothing, we provide towels and gowns.'
				)}
				hint={t('{count} of {max} characters', { count: body.length, max: MAX_CHARS })}
				bind:value={body}
			/>
			{#if canEdit}
				<div class="mt-4 flex justify-end">
					<Button onclick={save} loading={saving} disabled={body === saved}>{t('Save')}</Button>
				</div>
			{/if}
		{/if}
	</Card>

	<Card class="p-5">
		<h2 class="font-medium text-fg">{t('Test a question')}</h2>
		<p class="mt-1 text-sm text-fg-secondary">
			{t('See what the assistant would find, closest first.')}
		</p>
		<form class="mt-4 flex flex-col gap-3" onsubmit={check}>
			<Input bind:value={question} placeholder={t('Is there parking?')} maxlength={500} />
			<Button type="submit" variant="outline" loading={searching}>{t('Search')}</Button>
		</form>
		{#if searchError}
			<p class="mt-3 text-sm text-fg-secondary">{searchError}</p>
		{:else if hits && hits.length === 0}
			<p class="mt-3 text-sm text-fg-secondary">
				{t('Nothing close enough. The assistant will say it does not know.')}
			</p>
		{:else if hits}
			<ul class="mt-3 flex flex-col gap-2">
				{#each hits as hit (hit.source_id + hit.content)}
					<li class="rounded-inset border border-line bg-surface-sunken p-3">
						<p class="font-label text-xs text-fg-muted">{kindLabel(hit.kind)} · {hit.title}</p>
						<p class="mt-1 line-clamp-4 text-sm whitespace-pre-line text-fg">{hit.content}</p>
					</li>
				{/each}
			</ul>
		{/if}
	</Card>
</div>
