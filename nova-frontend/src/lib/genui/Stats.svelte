<script>
	/** A row of figures a tool returned, under a title and its period. */
	let { props, renderNode } = $props();
</script>

<section class="w-full rounded-card border border-line bg-surface p-3.5 shadow-card">
	<header class="mb-2.5 flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
		<h3 class="text-sm font-medium text-fg">{props.title}</h3>
		{#if props.subtitle}<p class="text-xs text-fg-muted">{props.subtitle}</p>{/if}
	</header>
	<dl class="grid grid-cols-2 gap-2 sm:grid-cols-3">
		{@render renderNode(props.items)}
	</dl>
</section>
