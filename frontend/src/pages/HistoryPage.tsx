/** Searchable, filterable list of past verifications. */

import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { PageHeader } from '@/components/layout/AppShell'
import {
  Badge,
  Button,
  Card,
  CardBody,
  EmptyState,
  Input,
  Skeleton,
  Tabs,
} from '@/components/ui'
import { ChevronRight, Inbox, Search, Upload } from '@/components/ui/icons'
import { api } from '@/lib/api'
import { formatDateTime, formatDuration } from '@/lib/format'
import type { PaginatedVerifications } from '@/lib/types'
import { VERDICTS } from '@/theme/theme'
import '@/components/verification/verification.css'

const FILTERS = [
  { id: 'all' as const, label: 'All' },
  { id: 'verified' as const, label: 'Verified' },
  { id: 'likely_authentic' as const, label: 'Likely authentic' },
  { id: 'inconclusive' as const, label: 'Inconclusive' },
  { id: 'suspicious' as const, label: 'Suspicious' },
  { id: 'likely_fake' as const, label: 'Likely fake' },
]

type FilterId = (typeof FILTERS)[number]['id']

const PAGE_SIZE = 20

export default function HistoryPage() {
  const [filter, setFilter] = useState<FilterId>('all')
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const [data, setData] = useState<PaginatedVerifications | null>(null)
  const [loading, setLoading] = useState(true)

  // Debounce the search so typing does not fire a request per keystroke.
  const [debouncedSearch, setDebouncedSearch] = useState('')
  useEffect(() => {
    const timer = setTimeout(() => setDebouncedSearch(search), 350)
    return () => clearTimeout(timer)
  }, [search])

  // Any filter change invalidates the current page number.
  useEffect(() => {
    setPage(1)
  }, [filter, debouncedSearch])

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const response = await api.verifications.list({
        page,
        page_size: PAGE_SIZE,
        verdict: filter === 'all' ? undefined : filter,
        search: debouncedSearch || undefined,
      })
      setData(response)
    } catch {
      setData(null)
    } finally {
      setLoading(false)
    }
  }, [page, filter, debouncedSearch])

  useEffect(() => {
    void load()
  }, [load])

  const isFiltered = filter !== 'all' || debouncedSearch.length > 0

  const rows = useMemo(() => data?.items ?? [], [data])

  return (
    <div className="container">
      <PageHeader
        title="Verification history"
        description="Every certificate you have verified, with its evidence record kept for audit."
        action={
          <Link to="/verify">
            <Button leadingIcon={<Upload size={16} />}>Verify a certificate</Button>
          </Link>
        }
      />

      <div
        className="stack"
        style={{ ['--stack-gap' as string]: 'var(--space-5)' }}
      >
        <div className="row row--wrap" style={{ gap: 'var(--space-4)' }}>
          <div style={{ flex: '1 1 260px', minWidth: 0 }}>
            <Input
              placeholder="Search by file, organisation or recipient"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              affix={
                <span className="field__affix" aria-hidden="true">
                  <Search size={15} />
                </span>
              }
              aria-label="Search verifications"
            />
          </div>
        </div>

        <Tabs
          tabs={FILTERS}
          active={filter}
          onChange={setFilter}
          ariaLabel="Filter by verdict"
        />

        <Card>
          {loading ? (
            <CardBody>
              <div
                className="stack"
                style={{ ['--stack-gap' as string]: 'var(--space-3)' }}
              >
                {[0, 1, 2, 3, 4].map((index) => (
                  <Skeleton key={index} height={56} />
                ))}
              </div>
            </CardBody>
          ) : rows.length === 0 ? (
            <EmptyState
              icon={<Inbox size={28} />}
              title={
                isFiltered
                  ? 'Nothing matches those filters'
                  : 'No verifications yet'
              }
              description={
                isFiltered
                  ? 'Try a different search term, or clear the verdict filter.'
                  : 'Upload a certificate to see its evidence record and report here.'
              }
              action={
                isFiltered ? (
                  <Button
                    variant="secondary"
                    onClick={() => {
                      setFilter('all')
                      setSearch('')
                    }}
                  >
                    Clear filters
                  </Button>
                ) : (
                  <Link to="/verify">
                    <Button leadingIcon={<Upload size={16} />}>
                      Verify a certificate
                    </Button>
                  </Link>
                )
              }
            />
          ) : (
            <div>
              {rows.map((item, index) => {
                const meta = item.verdict ? VERDICTS[item.verdict] : null
                return (
                  <Link
                    key={item.id}
                    to={`/results/${item.id}`}
                    className="history-row"
                    style={{
                      ['--index' as string]: index,
                      textDecoration: 'none',
                    }}
                  >
                    <div className="history-row__main">
                      <div className="history-row__title truncate">
                        {item.original_filename}
                      </div>
                      <div className="history-row__meta">
                        {item.extracted_organization && (
                          <span className="truncate">
                            {item.extracted_organization}
                          </span>
                        )}
                        {item.extracted_recipient && (
                          <span className="truncate">
                            {item.extracted_recipient}
                          </span>
                        )}
                        <span>{formatDateTime(item.created_at)}</span>
                        {item.duration_ms !== null && (
                          <span>{formatDuration(item.duration_ms)}</span>
                        )}
                      </div>
                    </div>

                    <div className="row">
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
                    </div>

                    <span
                      style={{ color: 'var(--text-subtle)' }}
                      aria-hidden="true"
                    >
                      <ChevronRight size={16} />
                    </span>
                  </Link>
                )
              })}
            </div>
          )}
        </Card>

        {data && data.pages > 1 && (
          <div className="row row--between">
            <span className="text-muted" style={{ fontSize: 'var(--text-sm)' }}>
              Page {data.page} of {data.pages} · {data.total} verification
              {data.total === 1 ? '' : 's'}
            </span>
            <div className="row">
              <Button
                variant="secondary"
                size="sm"
                disabled={page <= 1}
                onClick={() => setPage((value) => Math.max(1, value - 1))}
              >
                Previous
              </Button>
              <Button
                variant="secondary"
                size="sm"
                disabled={page >= data.pages}
                onClick={() =>
                  setPage((value) => Math.min(data.pages, value + 1))
                }
              >
                Next
              </Button>
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
