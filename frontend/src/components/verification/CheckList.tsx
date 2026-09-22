/**
 * Per-check evidence, as an expandable list.
 *
 * This is the component that makes a verification *auditable*: every finding
 * is shown with its severity and its source, so a reviewer can trace each
 * statement in the report back to the check that produced it.
 */

import { useState } from 'react'
import { Badge } from '@/components/ui'
import {
  AlertCircle,
  AlertTriangle,
  Building,
  Check as CheckIcon,
  ChevronDown,
  Fingerprint,
  Info,
  Briefcase,
  Link as LinkIcon,
  ScanEye,
  FileText,
} from '@/components/ui/icons'
import { CHECK_STATUS, toneVars, type Tone } from '@/theme/theme'
import { formatDuration, formatPercent } from '@/lib/format'
import type { Check, Finding, Severity } from '@/lib/types'
import './verification.css'

const CHECK_META: Record<
  Check['name'],
  { label: string; description: string; Icon: typeof Building }
> = {
  ocr: {
    label: 'Text extraction',
    description: 'Reading the certificate and recovering its structured fields',
    Icon: FileText,
  },
  organization: {
    label: 'Organisation verification',
    description: 'Confirming the issuing organisation exists and is findable',
    Icon: Building,
  },
  role: {
    label: 'Role and claim plausibility',
    description: 'Checking the claimed role makes sense for that organisation',
    Icon: Briefcase,
  },
  consistency: {
    label: 'Internal consistency',
    description: "Testing whether the certificate contradicts itself",
    Icon: AlertCircle,
  },
  integrity: {
    label: 'Integrity signals',
    description: 'Digital signature, QR code and SHA-256 fingerprint',
    Icon: Fingerprint,
  },
  forensics: {
    label: 'Image forensics',
    description: 'Looking for signs the document image was manipulated',
    Icon: ScanEye,
  },
}

const SEVERITY_TONE: Record<Severity, Tone> = {
  critical: 'danger',
  high: 'danger',
  medium: 'warning',
  low: 'warning',
  info: 'neutral',
}

const SEVERITY_ICON: Record<Severity, typeof Info> = {
  critical: AlertCircle,
  high: AlertCircle,
  medium: AlertTriangle,
  low: AlertTriangle,
  info: Info,
}

/** Detail keys worth surfacing as chips. The rest stay in the JSON export. */
const INTERESTING_DETAIL_KEYS = new Set([
  'engine',
  'word_count',
  'domain',
  'match_source',
  'matched_role',
  'probability',
  'device',
  'span_days',
  'computed_days',
  'stated_days',
  'duplicated_area_ratio',
  'coverage',
])

function FindingRow({ finding }: { finding: Finding }) {
  const tone = SEVERITY_TONE[finding.severity]
  const IconComponent = SEVERITY_ICON[finding.severity]
  const isInfo = finding.severity === 'info'

  const chips = Object.entries(finding.detail ?? {})
    .filter(
      ([key, value]) =>
        INTERESTING_DETAIL_KEYS.has(key) &&
        (typeof value === 'string' || typeof value === 'number'),
    )
    .slice(0, 4)

  const isUrl = finding.source?.startsWith('http')

  return (
    <div
      className={`finding ${isInfo ? 'finding--info' : ''}`}
      style={toneVars(tone)}
    >
      <span className="finding__icon">
        <IconComponent size={15} />
      </span>
      <div className="finding__content">
        <p className="finding__summary">{finding.summary}</p>

        {finding.source && (
          <span className="finding__source">
            <LinkIcon size={11} />
            {isUrl ? (
              <a
                href={finding.source}
                target="_blank"
                // noreferrer as well as noopener: an evidence link points at a
                // site we are evaluating, not one we trust.
                rel="noopener noreferrer"
              >
                {finding.source}
              </a>
            ) : (
              finding.source
            )}
          </span>
        )}

        {chips.length > 0 && (
          <div className="finding__meta">
            {chips.map(([key, value]) => (
              <span className="finding__chip" key={key}>
                {key}: {String(value)}
              </span>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}

function CheckRow({ check, index }: { check: Check; index: number }) {
  const meta = CHECK_META[check.name]
  const statusMeta = CHECK_STATUS[check.status]
  const tone = statusMeta?.tone ?? 'neutral'

  // Open failures and warnings by default — the reviewer's attention belongs
  // on what went wrong, not on what quietly passed.
  const [open, setOpen] = useState(
    check.status === 'fail' || check.status === 'warn',
  )

  const IconComponent = meta?.Icon ?? Info
  const headline =
    check.findings.find((f) => f.severity !== 'info')?.summary ??
    check.findings[0]?.summary ??
    meta?.description

  return (
    <div className="check" style={{ ['--index' as string]: index }}>
      <button
        type="button"
        className="check__header"
        onClick={() => setOpen((value) => !value)}
        aria-expanded={open}
      >
        <span className="check__icon" style={toneVars(tone)}>
          {check.status === 'pass' ? (
            <CheckIcon size={19} />
          ) : (
            <IconComponent size={19} />
          )}
        </span>

        <span className="check__text">
          <span className="check__name">{meta?.label ?? check.name}</span>
          <span className="check__summary clamp" style={{ ['--lines' as string]: 2 }}>
            {headline}
          </span>
        </span>

        <Badge tone={tone} dot>
          {statusMeta?.label ?? check.status}
        </Badge>

        <span
          className={`check__caret ${open ? 'check__caret--open' : ''}`}
          aria-hidden="true"
        >
          <ChevronDown size={17} />
        </span>
      </button>

      {open && (
        <div className="check__body">
          <div className="check-stats">
            <div className="check-stat">
              <span className="check-stat__label">Score</span>
              <span className="check-stat__value">
                {check.counts_toward_score
                  ? formatPercent(check.score)
                  : 'Not scored'}
              </span>
            </div>
            <div className="check-stat">
              <span className="check-stat__label">Check confidence</span>
              <span className="check-stat__value">
                {formatPercent(check.confidence)}
              </span>
            </div>
            <div className="check-stat">
              <span className="check-stat__label">Time</span>
              <span className="check-stat__value">
                {formatDuration(check.duration_ms)}
              </span>
            </div>
            {!check.counts_toward_score && (
              <div className="check-stat">
                <span className="check-stat__label">Weighting</span>
                <span className="check-stat__value">
                  Excluded from the overall score
                </span>
              </div>
            )}
          </div>

          <div className="findings">
            {check.findings.length === 0 ? (
              <p className="text-muted" style={{ fontSize: 'var(--text-sm)' }}>
                No observations were recorded for this check.
              </p>
            ) : (
              // Most severe first, so a reviewer skimming reads what matters.
              [...check.findings]
                .sort(
                  (a, b) =>
                    SEVERITY_ORDER.indexOf(b.severity) -
                    SEVERITY_ORDER.indexOf(a.severity),
                )
                .map((finding, findingIndex) => (
                  <FindingRow
                    key={`${finding.code}-${findingIndex}`}
                    finding={finding}
                  />
                ))
            )}
          </div>

          {check.error && (
            <p className="field__error" style={{ marginTop: 'var(--space-3)' }}>
              {check.error}
            </p>
          )}
        </div>
      )}
    </div>
  )
}

const SEVERITY_ORDER: Severity[] = ['info', 'low', 'medium', 'high', 'critical']

export function CheckList({ checks }: { checks: Check[] }) {
  return (
    <div className="check-list">
      {checks.map((check, index) => (
        <CheckRow key={check.name} check={check} index={index} />
      ))}
    </div>
  )
}
