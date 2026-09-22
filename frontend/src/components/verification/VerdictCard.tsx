/** Headline verdict: score ring, label, and the rule-derived rationale. */

import { VERDICTS, verdictVars, type Verdict } from '@/theme/theme'
import { ScoreRing } from './ScoreRing'
import './verification.css'

interface VerdictCardProps {
  verdict: Verdict
  score: number
  rationale: string[]
}

export function VerdictCard({ verdict, score, rationale }: VerdictCardProps) {
  const meta = VERDICTS[verdict]

  return (
    <section
      className="verdict"
      style={verdictVars(verdict)}
      aria-labelledby="verdict-label"
    >
      {/* The ring takes the verdict's tone rather than deriving one from the
          score, so a vetoed verdict never shows a contradicting colour. */}
      <ScoreRing score={score} tone={meta?.tone} />

      <div className="verdict__content">
        <h2 className="verdict__label" id="verdict-label">
          {meta?.label ?? 'Unknown'}
        </h2>
        <p className="verdict__description">{meta?.description}</p>

        {rationale.length > 0 && (
          <div className="verdict__rationale">
            {rationale.map((reason, index) => (
              // Rationale lines are computed server-side and stable for a
              // given verification, so the index is a safe key here.
              <p className="verdict__reason" key={index}>
                {reason}
              </p>
            ))}
          </div>
        )}
      </div>
    </section>
  )
}
