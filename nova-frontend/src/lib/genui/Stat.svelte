<script>
	let { props } = $props();
</script>

<div class="min-w-0 rounded-inset bg-surface-sunken px-3 py-2">
	<dt class="truncate text-xs text-fg-muted">{props.label}</dt>
	<dd class="mt-0.5 truncate text-base font-semibold text-fg tabular-nums" dir="auto">
		{props.value}
	</dd>
</div>
