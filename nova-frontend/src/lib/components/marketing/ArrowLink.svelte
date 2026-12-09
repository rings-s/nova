<script>
	import Icon from '$lib/components/ui/Icon.svelte';

	/**
	 * The brief's secondary exploration: an orange text link with a small
	 * arrow on the same baseline. It names the next capability or resource
	 * ("Explore the queue"), never a vague "Learn more". Put it after a
	 * meaningful gap, not inline in a paragraph.
	 *
	 * @type {{
	 *   href: string,
	 *   inverse?: boolean,
	 *   class?: string,
	 *   children?: import('svelte').Snippet,
	 *   [key: string]: unknown
	 * }}
	 */
	let { href, inverse = false, class: className = '', children, ...rest } = $props();
</script>

<!-- eslint-disable svelte/no-navigation-without-resolve -- callers pass a resolved path -->
<a
	{href}
	class={[
		'group inline-flex items-center gap-1.5 rounded-sm text-base focus-ring transition-colors duration-base',
		inverse
			? 'text-brand-400 hover:text-brand-300'
			: 'text-accent hover:text-brand-600 active:text-brand-300',
		className
	].join(' ')}
	{...rest}
>
	{@render children?.()}
	<Icon
		name="arrow-right"
		class="size-4 transition-transform duration-base ease-out-premium group-hover:translate-x-0.5 rtl:rotate-180 rtl:group-hover:-translate-x-0.5"
	/>
</a>
<!-- eslint-enable svelte/no-navigation-without-resolve -->
