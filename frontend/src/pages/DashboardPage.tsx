/** Overview: aggregate statistics and the most recent verifications. */

import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { PageHeader } from '@/components/layout/AppShell'
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  EmptyState,
  Skeleton,
} from '@/components/ui'
import {
  Clock,
  Inbox,
  LayoutGrid,
  ScanEye,
  ShieldCheck,
  Upload,
} from '@/components/ui/icons'
import { api } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { formatDuration, formatRelative } from '@/lib/format'
import type { Stats, VerificationSummary } from '@/lib/types'
import { VERDICTS, toneVars, type Tone, type Verdict } from '@/theme/theme'
import '@/components/verification/verification.css'

function StatCard({
  icon,
  value,
  label,
  tone = 'info',
  index,
}: {
  icon: React.ReactNode
  value: string | number
  label: string
  tone?: Tone
  index: number
}) {
  return (
    <div
      className="stat-card"
      style={{ ...toneVars(tone), ['--index' as string]: index }}
    >
      <span className="stat-card__icon">{icon}</span>
      <div>
        <div className="stat-card__value">{value}</div>
        <div className="stat-card__label">{label}</div>
      </div>
    </div>
  )
}

function RecentRow({
  item,
  index,
}: {
  item: VerificationSummary
  index: number
}) {
  const meta = item.verdict ? VERDICTS[item.verdict] : null

  return (
    <Link
      to={`/results/${item.id}`}
      className="history-row"
      style={{ ['--index' as string]: index, textDecoration: 'none' }}
    >
      <div className="history-row__main">
        <div className="history-row__title truncate">
          {item.original_filename}
        </div>
        <div className="history-row__meta">
          {item.extracted_organization && (
            <span className="truncate">{item.extracted_organization}</span>
          )}
          <span>{formatRelative(item.created_at)}</span>
          {item.duration_ms !== null && (
            <span>{formatDuration(item.duration_ms)}</span>
          )}
        </div>
      </div>

      {meta ? (
        <Badge tone={meta.tone} dot>
          {meta.label}
        </Badge>
      ) : (
        <Badge tone="neutral">{item.status}</Badge>
      )}

      <span
        style={{
          fontSize: 'var(--text-sm)',
          fontWeight: 'var(--weight-semibold)',
          color: 'var(--text-strong)',
          minWidth: '3ch',
          textAlign: 'right',
        }}
      >
        {item.confidence_score !== null
          ? Math.round(item.confidence_score)
          : '—'}
      </span>
    </Link>
  )
}

export default function DashboardPage() {
  const { user } = useAuth()
  const [stats, setStats] = useState<Stats | null>(null)
  const [recent, setRecent] = useState<VerificationSummary[]>([])
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    let cancelled = false

    // Both requests are independent, so fire them together rather than
    // serialising two round-trips on page load.
    Promise.all([
      api.verifications.stats(),
      api.verifications.list({ page_size: 6 }),
    ])
      .then(([statsData, listData]) => {
        if (cancelled) return
        setStats(statsData)
        setRecent(listData.items)
      })
      .catch(() => {
        // Leave the empty state in place; the page is still usable.
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })

    return () => {
      cancelled = true
    }
  }, [])

  const firstName = user?.full_name.split(' ')[0] ?? 'there'

  const verdictCounts = stats?.by_verdict ?? {}
  const authentic =
    (verdictCounts.verified ?? 0) + (verdictCounts.likely_authentic ?? 0)
  const flagged =
    (verdictCounts.suspicious ?? 0) + (verdictCounts.likely_fake ?? 0)

  return (
    <div className="container">
      <PageHeader
        title={`Welcome back, ${firstName}`}
        description="Verify a certificate, or review what you have checked so far."
        action={
          <Link to="/verify">
            <Button size="lg" leadingIcon={<Upload size={17} />}>
              Verify a certificate
            </Button>
          </Link>
        }
      />

      {loading ? (
        <div className="stat-grid">
          {[0, 1, 2, 3].map((index) => (
            <Skeleton key={index} height={88} />
          ))}
        </div>
      ) : (
        <div className="stat-grid">
          <StatCard
            index={0}
            icon={<LayoutGrid size={20} />}
            value={stats?.total ?? 0}
            label="Certificates verified"
            tone="info"
          />
          <StatCard
            index={1}
            icon={<ShieldCheck size={20} />}
            value={authentic}
            label="Supported by evidence"
            tone="success"
          />
          <StatCard
            index={2}
            icon={<ScanEye size={20} />}
            value={flagged}
            label="Flagged for review"
            tone={flagged > 0 ? 'warning' : 'neutral'}
          />
          <StatCard
            index={3}
            icon={<Clock size={20} />}
            value={
              stats?.average_duration_ms
                ? formatDuration(stats.average_duration_ms)
                : '—'
            }
            label="Average time to verify"
            tone="neutral"
          />
        </div>
      )}

      <div style={{ marginTop: 'var(--space-8)' }}>
        <Card>
          <CardHeader
            title="Recent verifications"
            subtitle={
              stats?.recent_7_days
                ? `${stats.recent_7_days} in the last 7 days`
                : undefined
            }
            action={
              recent.length > 0 ? (
                <Link to="/history">
                  <Button variant="ghost" size="sm">
                    View all
                  </Button>
                </Link>
              ) : undefined
            }
          />

          {loading ? (
            <CardBody>
              <div
                className="stack"
                style={{ ['--stack-gap' as string]: 'var(--space-3)' }}
              >
                {[0, 1, 2].map((index) => (
                  <Skeleton key={index} height={52} />
                ))}
              </div>
            </CardBody>
          ) : recent.length === 0 ? (
            <EmptyState
              icon={<Inbox size={28} />}
              title="No verifications yet"
              description="Upload a certificate to see its evidence record, confidence score and a report you can attach to a file."
              action={
                <Link to="/verify">
                  <Button leadingIcon={<Upload size={16} />}>
                    Verify your first certificate
                  </Button>
                </Link>
              }
            />
          ) : (
            <div>
              {recent.map((item, index) => (
                <RecentRow key={item.id} item={item} index={index} />
              ))}
            </div>
          )}
        </Card>
      </div>

      {stats && stats.total > 0 && Object.keys(verdictCounts).length > 0 && (
        <div style={{ marginTop: 'var(--space-6)' }}>
          <Card flat>
            <CardHeader
              title="Outcomes"
              subtitle="How your verifications have resolved"
            />
            <CardBody>
              <div className="row row--wrap">
                {(Object.entries(verdictCounts) as Array<[Verdict, number]>).map(
                  ([verdict, count]) => {
                    const meta = VERDICTS[verdict]
                    if (!meta) return null
                    return (
                      <Badge key={verdict} tone={meta.tone} dot size="lg">
                        {meta.label}: {count}
                      </Badge>
                    )
                  },
                )}
              </div>
            </CardBody>
          </Card>
        </div>
      )}
    </div>
  )
}
