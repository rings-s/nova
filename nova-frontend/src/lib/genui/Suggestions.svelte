<script>
	import { getTriggerAction } from '@openuidev/svelte-lang';
	let { props } = $props();
	const trigger = getTriggerAction();
</script>

<div class="flex flex-wrap gap-2">
	{#each props.items as item (item)}
		<button
			type="button"
			class="rounded-full border border-line bg-surface px-3 py-1 text-[13px] text-fg-secondary focus-ring transition-colors duration-fast hover:border-line-strong hover:text-fg"
			onclick={() => trigger(item, undefined, { type: 'suggest', params: { text: item } })}
		>
			{item}
		</button>
	{/each}
</div>
