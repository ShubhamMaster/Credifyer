# Theming guide

Everything visual in Credifyer is controlled from **one file**:

```
frontend/src/styles/tokens.css
```

No component contains a raw colour, spacing value, radius, shadow, font size or
animation timing. They all resolve to a token. That is what makes the whole
application re-themeable from a single place.

---

## The two layers

The file is deliberately split in two, and the separation is the entire point.

### Layer 1 — primitives

A raw palette. Context-free, named after what they *are*.

```css
--cf-indigo-600: #4f46e5;
--cf-slate-200:  #e2e8f0;
--cf-emerald-600:#059669;
```

**These never appear in a component.** They exist only to be pointed at.

### Layer 2 — semantics

Role names. Named after what they are *for*.

```css
--color-primary:   var(--cf-indigo-600);
--surface-default: var(--cf-slate-0);
--text-muted:      var(--cf-slate-500);
--color-success:   var(--cf-emerald-600);
```

**Components may only use these.**

Because a card says `background: var(--surface-default)` rather than
`background: #ffffff`, changing what "surface" means changes every card, modal,
panel and dropdown at once — with no component edits.

---

## Re-theming

### Swap to a bundled palette

Two alternates ship in `tokens.css`. Add the attribute in `index.html`:

```html
<html data-palette="trust-blue">     <!-- institutional blue -->
<html data-palette="teal-graphite">  <!-- teal + graphite -->
```

Or at runtime, which persists across reloads:

```ts
import { applyPalette } from '@/theme/theme'
applyPalette('trust-blue')
```

Only Layer 2 is repointed. Nothing else changes.

### Build your own

Add a block at the bottom of `tokens.css`:

```css
[data-palette="my-brand"] {
  --color-primary:       #b91c1c;
  --color-primary-hover: #991b1b;
  --color-primary-soft:  #fef2f2;
  --color-primary-border:#fecaca;

  --color-accent:        #ea580c;
  --color-accent-soft:   #fff7ed;

  --surface-canvas:      #fffaf9;
  --surface-selected:    #fef2f2;

  /* Channel triplets, for the translucent layers: focus ring, shadows. */
  --cf-rgb-primary: 185 28 28;
  --cf-rgb-accent:  234 88 12;

  --gradient-brand:      linear-gradient(135deg, #b91c1c 0%, #ea580c 100%);
  --gradient-brand-soft: linear-gradient(135deg, #fef2f2 0%, #fff7ed 100%);
}
```

Then register the name in `frontend/src/theme/theme.ts`:

```ts
export const PALETTES = ['indigo-violet', 'trust-blue', 'teal-graphite', 'my-brand'] as const
```

`--cf-rgb-*` must be updated alongside the hex values — the focus ring and
brand shadows are composed with `rgb(var(--cf-rgb-primary) / 0.32)`, so they
would otherwise keep the old hue.

---

## Token reference

| Group | Prefix | Notes |
| --- | --- | --- |
| Brand | `--color-primary-*`, `--color-accent-*` | solid / hover / active / soft / border |
| Surfaces | `--surface-*` | canvas, default, raised, sunken, muted, overlay, hover, selected |
| Text | `--text-*` | strong, default, muted, subtle, on-primary, link |
| Borders | `--border-*` | subtle, default, strong, focus |
| Status | `--color-{success,warning,danger,info,neutral}[-soft/-border/-text]` | maps to the verdict vocabulary |
| Typography | `--font-*`, `--text-*`, `--weight-*`, `--leading-*`, `--tracking-*` | 1.200 minor-third scale, 16px base |
| Spacing | `--space-*` | 4px grid: `--space-1` = 4px … `--space-32` = 128px |
| Radii | `--radius-*` | xs … 3xl, full |
| Elevation | `--shadow-*` | indigo-tinted; neutral grey looks muddy on a tinted canvas |
| Motion | `--duration-*`, `--ease-*`, `--transition-*` | see below |
| Layout | `--layout-*`, `--header-*`, `--control-*` | control heights keep buttons and inputs on one rhythm |
| Z-index | `--z-*` | named, so stacking order is never guessed |

---

## Status tones

The status tokens map **1:1 onto the backend verdict enum**, so a verdict
string becomes a colour with a lookup instead of a branch:

```tsx
import { VERDICTS, toneVars } from '@/theme/theme'

<div style={toneVars(VERDICTS[verdict].tone)}>
  {/* CSS inside now reads --tone-solid / --tone-soft / --tone-border / --tone-text */}
</div>
```

| Verdict | Tone | Reads as |
| --- | --- | --- |
| `verified` | success | emerald |
| `likely_authentic` | success | emerald |
| `inconclusive` | neutral | slate |
| `suspicious` | warning | amber |
| `likely_fake` | danger | rose |

Adding a verdict on the backend means adding it to `VERDICTS` in `theme.ts`;
TypeScript then flags every place that needs updating.

---

## Motion

Every keyframe and transition pulls its timing from a token:

```css
--duration-fast:       140ms;
--duration-normal:     220ms;
--duration-deliberate: 800ms;  /* verdict reveal, score ring */
--ease-out:    cubic-bezier(0.22, 1, 0.36, 1);
--ease-spring: cubic-bezier(0.34, 1.56, 0.64, 1);
```

Nothing hardcodes its own duration. That has one important consequence:

```css
@media (prefers-reduced-motion: reduce) {
  :root {
    --duration-fast: 0.01ms;
    /* … */
  }
}
```

Collapsing the duration tokens disables **every** animation in the application
at once. `animations.css` additionally stops infinite decorative loops
outright — a shimmer running at 0.01ms would strobe.

JavaScript-driven timings stay in step via `motionSafe()` in `theme.ts`.

---

## The rules

1. **Never write a raw value in a component.** No `#4f46e5`, no `16px`, no
   `220ms`. If a token is missing, add it to `tokens.css` first.
2. **Never use a Layer 1 primitive in a component.** `--cf-indigo-600` is for
   `tokens.css` to point at, not for a button to consume.
3. **Use the semantic name that matches intent**, not the one that happens to
   look right. A destructive button is `--color-danger`, not "the red one" —
   otherwise it will not follow when the palette changes.
4. **Keep breakpoints in sync.** CSS custom properties cannot be used inside
   `@media`, so the values are mirrored in `tokens.css` (documentation) and
   `theme.ts` (for `matchMedia`). Change both.
5. **Light only.** This is an audit tool: reports are printed and projected, and
   predictable output matters more than a dark mode. Re-theming means swapping
   the brand ramp, not inverting the surfaces.

---

## Responsive approach

Layout prefers intrinsic sizing over breakpoints, so most components need no
media query at all:

```css
.grid--auto {
  grid-template-columns: repeat(auto-fit, minmax(min(var(--grid-min, 280px), 100%), 1fr));
}
```

The `min(…, 100%)` is what stops overflow on a narrow phone — without it the
`minmax` floor forces a column wider than the viewport.

Breakpoints are used only where the layout genuinely changes shape:

| Breakpoint | Change |
| --- | --- |
| 860px | Navigation labels collapse to icons |
| 720px | Verdict card stacks; history row drops to two columns |
| 640px | Container gutters tighten; headings step down; toasts go full width |
| 560px | History rows become a single stacked block |

Printing is a first-class output — see the `@media print` block in `base.css`.
