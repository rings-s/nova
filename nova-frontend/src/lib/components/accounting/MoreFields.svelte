<script>
	import { t } from '$lib/i18n/index.svelte.js';
	/**
	 * Fields most people never need, folded away under one line. Every
	 * accounting form shows only what it cannot do without; the rest has a
	 * sensible default and waits here.
	 */
	import Icon from '$lib/components/ui/Icon.svelte';

	/** @type {{ label?: string, hint?: string, open?: boolean, class?: string, children: import('svelte').Snippet }} */
	let { label, hint, open = false, class: className = '', children } = $props();
</script>

<details class={['group rounded-control border border-line', className].join(' ')} {open}>
	<summary
		class="flex min-h-11 cursor-pointer list-none items-center justify-between gap-4 px-4 text-sm font-medium text-fg focus-ring marker:content-none [&::-webkit-details-marker]:hidden"
	>
		<span>
			{label ?? t('More details')}
			<span class="font-normal text-fg-muted">· {hint ?? t('optional')}</span>
		</span>
		<Icon
			name="chevron-down"
			class="size-4 shrink-0 text-fg-muted transition-transform duration-fast group-open:rotate-180"
		/>
	</summary>
	<div class="flex flex-col gap-4 border-t border-line p-4">
		{@render children()}
	</div>
</details>
