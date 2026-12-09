<script>
	/**
	 * A chapter's heading pair: an optional monospace chapter marker, one
	 * outcome-led 48 px statement, and a narrower 20 px support sentence
	 * 16 px below it. Medium weight with tight tracking; never bold.
	 *
	 * `size="feature"` is the 36 px capability heading used inside a chapter.
	 *
	 * @type {{
	 *   eyebrow?: string,
	 *   title: string,
	 *   subtitle?: string,
	 *   align?: 'start'|'center',
	 *   size?: 'section'|'feature',
	 *   inverse?: boolean,
	 *   level?: 'h2'|'h3',
	 *   class?: string
	 * }}
	 */
	let {
		eyebrow,
		title,
		subtitle,
		align = 'start',
		size = 'section',
		inverse = false,
		level = 'h2',
		class: className = ''
	} = $props();
</script>

<div class={[align === 'center' ? 'text-center' : 'text-start', className].join(' ')}>
	{#if eyebrow}
		<p
			class={[
				'mb-4 font-label text-xs tracking-[0.04em] uppercase sm:text-[13px]',
				inverse ? 'text-silver' : 'text-fg-muted'
			].join(' ')}
		>
			{eyebrow}
		</p>
	{/if}
	<svelte:element
		this={level}
		class={[
			size === 'feature' ? 'text-display-lg' : 'text-display-xl',
			inverse ? 'text-reverse' : 'text-fg'
		].join(' ')}
	>
		{title}
	</svelte:element>
	{#if subtitle}
		<p
			class={[
				'mt-4 max-w-[47.5rem] text-body-lg',
				inverse ? 'text-silver' : 'text-fg-muted',
				align === 'center' ? 'mx-auto' : ''
			].join(' ')}
		>
			{subtitle}
		</p>
	{/if}
</div>
