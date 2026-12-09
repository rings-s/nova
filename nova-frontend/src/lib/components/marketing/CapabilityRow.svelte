<script>
	/**
	 * One alternating capability chapter: an edited interface exhibit beside
	 * a chapter marker, a 36 px job-to-be-done heading, two or three compact
	 * sentences and one arrow link. `flip` swaps the sides, so consecutive
	 * rows alternate without a new card style each time. Stacks on a phone
	 * with the exhibit still full width.
	 *
	 * @type {{
	 *   label?: string,
	 *   title: string,
	 *   flip?: boolean,
	 *   exhibit: import('svelte').Snippet,
	 *   children?: import('svelte').Snippet,
	 *   link?: import('svelte').Snippet
	 * }}
	 */
	let { label, title, flip = false, exhibit, children, link } = $props();
</script>

<div class="grid items-center gap-10 md:grid-cols-2 md:gap-14 lg:gap-[6.75rem]">
	<div class={flip ? 'md:order-2' : ''}>
		{@render exhibit()}
	</div>
	<div class={['max-w-md', flip ? 'md:order-1' : ''].join(' ')}>
		{#if label}
			<p class="mb-4 font-label text-xs tracking-[0.04em] text-fg-muted uppercase sm:text-[13px]">
				{label}
			</p>
		{/if}
		<h3 class="text-display-lg text-fg">{title}</h3>
		<div class="mt-4 text-base leading-6 tracking-[-0.01em] text-fg-muted">
			{@render children?.()}
		</div>
		{#if link}
			<div class="mt-6">{@render link()}</div>
		{/if}
	</div>
</div>
