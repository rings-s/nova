<script>
	/**
	 * An edited interface exhibit: a 12 px cool pale backing with a few white
	 * product fragments floating on it (pass them as children). Show the one
	 * useful slice of a workflow at a realistic scale, never a whole screen
	 * shrunk to illegibility. Decorative copies of real UI, so hidden from
	 * assistive tech: the adjacent copy says what it shows.
	 *
	 * @type {{ class?: string, children?: import('svelte').Snippet }}
	 */
	let { class: className = '', children } = $props();
</script>

<div
	class={[
		'exhibit relative isolate flex aspect-[486/358] w-full items-center justify-center overflow-hidden rounded-card p-6 sm:p-10',
		className
	].join(' ')}
	aria-hidden="true"
>
	{@render children?.()}
</div>

<style>
	.exhibit {
		background:
			radial-gradient(80% 70% at 85% 100%, rgb(255 89 0 / 0.06), transparent 70%),
			linear-gradient(160deg, #eef0f5 0%, #e4e8f0 100%);
	}
	:global(.dark) .exhibit {
		background:
			radial-gradient(80% 70% at 85% 100%, rgb(255 89 0 / 0.08), transparent 70%),
			linear-gradient(160deg, #161b22 0%, #0d1219 100%);
	}
</style>
