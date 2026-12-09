<script>
	let { props } = $props();
</script>

<li class="flex items-center justify-between gap-3 px-3.5 py-2 text-sm">
	<div class="min-w-0">
		<p class="truncate font-medium text-fg" dir="auto">{props.title}</p>
		{#if props.detail}<p class="truncate text-xs text-fg-secondary" dir="auto">
				{props.detail}
			</p>{/if}
	</div>
	{#if props.meta}<p class="shrink-0 text-xs text-fg-muted" dir="auto">{props.meta}</p>{/if}
</li>
