<script>
	/**
	 * @type {{
	 *   variant?: 'primary'|'secondary'|'outline'|'ghost'|'danger'|'danger-ghost'|'inverse'|'outline-inverse',
	 *   size?: 'sm'|'md'|'lg'|'icon'|'icon-sm',
	 *   type?: 'button'|'submit'|'reset',
	 *   href?: string|null,
	 *   disabled?: boolean,
	 *   loading?: boolean,
	 *   fullWidth?: boolean,
	 *   onclick?: (event: MouseEvent) => void,
	 *   children?: import('svelte').Snippet,
	 *   class?: string,
	 *   [key: string]: unknown
	 * }}
	 */
	let {
		variant = 'primary',
		size = 'md',
		type = 'button',
		href = null,
		disabled = false,
		loading = false,
		fullWidth = false,
		onclick,
		children,
		class: className = '',
		...rest
	} = $props();

	/*
	 * One emphasis ladder: primary (action orange, the page's main action) >
	 * secondary (ink) > outline > ghost. Flat fills, no inner highlights: the
	 * orange does the work. Hover lightens to brand-400, pressed settles on
	 * brand-500. `inverse`/`outline-inverse` are the same two steps for a
	 * button on the night band.
	 */
	const variantClasses = {
		primary:
			'border border-brand-600 bg-brand-600 text-reverse hover:border-brand-400 hover:bg-brand-400 active:border-brand-500 active:bg-brand-500',
		secondary:
			'border border-ink bg-ink text-reverse hover:bg-ink/85 dark:border-reverse dark:bg-reverse dark:text-ink dark:hover:bg-white',
		outline:
			'border border-line-strong bg-surface text-fg hover:border-fg-subtle hover:bg-surface-muted',
		ghost: 'text-fg-secondary hover:bg-surface-muted hover:text-fg',
		danger: 'border border-red-600 bg-red-600 text-white hover:bg-red-700',
		// A destructive action that isn't the row's main action (Remove, Revoke).
		'danger-ghost':
			'text-red-600 hover:bg-red-50 hover:text-red-700 dark:text-red-400 dark:hover:bg-red-500/10 dark:hover:text-red-300',
		inverse: 'border border-reverse bg-reverse text-ink hover:bg-white',
		'outline-inverse': 'border border-white/30 text-reverse hover:border-white/60 hover:bg-white/5'
	};

	// Heights 32 / 40 / 48: every control in a row lines up with an Input (40).
	// The 48 px standalone action is set in regular weight, per the brief.
	const sizeClasses = {
		sm: 'h-8 px-3 text-[13px] font-medium gap-1.5',
		md: 'h-10 px-4 text-sm font-medium gap-2',
		lg: 'h-12 px-5 text-sm gap-2',
		// Square, for an icon-only button — give it an aria-label.
		icon: 'size-10',
		'icon-sm': 'size-8'
	};

	let classes = $derived(
		[
			'relative inline-flex shrink-0 select-none items-center justify-center rounded-control whitespace-nowrap',
			'transition-[background-color,border-color,color] duration-base ease-out-premium',
			'focus-ring',
			'disabled:pointer-events-none disabled:opacity-50',
			variantClasses[variant],
			sizeClasses[size],
			fullWidth ? 'w-full' : '',
			className
		].join(' ')
	);
</script>

{#if href && !disabled}
	<!-- `href` is an opaque prop forwarded from the caller — it may be an
	     internal route or an external URL, so it can't be checked against
	     SvelteKit's resolve() here. A caller linking to one of this app's own
	     routes should pass an already-resolved path. -->
	<!-- eslint-disable-next-line svelte/no-navigation-without-resolve -->
	<a {href} class={classes} {...rest}>
		{@render children?.()}
	</a>
{:else}
	<button
		{type}
		disabled={disabled || loading}
		aria-busy={loading || undefined}
		class={classes}
		{onclick}
		{...rest}
	>
		{#if loading}
			<svg class="size-4 animate-spin" viewBox="0 0 24 24" fill="none" aria-hidden="true">
				<circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="3" />
				<path
					class="opacity-90"
					fill="currentColor"
					d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"
				/>
			</svg>
		{/if}
		{@render children?.()}
	</button>
{/if}
