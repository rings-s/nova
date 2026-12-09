<script>
	/** Root of every program: the assistant's answer, stacked. */
	let { props, renderNode } = $props();
</script>

<div class="flex w-full max-w-[85%] flex-col items-start gap-2">
	{@render renderNode(props.children)}
</div>
