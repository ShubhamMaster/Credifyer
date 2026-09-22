/**
 * Live pipeline progress.
 *
 * Mirrors the backend's stage list (`orchestrator._PROGRESS_STEPS`) so the
 * user sees which check is running rather than an opaque spinner — the run
 * takes tens of seconds and silence reads as a hang.
 */

import { ProgressBar } from '@/components/ui'
import { Check } from '@/components/ui/icons'
import type { VerificationProgress } from '@/lib/types'
import './verification.css'

/** Keep in sync with `_PROGRESS_STEPS` in the backend orchestrator. */
const STAGES = [
  { name: 'Reading document', at: 10 },
  { name: 'Extracting text', at: 30 },
  { name: 'Extracting fields', at: 40 },
  { name: 'Running checks', at: 80 },
  { name: 'Scoring evidence', at: 88 },
  { name: 'Writing report', at: 100 },
] as const

const STAGE_HINTS: Record<string, string> = {
  'Reading document': 'Decoding and fingerprinting the file',
  'Extracting text': 'Running OCR across the certificate',
  'Extracting fields': 'Identifying organisation, role and dates',
  'Running checks':
    'Verifying the organisation, plausibility, consistency, integrity and image forensics',
  'Scoring evidence': 'Computing the verdict from the evidence',
  'Writing report': 'Turning the evidence into a readable report',
}

export function PipelineProgress({
  progress,
}: {
  progress: VerificationProgress
}) {
  const percent = progress.progress ?? 0
  const currentStage = progress.current_stage

  return (
    <div className="pipeline">
      <div>
        <div className="row row--between" style={{ marginBottom: 'var(--space-3)' }}>
          <span
            style={{
              fontSize: 'var(--text-sm)',
              fontWeight: 'var(--weight-semibold)',
              color: 'var(--text-strong)',
            }}
          >
            {currentStage ?? 'Preparing…'}
          </span>
          <span
            style={{ fontSize: 'var(--text-sm)', color: 'var(--text-muted)' }}
          >
            {percent}%
          </span>
        </div>
        <ProgressBar value={percent} label="Verification progress" />
        {currentStage && STAGE_HINTS[currentStage] && (
          <p
            style={{
              marginTop: 'var(--space-3)',
              fontSize: 'var(--text-xs)',
              color: 'var(--text-muted)',
            }}
          >
            {STAGE_HINTS[currentStage]}
          </p>
        )}
      </div>

      <ol className="pipeline__stages" aria-label="Verification stages">
        {STAGES.map((stage) => {
          const done = percent > stage.at || progress.status === 'completed'
          const active = !done && currentStage === stage.name

          return (
            <li
              key={stage.name}
              className={[
                'pipeline-stage',
                done && 'pipeline-stage--done',
                active && 'pipeline-stage--active',
              ]
                .filter(Boolean)
                .join(' ')}
              // Announces each transition to screen readers, which otherwise
              // get no signal that anything is happening.
              aria-current={active ? 'step' : undefined}
            >
              <span className="pipeline-stage__marker">
                {done && <Check size={12} />}
              </span>
              {stage.name}
            </li>
          )
        })}
      </ol>
    </div>
  )
}
