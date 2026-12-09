<script>
	/**
	 * The Nuvyra brand mark: the action orange square with the white N, and
	 * the wordmark in ink. Inline (not the static favicon file) so it reads
	 * the live brand token from layout.css; `src/lib/assets/favicon.svg` is
	 * the same mark with the color written out, so keep the two in step.
	 *
	 * @type {{
	 *   variant?: 'full'|'mark',
	 *   inverse?: boolean,
	 *   class?: string
	 * }}
	 */
	let { variant = 'full', inverse = false, class: className = '' } = $props();
</script>

<span class={['inline-flex items-center gap-2', className].join(' ')}>
	<svg width="28" height="28" viewBox="0 0 32 32" fill="none" aria-hidden="true" class="shrink-0">
		<rect width="32" height="32" rx="8" fill="var(--color-brand-600)" />
		<rect x="6" y="6" width="5" height="20" rx="1" fill="white" />
		<rect x="21" y="6" width="5" height="20" rx="1" fill="white" />
		<polygon points="11,6 16,6 26,26 21,26" fill="white" />
	</svg>
	{#if variant === 'full'}
		<span
			class={[
				'text-[1.1875rem] font-semibold tracking-[-0.03em]',
				inverse ? 'text-reverse' : 'text-fg'
			].join(' ')}>Nuvyra</span
		>
	{/if}
</span>
