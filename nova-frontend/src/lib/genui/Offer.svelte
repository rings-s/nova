<script>
	/**
	 * A held slot. Pressing the button is the only confirmation the agent
	 * books on (ADR-0015): it fires `confirm_hold` with the hold's token, which
	 * only the host's `onAction` ever reads.
	 */
	import { getTriggerAction, getIsStreaming } from '@openuidev/svelte-lang';
	import Button from '$lib/components/ui/Button.svelte';
	let { props } = $props();
	const trigger = getTriggerAction();
	const streaming = getIsStreaming();
</script>

<div
	class="flex w-full flex-wrap items-center justify-between gap-3 rounded-card border border-emerald-500/30 bg-emerald-50/70 px-3.5 py-3 text-sm dark:bg-emerald-500/10"
>
	<div>
		<p class="font-medium text-fg">{props.time}</p>
		<p class="text-xs text-fg-muted">{props.detail}</p>
	</div>
	{#if props.confirmLabel}
		<Button
			size="sm"
			disabled={streaming()}
			onclick={() =>
				trigger(props.time, undefined, {
					type: 'confirm_hold',
					params: { token: props.token, time: props.time }
				})}>{props.confirmLabel}</Button
		>
	{/if}
</div>
