<script>
	import { t } from '$lib/i18n/index.svelte.js';
	import HeroPreview from './HeroPreview.svelte';

	/**
	 * The first screen's product exhibit (the brief's "sculptural product
	 * stage"): a large off-white slab lying in perspective, entering from the
	 * end edge and running past it and the bottom of the hero; a dark phone
	 * resting on it with a booking confirmation; faint orange technical marks
	 * drawn on its surface; and the live day sheet (HeroPreview) floating
	 * above it with a soft contact shadow. A warm, low-opacity orange wash
	 * lights the lower stage.
	 *
	 * All of it is decoration (`aria-hidden`); the headline beside it carries
	 * the meaning. Mirrored for Arabic through `--dir-sign`, so the stage
	 * always enters from the end edge. Every motion stops under
	 * `prefers-reduced-motion` (routes/layout.css).
	 */

	// A fixed QR-like pattern: 9×9, the three finder corners plus a scatter.
	const QR = Array.from({ length: 81 }, (_, i) => {
		const x = i % 9;
		const y = Math.floor(i / 9);
		/** @param {number} cx @param {number} cy */
		const corner = (cx, cy) => x >= cx && x < cx + 3 && y >= cy && y < cy + 3;
		if (corner(0, 0) || corner(6, 0) || corner(0, 6)) return true;
		return (x * 7 + y * 13 + x * y) % 5 < 2;
	});
</script>

<div class="stage" aria-hidden="true">
	<div class="wash"></div>

	<div class="slab-space">
		<div class="slab">
			<!-- Technical marks on the slab's surface: thin lines, plus signs, one dot. -->
			<svg class="marks" viewBox="0 0 800 520" fill="none" preserveAspectRatio="none">
				<path class="trace" d="M40 420 H300 L360 360 H620" />
				<path class="trace trace-b" d="M120 90 V240 L180 300 H760" />
				<path d="M40 470 H760" class="rule" />
				<path d="M520 40 V500" class="rule" />
				{#each [[300, 420], [620, 360], [120, 90], [760, 300], [520, 140]] as [x, y] (`${x}-${y}`)}
					<path d={`M${x - 7} ${y} H${x + 7} M${x} ${y - 7} V${y + 7}`} class="plus" />
				{/each}
				<circle cx="360" cy="360" r="5" class="dot" />
			</svg>

			<!-- The phone, lying on the slab, with what the customer received. -->
			<div class="phone">
				<div class="phone-screen">
					<div class="flex items-center justify-between px-1 text-[9px] text-white/50">
						<span>9:41</span>
						<span class="h-1.5 w-8 rounded-full bg-white/20"></span>
					</div>
					<div class="mt-4 rounded-[10px] bg-white/[0.07] p-3">
						<p class="text-[11px] font-medium text-white">{t('Booking confirmed')}</p>
						<p class="mt-1 text-[10px] leading-4 text-white/60">
							{t('Thu 10:30 · Signature facial')}
						</p>
						<div class="qr mt-3">
							{#each QR as on, i (i)}
								<span class={on ? 'bg-white' : ''}></span>
							{/each}
						</div>
					</div>
					<div
						class="mt-3 flex items-center justify-between rounded-[10px] bg-white/[0.07] px-3 py-2"
					>
						<span class="text-[10px] text-white/60">{t('Deposit')}</span>
						<span class="text-[11px] font-medium text-brand-400">{t('Paid')}</span>
					</div>
				</div>
			</div>
		</div>
	</div>

	<!-- The live product plane, floating above the slab. -->
	<div class="plane">
		<div class="contact"></div>
		<HeroPreview />
	</div>
</div>

<style>
	.stage {
		position: relative;
		height: 34rem;
		/* Run past the end gutter and out of the hero, like an object too big for the frame. */
		margin-inline-end: calc(-1 * var(--gutter, 1rem) - 6rem);
	}
	@media (min-width: 1024px) {
		.stage {
			height: 46rem;
			margin-block-end: -8rem;
		}
	}

	.wash {
		position: absolute;
		inset: 35% -10% -25% -10%;
		background: var(--gradient-glow-1);
		filter: blur(8px);
	}

	.slab-space {
		position: absolute;
		inset: 0;
		perspective: 2200px;
		perspective-origin: 30% 0%;
	}
	.slab {
		position: absolute;
		inset-block-start: 26%;
		inset-inline-start: 2%;
		width: 125%;
		height: 92%;
		border-radius: 2.5rem;
		background: var(--gradient-slab);
		transform: rotateX(56deg) rotateZ(calc(-26deg * var(--dir-sign, 1)));
		transform-origin: 50% 0%;
		transform-style: preserve-3d;
		/* A bevelled edge (the slab's thickness) and a very soft contact shadow. */
		box-shadow:
			inset 0 2px 0 rgb(255 255 255 / 0.95),
			0 0 0 1px rgb(66 87 138 / 0.1),
			0 22px 0 -1px #dde0e8,
			0 24px 0 -1px #c9cdd8,
			0 70px 90px -30px rgb(21 25 30 / 0.28);
		animation: slab-in 1.4s var(--ease-out-premium) 0.1s both;
	}
	:global(.dark) .slab {
		box-shadow:
			inset 0 1px 0 rgb(255 255 255 / 0.08),
			0 14px 0 -2px #0a0e14,
			0 16px 0 -2px rgb(255 89 0 / 0.25),
			0 60px 80px -30px rgb(0 0 0 / 0.7);
	}
	@keyframes slab-in {
		from {
			opacity: 0;
			transform: translateY(80px) rotateX(62deg) rotateZ(calc(-30deg * var(--dir-sign, 1)));
		}
	}

	.marks {
		position: absolute;
		inset: 0;
		width: 100%;
		height: 100%;
		opacity: 0.55;
	}
	:global([dir='rtl']) .marks {
		transform: scaleX(-1);
	}
	.marks .trace {
		stroke: var(--color-brand-600);
		stroke-width: 1.25;
		stroke-dasharray: 6 10;
		animation: trace 30s linear infinite;
	}
	.marks .trace-b {
		animation-duration: 42s;
		animation-direction: reverse;
	}
	@keyframes trace {
		to {
			stroke-dashoffset: -480;
		}
	}
	.marks .rule {
		stroke: rgb(66 87 138 / 0.18);
		stroke-width: 1;
	}
	.marks .plus {
		stroke: var(--color-brand-600);
		stroke-width: 1.5;
		opacity: 0.7;
	}
	.marks .dot {
		fill: var(--color-brand-600);
	}

	.phone {
		position: absolute;
		inset-block-start: 8%;
		inset-inline-start: 31%;
		width: 11.5rem;
		height: 22rem;
		padding: 0.5rem;
		border-radius: 1.9rem;
		background: linear-gradient(150deg, #2a3038 0%, #15191e 40%, #0b0e12 100%);
		/* A narrow orange reflection along one edge, a deep shadow on the slab. */
		box-shadow:
			inset 0 0 0 1px rgb(255 255 255 / 0.08),
			inset 2px 0 0 rgb(255 89 0 / 0.55),
			-18px 26px 40px -10px rgb(21 25 30 / 0.35);
		transform: translateZ(2px) rotateZ(calc(8deg * var(--dir-sign, 1)));
	}
	.phone-screen {
		height: 100%;
		border-radius: 1.45rem;
		background: #0b0f15;
		padding: 0.75rem;
	}
	.qr {
		display: grid;
		grid-template-columns: repeat(9, 1fr);
		gap: 2px;
		width: 4.5rem;
	}
	.qr span {
		aspect-ratio: 1;
		border-radius: 1px;
	}

	.plane {
		position: absolute;
		inset-block-start: 4%;
		inset-inline-start: 0;
		width: min(34rem, 82%);
		animation: plane-float 9s ease-in-out 2.4s infinite alternate;
	}
	.contact {
		position: absolute;
		inset-inline: 12% 6%;
		inset-block-end: -3.5rem;
		height: 3rem;
		border-radius: 50%;
		background: radial-gradient(closest-side, rgb(21 25 30 / 0.22), transparent);
		filter: blur(6px);
	}
	@keyframes plane-float {
		to {
			translate: 0 -8px;
		}
	}

	@media (max-width: 639px) {
		.stage {
			height: 30rem;
			margin-inline-end: calc(-1 * var(--gutter, 1rem) - 2rem);
		}
		.plane {
			width: 92%;
		}
		.phone {
			inset-inline-start: 40%;
			width: 9rem;
			height: 17rem;
		}
	}

	/*
	 * Tablet (md to lg): the hero's promise is centered above the stage, so
	 * the stage centers under it, running off both edges evenly instead of
	 * only the end one, with the day sheet in the middle.
	 */
	@media (min-width: 768px) and (max-width: 1023.98px) {
		.stage {
			margin-inline: calc(-1 * var(--gutter, 1.5rem));
		}
		.plane {
			inset-inline: 0;
			margin-inline: auto;
			width: min(34rem, 76%);
		}
		.slab {
			inset-inline-start: -8%;
		}
	}
</style>
