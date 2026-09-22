/**
 * Polls a running verification until it reaches a terminal state.
 *
 * The backend runs the pipeline in the background and returns 202 immediately,
 * so the client polls. Polling backs off as the run goes on: the first seconds
 * are where the progress bar moves most, and a long run should not hammer the
 * server at one request per second for two minutes.
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import { api, ApiError } from './api'
import type { VerificationDetail, VerificationProgress } from './types'

const POLL_INTERVAL_START_MS = 900
const POLL_INTERVAL_MAX_MS = 4000
const POLL_BACKOFF_FACTOR = 1.25

/** Give up rather than polling a stuck run forever. */
const MAX_POLL_DURATION_MS = 180_000

interface UseVerificationResult {
  progress: VerificationProgress | null
  detail: VerificationDetail | null
  error: string | null
  isPolling: boolean
  /** Re-fetch the full detail, e.g. after the user changes a filter. */
  refresh: () => Promise<void>
}

export function useVerification(
  verificationId: string | null,
): UseVerificationResult {
  const [progress, setProgress] = useState<VerificationProgress | null>(null)
  const [detail, setDetail] = useState<VerificationDetail | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [isPolling, setIsPolling] = useState(false)

  // Held in a ref so the polling loop can cancel itself on unmount without
  // the effect re-running every time the interval changes.
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const cancelledRef = useRef(false)

  const refresh = useCallback(async () => {
    if (!verificationId) return
    try {
      const full = await api.verifications.detail(verificationId)
      setDetail(full)
      setError(null)
    } catch (cause) {
      setError(
        cause instanceof ApiError
          ? cause.detail
          : 'Could not load the verification.',
      )
    }
  }, [verificationId])

  useEffect(() => {
    if (!verificationId) {
      setProgress(null)
      setDetail(null)
      setError(null)
      setIsPolling(false)
      return
    }

    cancelledRef.current = false
    setIsPolling(true)
    setError(null)
    setDetail(null)

    const startedAt = Date.now()
    let interval = POLL_INTERVAL_START_MS

    async function poll() {
      if (cancelledRef.current || !verificationId) return

      try {
        const status = await api.verifications.status(verificationId)
        if (cancelledRef.current) return

        setProgress(status)

        if (status.status === 'completed') {
          const full = await api.verifications.detail(verificationId)
          if (cancelledRef.current) return
          setDetail(full)
          setIsPolling(false)
          return
        }

        if (status.status === 'failed') {
          // Still fetch the detail: a failed run carries whatever evidence it
          // did gather, which is what explains the failure.
          const full = await api.verifications
            .detail(verificationId)
            .catch(() => null)
          if (cancelledRef.current) return
          if (full) setDetail(full)
          setError(
            status.error_message ?? 'The verification could not be completed.',
          )
          setIsPolling(false)
          return
        }

        if (Date.now() - startedAt > MAX_POLL_DURATION_MS) {
          setError(
            'The verification is taking longer than expected. It may still ' +
              'finish — check the history page in a moment.',
          )
          setIsPolling(false)
          return
        }

        interval = Math.min(interval * POLL_BACKOFF_FACTOR, POLL_INTERVAL_MAX_MS)
        timerRef.current = setTimeout(poll, interval)
      } catch (cause) {
        if (cancelledRef.current) return

        // A transient network blip should not kill the whole run's tracking.
        // Retry unless the failure is clearly terminal.
        if (cause instanceof ApiError && cause.status === 404) {
          setError('That verification no longer exists.')
          setIsPolling(false)
          return
        }
        if (cause instanceof ApiError && cause.isAuthError) {
          setError('Your session has expired. Please sign in again.')
          setIsPolling(false)
          return
        }

        if (Date.now() - startedAt > MAX_POLL_DURATION_MS) {
          setError('Lost contact with the server while verifying.')
          setIsPolling(false)
          return
        }

        interval = Math.min(interval * 1.6, POLL_INTERVAL_MAX_MS)
        timerRef.current = setTimeout(poll, interval)
      }
    }

    void poll()

    return () => {
      cancelledRef.current = true
      if (timerRef.current) clearTimeout(timerRef.current)
    }
  }, [verificationId])

  return { progress, detail, error, isPolling, refresh }
}
