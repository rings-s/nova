# Nuvyra design system

"Sculptural business momentum": a brisk, assured style that makes operations software feel tangible. Mostly white and cool pale gray, extra-bold Inter titles with tight tracking, one orange used as an instrument, and a blue-black band for the conversion pause and the footer. The tokens live in `src/routes/layout.css`; this file says how to use them.

## Rules

- **Orange is an instrument, not a canvas.** `brand-600` (#ff3d00) is for primary actions, arrow links and proof figures. Hover lightens to `brand-400`, pressed settles on `brand-500`. As text on white use `text-accent` (`brand-700`, 4.7:1), never raw `brand-600` (3.5:1).
- **English titles are extra bold; card headings are not.** `text-display-2xl|xl|lg` (72/48/36 px at desktop: hero, section and feature titles) carry weight 800 with tracking -0.035/-0.03/-0.025em. `text-display-md` (24 px card headings) stays at 500, one clear step down. This is the user's choice over the brief's weight 500 (2026-11-27). Don't add `font-*` or `tracking-*` classes to them. Arabic keeps its own weights (Alexandria 700, Plex 600) and no tracking (`:lang(ar)` in layout.css).
- **Surfaces stay nearly flat.** Separate chapters with whitespace and a change of band before adding containers. A white tile on the pale band needs no border and no shadow. `shadow-card` is a 1 px, 4 % lift; save `shadow-raised` for floating fragments and dropdowns.
- **Corners are rounded rectangles, not capsules:** `rounded-control` 10 px (buttons, inputs), `rounded-inset` 8 px (an action inside a field shell), `rounded-card` 12 px (cards, media), `rounded-panel` 16 px (modals, the stage), `rounded-md` 6 px (pricing plan cards). Pills (`rounded-full`) are for status badges only.
- **Two type pauses, both scoped.** `font-label` (Space Mono, uppercase, ~12 px) is for chapter markers and eyebrows. `font-quote` (DM Serif Display, `text-quote`) is for customer testimony only. Neither goes on paragraphs, navigation or ordinary headings.

## Surfaces

| Token               | Light   | Dark    | Use                                                        |
| ------------------- | ------- | ------- | ---------------------------------------------------------- |
| `bg-canvas`         | #ffffff | #000710 | page                                                       |
| `bg-surface`        | #ffffff | #15191e | tiles, header, popovers                                    |
| `bg-surface-sunken` | #f3f3f7 | #070d16 | the pale band: grouped chapters, the dashboard field, auth |
| `bg-surface-muted`  | #ebebf1 | #20252c | hover fills, tracks, neutral chips                         |
| `bg-band`           | #000710 | #0b111a | the night band (`Section tone="dark"`)                     |
| `bg-night`          | #000710 | #000710 | the footer and the announcement strip, in both themes      |

The fixed neutrals `ink`, `reverse`, `silver` and `gray-link` are for text on the night band, where the theme must not flip it.

## Marketing components (`src/lib/components/marketing`)

| Component        | Recipe                                                                                                                          |
| ---------------- | ------------------------------------------------------------------------------------------------------------------------------- |
| `Container`      | Gutters of 16, 24 and 72 px. `md` holds 760 px of centered copy, `lg` the 1080 px editorial rows, `xl` the 1296 px grid.        |
| `Section`        | `tone` is `canvas`, `sunken` or `dark`. `padding` is `default` (80 px), `tight`, `band` (160 px, for the night band) or `none`. |
| `SectionHeading` | A mono marker, a 48 px statement and a 20 px support line. `size="feature"` gives 36 px.                                        |
| `ArrowLink`      | An orange text link with an arrow. It names the next thing, never "Learn more".                                                 |
| `EmailStart`     | A work-email field with an inset action in one 58 px shell. It only carries the address to `/register?email=`.                  |
| `ProductStage`   | The first screen's exhibit: a slab in perspective, a phone and faint orange marks, with `HeroPreview` floating above.           |
| `CapabilityRow`  | An `Exhibit` beside a marker, a 36 px heading, body copy and one `ArrowLink`. `flip` alternates the side.                       |
| `Exhibit`        | A 12 px pale backing for two or three floating white UI fragments. It is decorative and `aria-hidden`.                          |

## Page flow

The flow runs: promise and stage → trust → audience → alternating capabilities → tiles → proof as typography (label, orange figure, explanation; no cards) → steps → one night-band invitation → footer.

- **Pricing** opens with a centered 48 px heading on the pale band and gives every plan card equal footing (no elevated "recommended" card). The FAQ is ruled rows. The page ends into the footer with no extra sales band.
- **Testimony** (a portrait beside a serif quote) is in the system but not used yet. It returns when there is a real customer to quote. Never invent one.

## Accessibility notes

- White text on #ff3d00 is 3.5:1. That passes for large text and UI components but not for 14 px labels, so the primary buttons are below AA. That is the brief's choice. To fix it, change `primary` in `ui/Button.svelte` to `bg-brand-700`.
- The focus ring is a 2 px orange outline with a 2 px offset (`focus-ring`). The inset email action uses a blue ring, so it stays visible against the orange.
