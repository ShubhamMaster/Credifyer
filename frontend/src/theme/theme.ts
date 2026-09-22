/**
 * Credifyer — TypeScript theme contract.
 *
 * `tokens.css` is the source of truth for *values*. This file exists for the
 * handful of cases where CSS custom properties cannot reach:
 *
 *   1. `@media` queries can't read CSS variables, so breakpoints are mirrored.
 *   2. Animation timings needed in JS (stagger maths, toast auto-dismiss).
 *   3. Mapping backend enums onto semantic token names, so a verdict string
 *      becomes a colour with a lookup instead of a switch in every component.
 *
 * Nothing here holds a raw colour. Everything points at a `var(--token)`, so
 * editing tokens.css still re-themes the values referenced from TypeScript.
 */

/* ---------------------------------------------------------------------------
 * Breakpoints — keep in sync with tokens.css and breakpoints.css
 * ------------------------------------------------------------------------- */
export const breakpoints = {
  sm: 640,
  md: 768,
  lg: 1024,
  xl: 1280,
  '2xl': 1536,
} as const

export type Breakpoint = keyof typeof breakpoints

/** `media.md` -> "(min-width: 768px)", for matchMedia() calls. */
export const media = Object.fromEntries(
  Object.entries(breakpoints).map(([key, px]) => [key, `(min-width: ${px}px)`]),
) as Record<Breakpoint, string>

/* ---------------------------------------------------------------------------
 * Motion — mirrors the --duration-* tokens, in milliseconds
 * ------------------------------------------------------------------------- */
export const duration = {
  instant: 80,
  fast: 140,
  normal: 220,
  slow: 340,
  slower: 520,
  deliberate: 800,
} as const

export const easing = {
  out: 'cubic-bezier(0.22, 1, 0.36, 1)',
  in: 'cubic-bezier(0.55, 0, 1, 0.45)',
  inOut: 'cubic-bezier(0.65, 0, 0.35, 1)',
  spring: 'cubic-bezier(0.34, 1.56, 0.64, 1)',
} as const

/** True when the user asked the OS to reduce motion. */
export function prefersReducedMotion(): boolean {
  if (typeof window === 'undefined') return false
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches
}

/**
 * A duration that collapses to 0 under reduced motion. Use for JS-driven
 * timings (e.g. `setTimeout` before unmounting an exiting element) so they
 * stay in step with the CSS, which zeroes itself via the duration tokens.
 */
export function motionSafe(ms: number): number {
  return prefersReducedMotion() ? 0 : ms
}

/* ---------------------------------------------------------------------------
 * Verdict + status vocabulary
 *
 * These mirror the backend enums exactly (`app/pipeline/evidence.py`). Adding
 * a verdict on the backend means adding it here — TypeScript will then flag
 * every place that needs updating.
 * ------------------------------------------------------------------------- */
export type Verdict =
  | 'verified'
  | 'likely_authentic'
  | 'inconclusive'
  | 'suspicious'
  | 'likely_fake'

export type Tone = 'success' | 'warning' | 'danger' | 'info' | 'neutral'

export interface VerdictMeta {
  /** Sentence-case label shown to the user. */
  label: string
  /** Semantic tone, which selects the token family. */
  tone: Tone
  /** One-line plain-English explanation for a non-technical reviewer. */
  description: string
}

export const VERDICTS: Record<Verdict, VerdictMeta> = {
  verified: {
    label: 'Verified',
    tone: 'success',
    description:
      'Every check passed, including a cryptographic integrity signal.',
  },
  likely_authentic: {
    label: 'Likely authentic',
    tone: 'success',
    description:
      'The evidence supports this certificate, with no contradicting findings.',
  },
  inconclusive: {
    label: 'Inconclusive',
    tone: 'neutral',
    description:
      'Not enough evidence was found to reach a conclusion either way.',
  },
  suspicious: {
    label: 'Suspicious',
    tone: 'warning',
    description:
      'One or more checks returned findings that warrant manual review.',
  },
  likely_fake: {
    label: 'Likely fake',
    tone: 'danger',
    description:
      'Critical checks failed. Treat this certificate as unverified.',
  },
}

/**
 * Semantic CSS variables for a tone. Components spread these into `style`,
 * which keeps the colour decision in tokens.css rather than in the component.
 */
export function toneVars(tone: Tone): React.CSSProperties {
  return {
    '--tone-solid': `var(--color-${tone})`,
    '--tone-soft': `var(--color-${tone}-soft)`,
    '--tone-border': `var(--color-${tone}-border)`,
    '--tone-text': `var(--color-${tone}-text)`,
  } as React.CSSProperties
}

/** Convenience: verdict string -> its tone's CSS variables. */
export function verdictVars(verdict: Verdict): React.CSSProperties {
  return toneVars(VERDICTS[verdict]?.tone ?? 'neutral')
}

/* ---------------------------------------------------------------------------
 * Check status vocabulary — per-check outcome inside an evidence record
 * ------------------------------------------------------------------------- */
export type CheckStatus = 'pass' | 'fail' | 'warn' | 'insufficient' | 'skipped'

export const CHECK_STATUS: Record<CheckStatus, { label: string; tone: Tone }> = {
  pass: { label: 'Pass', tone: 'success' },
  fail: { label: 'Fail', tone: 'danger' },
  warn: { label: 'Warning', tone: 'warning' },
  insufficient: { label: 'Insufficient evidence', tone: 'neutral' },
  skipped: { label: 'Not applicable', tone: 'neutral' },
}

/**
 * Confidence score (0–100) -> tone, for the score ring.
 * Thresholds mirror `app/pipeline/scoring.py`; changing them requires changing
 * both, and the backend is authoritative.
 */
export function scoreTone(score: number): Tone {
  if (score >= 80) return 'success'
  if (score >= 60) return 'info'
  if (score >= 40) return 'warning'
  return 'danger'
}

/* ---------------------------------------------------------------------------
 * Palette switching
 *
 * Alternate palettes are defined in tokens.css under [data-palette="..."].
 * Switching is a single attribute write — no re-render, no CSS-in-JS, no flash.
 * ------------------------------------------------------------------------- */
export const PALETTES = ['indigo-violet', 'trust-blue', 'teal-graphite'] as const
export type Palette = (typeof PALETTES)[number]

const PALETTE_STORAGE_KEY = 'credifyer.palette'

export function applyPalette(palette: Palette): void {
  const root = document.documentElement
  // 'indigo-violet' is the :root default, so it carries no attribute.
  if (palette === 'indigo-violet') root.removeAttribute('data-palette')
  else root.setAttribute('data-palette', palette)

  try {
    localStorage.setItem(PALETTE_STORAGE_KEY, palette)
  } catch {
    // Storage can be unavailable (private mode, blocked cookies). The palette
    // still applies for this session; only persistence is lost.
  }
}

export function loadPalette(): Palette {
  try {
    const stored = localStorage.getItem(PALETTE_STORAGE_KEY)
    if (stored && (PALETTES as readonly string[]).includes(stored)) {
      return stored as Palette
    }
  } catch {
    /* fall through to the default */
  }
  return 'indigo-violet'
}
