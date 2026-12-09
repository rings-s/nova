<script>
	/** A short list a tool returned: who is next, the gaps, the top services. */
	let { props, renderNode } = $props();
</script>

<section class="w-full rounded-card border border-line bg-surface shadow-card">
	<header
		class="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5 border-b border-line px-3.5 py-2.5"
	>
		<h3 class="text-sm font-medium text-fg">{props.title}</h3>
		{#if props.subtitle}<p class="text-xs text-fg-muted">{props.subtitle}</p>{/if}
	</header>
	<ul class="divide-y divide-line">
		{@render renderNode(props.rows)}
	</ul>
	{#if props.more}
		<p class="border-t border-line px-3.5 py-2 text-xs text-fg-muted">{props.more}</p>
	{/if}
</section>
