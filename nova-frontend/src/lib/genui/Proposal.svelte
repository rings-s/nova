<script>
	import Icon from '$lib/components/ui/Icon.svelte';
	let { props } = $props();
</script>

<div class="w-full rounded-card border border-line bg-surface p-3.5 shadow-card">
	<div class="flex items-start gap-2">
		<Icon name="zap" class="mt-0.5 size-4 shrink-0 text-accent" />
		<div class="min-w-0">
			<p class="text-sm font-semibold text-fg">{props.title}</p>
			<p class="mt-1 text-[13px] text-fg-secondary">{props.rationale}</p>
			<p class="mt-2 text-xs text-fg-muted">{props.basis}</p>
		</div>
	</div>
	<p class="mt-2 text-xs text-fg-subtle">{props.note}</p>
</div>
