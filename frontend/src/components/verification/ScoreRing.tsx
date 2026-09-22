/**
 * Circular confidence score indicator.
 *
 * The arc animates from zero on mount by transitioning `stroke-dashoffset`,
 * and the number counts up alongside it. Both respect reduced motion: the
 * arc's transition duration comes from a token that collapses to ~0, and the
 * counter checks `prefersReducedMotion` and jumps straight to the final value.
 */

import { useEffect, useState } from 'react'
import {
  duration,
  prefersReducedMotion,
  scoreTone,
  toneVars,
  type Tone,
} from '@/theme/theme'
import './verification.css'

interface ScoreRingProps {
  /** 0–100. */
  score: number
  size?: number
  strokeWidth?: number
  label?: string
  /**
   * Overrides the tone derived from the score.
   *
   * Needed because the verdict is not a pure function of the score: a
   * disqualifying finding vetoes the outcome regardless of how well the other
   * checks scored. Without this, a "Likely fake" card would show a blue
   * 73/100 ring beside a red verdict, which reads as a contradiction.
   */
  tone?: Tone
}

export function ScoreRing({
  score,
  size = 132,
  strokeWidth = 10,
  label = 'Confidence',
  tone: toneOverride,
}: ScoreRingProps) {
  const clamped = Math.max(0, Math.min(100, score))
  const tone = toneOverride ?? scoreTone(clamped)

  const radius = (size - strokeWidth) / 2
  const circumference = 2 * Math.PI * radius

  // Start at 0 and move to the real value on the next frame, so the browser
  // has a previous value to transition *from*. Setting it directly on first
  // paint renders the final arc with no animation.
  const [displayed, setDisplayed] = useState(0)

  useEffect(() => {
    if (prefersReducedMotion()) {
      setDisplayed(clamped)
      return
    }

    const frame = requestAnimationFrame(() => setDisplayed(clamped))
    return () => cancelAnimationFrame(frame)
  }, [clamped])

  // Count the number up over the same window as the arc draw.
  const [displayedNumber, setDisplayedNumber] = useState(0)

  useEffect(() => {
    if (prefersReducedMotion()) {
      setDisplayedNumber(clamped)
      return
    }

    const total = duration.deliberate
    const start = performance.now()
    let frame = 0

    function step(now: number) {
      const progress = Math.min(1, (now - start) / total)
      // Ease-out cubic, matching the arc's --ease-out feel.
      const eased = 1 - (1 - progress) ** 3
      setDisplayedNumber(Math.round(clamped * eased))
      if (progress < 1) frame = requestAnimationFrame(step)
    }

    frame = requestAnimationFrame(step)
    return () => cancelAnimationFrame(frame)
  }, [clamped])

  const offset = circumference * (1 - displayed / 100)

  return (
    <div
      className="score-ring"
      style={{ ...toneVars(tone), ['--ring-size' as string]: `${size}px` }}
      role="img"
      aria-label={`${label}: ${Math.round(clamped)} out of 100`}
    >
      <svg
        className="score-ring__svg"
        width={size}
        height={size}
        viewBox={`0 0 ${size} ${size}`}
        aria-hidden="true"
      >
        <circle
          className="score-ring__track"
          cx={size / 2}
          cy={size / 2}
          r={radius}
          strokeWidth={strokeWidth}
        />
        <circle
          className="score-ring__value"
          cx={size / 2}
          cy={size / 2}
          r={radius}
          strokeWidth={strokeWidth}
          strokeDasharray={circumference}
          strokeDashoffset={offset}
        />
      </svg>

      <div className="score-ring__label">
        <span className="score-ring__number">{displayedNumber}</span>
        <span className="score-ring__suffix">{label}</span>
      </div>
    </div>
  )
}
