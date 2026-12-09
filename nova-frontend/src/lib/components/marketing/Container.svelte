<script>
	/**
	 * Marketing content width, with the brief's gutters: 16 px on a phone,
	 * 24 px on a tablet, 72 px from desktop.
	 *
	 *   md  760 px of centered copy (section descriptions, short conversions)
	 *   lg  1080 px editorial rows (two 486 px columns and a 108 px gap)
	 *   xl  1296 px main grid at 1440 px; media may bleed past it
	 *
	 * @type {{
	 *   size?: 'md'|'lg'|'xl',
	 *   class?: string,
	 *   children?: import('svelte').Snippet,
	 *   [key: string]: unknown
	 * }}
	 */
	let { size = 'lg', class: className = '', children, ...rest } = $props();

	const sizeClasses = {
		md: 'max-w-[calc(47.5rem+2*var(--gutter))]',
		lg: 'max-w-[calc(67.5rem+2*var(--gutter))]',
		xl: 'max-w-[calc(81rem+2*var(--gutter))]'
	};
</script>

<div
	class={[
		'mx-auto w-full px-(--gutter) [--gutter:1rem] sm:[--gutter:1.5rem] lg:[--gutter:4.5rem]',
		sizeClasses[size],
		className
	].join(' ')}
	{...rest}
>
	{@render children?.()}
</div>
