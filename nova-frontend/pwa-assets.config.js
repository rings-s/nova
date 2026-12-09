import { defineConfig, minimal2023Preset } from '@vite-pwa/assets-generator/config';

/**
 * The installed app's icons, generated from the brand mark at build time (and
 * on request under `vite dev`) by `SvelteKitPWA({ pwaAssets })` in
 * vite.config.js: 64/192/512 px, a 512 px maskable icon, the 180 px
 * apple-touch-icon and favicon.ico. The source is the same SVG the tab uses as
 * its favicon, which is the navbar's `Logo.svelte` mark with the brand tokens
 * written out, so keep the two in step. Nothing generated is committed.
 */
export default defineConfig({
	headLinkOptions: { preset: '2023' },
	preset: minimal2023Preset,
	images: ['src/lib/assets/favicon.svg']
});
