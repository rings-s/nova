<script>
	/**
	 * Marketing-only vertical rhythm wrapper. Never used under /app.
	 *
	 * Tones are the brief's three level-0 surfaces: the white canvas, the
	 * pale band (#f3f3f7, which gathers related content into one chapter),
	 * and the night band (a decisive change of tone for a conversion pause).
	 * Let whitespace and a change of band separate chapters before reaching
	 * for a container.
	 *
	 * `padding` is a mutually-exclusive class set rather than a `class`
	 * override, deliberately — two conflicting Tailwind padding utilities on
	 * the same element have equal specificity, so which one wins depends on
	 * Tailwind's generated stylesheet order, not source order.
	 *
	 *   default  80 px chapters        tight  48–56 px
	 *   band     160 px (night band)   none
	 *
	 * @type {{
	 *   tone?: 'canvas'|'sunken'|'dark',
	 *   padding?: 'default'|'tight'|'band'|'none',
	 *   class?: string,
	 *   children?: import('svelte').Snippet,
	 *   [key: string]: unknown
	 * }}
	 */
	let { tone = 'canvas', padding = 'default', class: className = '', children, ...rest } = $props();

	const toneClasses = {
		canvas: 'bg-canvas',
		sunken: 'bg-surface-sunken',
		// Fixed reverse text: the band is dark in both themes.
		dark: 'bg-band text-reverse'
	};

	const paddingClasses = {
		default: 'py-16 sm:py-20',
		tight: 'py-12 sm:py-14',
		band: 'py-24 sm:py-32 lg:py-40',
		none: ''
	};
</script>

<section
	class={[
		'relative isolate overflow-hidden',
		paddingClasses[padding],
		toneClasses[tone],
		className
	].join(' ')}
	{...rest}
>
	{@render children?.()}
</section>
