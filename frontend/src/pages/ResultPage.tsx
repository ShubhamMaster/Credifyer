/** The full verification result: verdict, fields, evidence and report. */

import { useEffect, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import {
  Alert,
  Button,
  Card,
  CardBody,
  CardHeader,
  Skeleton,
  Tabs,
  toast,
} from '@/components/ui'
import {
  ArrowLeft,
  Copy,
  Download,
  FileText,
  Printer,
  Trash,
} from '@/components/ui/icons'
import { CheckList } from '@/components/verification/CheckList'
import { FieldsPanel } from '@/components/verification/FieldsPanel'
import { ReportView } from '@/components/verification/ReportView'
import { VerdictCard } from '@/components/verification/VerdictCard'
import { api, ApiError } from '@/lib/api'
import {
  formatBytes,
  formatDateTime,
  formatDuration,
  shortHash,
} from '@/lib/format'
import type { VerificationDetail } from '@/lib/types'
import '@/components/verification/verification.css'

type TabId = 'report' | 'evidence' | 'details'

const TABS = [
  { id: 'report' as const, label: 'Report' },
  { id: 'evidence' as const, label: 'Evidence' },
  { id: 'details' as const, label: 'Document' },
]

function LoadingSkeleton() {
  return (
    <div className="stack" style={{ ['--stack-gap' as string]: 'var(--space-6)' }}>
      <Skeleton height={190} />
      <Skeleton height={54} />
      <Skeleton height={340} />
    </div>
  )
}

export default function ResultPage() {
  const { id } = useParams<{ id: string }>()
  const navigate = useNavigate()

  const [detail, setDetail] = useState<VerificationDetail | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [tab, setTab] = useState<TabId>('report')
  const [deleting, setDeleting] = useState(false)

  useEffect(() => {
    if (!id) return
    let cancelled = false

    setLoading(true)
    api.verifications
      .detail(id, true)
      .then((data) => {
        if (!cancelled) {
          setDetail(data)
          setError(null)
        }
      })
      .catch((cause) => {
        if (!cancelled) {
          setError(
            cause instanceof ApiError
              ? cause.detail
              : 'Could not load this verification.',
          )
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })

    return () => {
      cancelled = true
    }
  }, [id])

  async function handleDelete() {
    if (!id || !detail) return
    const confirmed = window.confirm(
      `Delete the verification of "${detail.document?.filename ?? 'this file'}"? ` +
        'The stored document and its evidence record will be removed permanently.',
    )
    if (!confirmed) return

    setDeleting(true)
    try {
      await api.verifications.remove(id)
      toast('Verification deleted', { tone: 'success' })
      navigate('/history', { replace: true })
    } catch (cause) {
      toast('Could not delete', {
        tone: 'danger',
        message: cause instanceof ApiError ? cause.detail : undefined,
      })
      setDeleting(false)
    }
  }

  async function copyHash() {
    const hash = detail?.document?.sha256
    if (!hash) return
    try {
      await navigator.clipboard.writeText(hash)
      toast('Fingerprint copied', {
        tone: 'success',
        message: 'The SHA-256 hash is on your clipboard.',
      })
    } catch {
      // Clipboard access is blocked outside a secure context.
      toast('Could not copy', {
        tone: 'warning',
        message: 'Your browser blocked clipboard access.',
      })
    }
  }

  if (loading) {
    return (
      <div className="container">
        <LoadingSkeleton />
      </div>
    )
  }

  if (error || !detail) {
    return (
      <div className="container">
        <Alert tone="danger" title="Could not load this verification">
          {error ?? 'It may have been deleted.'}
        </Alert>
        <div style={{ marginTop: 'var(--space-6)' }}>
          <Link to="/history">
            <Button variant="secondary" leadingIcon={<ArrowLeft size={16} />}>
              Back to history
            </Button>
          </Link>
        </div>
      </div>
    )
  }

  if (detail.status === 'failed') {
    return (
      <div className="container">
        <Alert tone="danger" title="This verification did not complete">
          {detail.error_message ?? 'The pipeline stopped before finishing.'}
        </Alert>
        <div className="row" style={{ marginTop: 'var(--space-6)' }}>
          <Link to="/verify">
            <Button>Try another certificate</Button>
          </Link>
          <Link to="/history">
            <Button variant="ghost">Back to history</Button>
          </Link>
        </div>
      </div>
    )
  }

  const filename = detail.document?.filename ?? 'Certificate'

  return (
    <div className="container">
      <div
        className="row row--between row--wrap"
        style={{ marginBottom: 'var(--space-6)' }}
      >
        <Link to="/history">
          <Button variant="ghost" size="sm" leadingIcon={<ArrowLeft size={15} />}>
            History
          </Button>
        </Link>

        <div className="row">
          <Button
            variant="secondary"
            size="sm"
            leadingIcon={<Printer size={15} />}
            onClick={() => void api.reports.openPrintable(detail.id)}
          >
            Print
          </Button>
          <Button
            variant="secondary"
            size="sm"
            leadingIcon={<Download size={15} />}
            onClick={() =>
              void api.reports.download(
                api.reports.evidenceUrl(detail.id),
                `credifyer-evidence-${detail.id.slice(0, 8)}.json`,
              )
            }
          >
            Evidence JSON
          </Button>
          <Button
            variant="secondary"
            size="sm"
            leadingIcon={<FileText size={15} />}
            onClick={() =>
              void api.reports.download(
                api.reports.markdownUrl(detail.id),
                `credifyer-report-${detail.id.slice(0, 8)}.md`,
              )
            }
          >
            Markdown
          </Button>
          <Button
            variant="ghost"
            size="sm"
            iconOnly
            onClick={handleDelete}
            loading={deleting}
            aria-label="Delete this verification"
          >
            <Trash size={15} />
          </Button>
        </div>
      </div>

      <div className="stack" style={{ ['--stack-gap' as string]: 'var(--space-6)' }}>
        {detail.verdict && (
          <VerdictCard
            verdict={detail.verdict}
            score={detail.confidence_score ?? 0}
            rationale={detail.verdict_rationale}
          />
        )}

        {detail.warnings.length > 0 && (
          <Alert tone="info" title="Notes about this run">
            {detail.warnings.map((warning, index) => (
              <p key={index}>{warning}</p>
            ))}
          </Alert>
        )}

        <Tabs
          tabs={TABS}
          active={tab}
          onChange={setTab}
          ariaLabel="Verification sections"
        />

        {tab === 'report' && (
          <Card>
            <CardHeader
              title="Verification report"
              subtitle={`Generated for ${filename}`}
            />
            <CardBody>
              {detail.report_markdown ? (
                <ReportView
                  markdown={detail.report_markdown}
                  provider={detail.report_provider}
                  model={detail.report_model}
                />
              ) : (
                <p className="text-muted">No report was generated.</p>
              )}
            </CardBody>
          </Card>
        )}

        {tab === 'evidence' && (
          <>
            {detail.fields && (
              <Card>
                <CardHeader
                  title="Extracted fields"
                  subtitle="What Credifyer read from the certificate"
                />
                <CardBody>
                  <FieldsPanel fields={detail.fields} />
                </CardBody>
              </Card>
            )}

            <Card>
              <CardHeader
                title="Evidence by check"
                subtitle="Every finding, with the source it came from. This is what the verdict was computed from."
              />
              <CheckList checks={detail.checks} />
            </Card>
          </>
        )}

        {tab === 'details' && (
          <Card>
            <CardHeader title="Document and audit trail" />
            <CardBody>
              <div className="fields-grid">
                <div className="field-item">
                  <span className="field-item__label">File name</span>
                  <span className="field-item__value">{filename}</span>
                </div>
                <div className="field-item">
                  <span className="field-item__label">File type</span>
                  <span className="field-item__value">
                    {detail.document?.mime_type ?? '—'}
                  </span>
                </div>
                <div className="field-item">
                  <span className="field-item__label">File size</span>
                  <span className="field-item__value">
                    {detail.document
                      ? formatBytes(detail.document.size_bytes)
                      : '—'}
                  </span>
                </div>
                <div className="field-item">
                  <span className="field-item__label">Dimensions</span>
                  <span className="field-item__value">
                    {detail.document
                      ? `${detail.document.width} × ${detail.document.height} px`
                      : '—'}
                  </span>
                </div>
                <div className="field-item">
                  <span className="field-item__label">Verified at</span>
                  <span className="field-item__value">
                    {formatDateTime(detail.completed_at)}
                  </span>
                </div>
                <div className="field-item">
                  <span className="field-item__label">Processing time</span>
                  <span className="field-item__value">
                    {formatDuration(detail.duration_ms)}
                  </span>
                </div>
                <div className="field-item">
                  <span className="field-item__label">Verification ID</span>
                  <span className="field-item__value text-mono">
                    {detail.id}
                  </span>
                </div>
                <div className="field-item">
                  <span className="field-item__label">
                    SHA-256 fingerprint
                    <button
                      type="button"
                      onClick={copyHash}
                      aria-label="Copy the full SHA-256 fingerprint"
                      style={{
                        color: 'var(--color-primary)',
                        display: 'inline-flex',
                      }}
                    >
                      <Copy size={12} />
                    </button>
                  </span>
                  <span className="field-item__value text-mono">
                    {shortHash(detail.document?.sha256)}
                  </span>
                </div>
              </div>

              {detail.ocr_text && (
                <details style={{ marginTop: 'var(--space-6)' }}>
                  <summary
                    style={{
                      cursor: 'pointer',
                      fontSize: 'var(--text-sm)',
                      fontWeight: 'var(--weight-semibold)',
                      color: 'var(--text-strong)',
                    }}
                  >
                    Show the raw extracted text
                  </summary>
                  <pre
                    style={{
                      marginTop: 'var(--space-4)',
                      padding: 'var(--space-4)',
                      background: 'var(--surface-sunken)',
                      border: '1px solid var(--border-subtle)',
                      borderRadius: 'var(--radius-md)',
                      fontSize: 'var(--text-xs)',
                      fontFamily: 'var(--font-mono)',
                      whiteSpace: 'pre-wrap',
                      overflowX: 'auto',
                      color: 'var(--text-default)',
                    }}
                  >
                    {detail.ocr_text}
                  </pre>
                </details>
              )}
            </CardBody>
          </Card>
        )}
      </div>
    </div>
  )
}
