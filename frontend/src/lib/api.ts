/**
 * Typed API client.
 *
 * Handles token storage, automatic refresh on 401, and turning error
 * responses into a single `ApiError` shape the UI can render consistently.
 *
 * Refresh is deliberately single-flight: when several requests 401 at once
 * (which is the normal case — a dashboard fires four in parallel), they all
 * await one refresh instead of racing to spend the refresh token four times,
 * which would invalidate the session they were trying to save.
 */

import type {
  Capabilities,
  PaginatedVerifications,
  Stats,
  TokenResponse,
  UploadAccepted,
  User,
  VerificationDetail,
  VerificationProgress,
} from './types'

const API_BASE = '/api/v1'

const ACCESS_KEY = 'credifyer.access_token'
const REFRESH_KEY = 'credifyer.refresh_token'

export class ApiError extends Error {
  readonly status: number
  readonly detail: string
  readonly fieldErrors: Array<{ field: string; message: string }>

  constructor(
    status: number,
    detail: string,
    fieldErrors: Array<{ field: string; message: string }> = [],
  ) {
    super(detail)
    this.name = 'ApiError'
    this.status = status
    this.detail = detail
    this.fieldErrors = fieldErrors
  }

  /** True when the user should be sent back to the sign-in screen. */
  get isAuthError(): boolean {
    return this.status === 401 || this.status === 403
  }

  get isRateLimited(): boolean {
    return this.status === 429
  }
}

/* --------------------------------------------------------- token store --- */

export const tokens = {
  get access(): string | null {
    try {
      return localStorage.getItem(ACCESS_KEY)
    } catch {
      return null
    }
  },
  get refresh(): string | null {
    try {
      return localStorage.getItem(REFRESH_KEY)
    } catch {
      return null
    }
  },
  set(access: string, refresh: string): void {
    try {
      localStorage.setItem(ACCESS_KEY, access)
      localStorage.setItem(REFRESH_KEY, refresh)
    } catch {
      // Private mode / storage disabled. The session still works for this
      // page's lifetime; only persistence across reloads is lost.
    }
  },
  clear(): void {
    try {
      localStorage.removeItem(ACCESS_KEY)
      localStorage.removeItem(REFRESH_KEY)
    } catch {
      /* nothing to clear */
    }
  },
}

/** Called when refresh fails, so the app can route to sign-in. */
let onSessionExpired: (() => void) | null = null

export function setSessionExpiredHandler(handler: () => void): void {
  onSessionExpired = handler
}

/* ------------------------------------------------------------- refresh --- */

let refreshInFlight: Promise<boolean> | null = null

async function refreshAccessToken(): Promise<boolean> {
  if (refreshInFlight) return refreshInFlight

  refreshInFlight = (async () => {
    const refreshToken = tokens.refresh
    if (!refreshToken) return false

    try {
      const response = await fetch(`${API_BASE}/auth/refresh`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ refresh_token: refreshToken }),
      })

      if (!response.ok) {
        tokens.clear()
        return false
      }

      const data: TokenResponse = await response.json()
      tokens.set(data.access_token, data.refresh_token)
      return true
    } catch {
      return false
    } finally {
      refreshInFlight = null
    }
  })()

  return refreshInFlight
}

/* --------------------------------------------------------------- core --- */

interface RequestOptions extends Omit<RequestInit, 'body'> {
  body?: unknown
  /** Skip the Authorization header (login, register, health). */
  anonymous?: boolean
  /** Internal: prevents infinite retry loops after a refresh. */
  _retried?: boolean
}

async function parseError(response: Response): Promise<ApiError> {
  let detail = `Request failed with status ${response.status}`
  let fieldErrors: Array<{ field: string; message: string }> = []

  try {
    const data = await response.json()
    if (typeof data?.detail === 'string') detail = data.detail
    if (Array.isArray(data?.errors)) {
      fieldErrors = data.errors.map(
        (e: { field?: string; message?: string }) => ({
          field: e.field ?? 'request',
          message: e.message ?? 'Invalid value',
        }),
      )
      // A validation response's top-level detail is generic; the field
      // messages are what the user can actually act on.
      if (fieldErrors.length > 0) {
        detail = fieldErrors.map((e) => e.message).join(' ')
      }
    }
  } catch {
    // Non-JSON error body (a proxy error page, a gateway timeout).
    if (response.status === 502 || response.status === 504) {
      detail = 'The server is not responding. Is the backend running?'
    }
  }

  return new ApiError(response.status, detail, fieldErrors)
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { body, anonymous, _retried, headers, ...rest } = options

  const requestHeaders = new Headers(headers)
  const isFormData = body instanceof FormData

  if (body !== undefined && !isFormData) {
    requestHeaders.set('Content-Type', 'application/json')
  }
  // FormData sets its own Content-Type with the multipart boundary; setting it
  // manually produces a boundary-less header and the server rejects the body.

  if (!anonymous) {
    const token = tokens.access
    if (token) requestHeaders.set('Authorization', `Bearer ${token}`)
  }

  let response: Response
  try {
    response = await fetch(`${API_BASE}${path}`, {
      ...rest,
      headers: requestHeaders,
      body: isFormData ? body : body !== undefined ? JSON.stringify(body) : undefined,
    })
  } catch (cause) {
    // fetch only rejects on network-level failure, never on an HTTP status.
    throw new ApiError(
      0,
      'Could not reach the server. Check that the backend is running and try again.',
      [],
    )
  }

  if (response.status === 401 && !anonymous && !_retried) {
    const refreshed = await refreshAccessToken()
    if (refreshed) {
      return request<T>(path, { ...options, _retried: true })
    }
    tokens.clear()
    onSessionExpired?.()
    throw new ApiError(401, 'Your session has expired. Please sign in again.')
  }

  if (!response.ok) throw await parseError(response)

  if (response.status === 204) return undefined as T

  const contentType = response.headers.get('content-type') ?? ''
  if (contentType.includes('application/json')) {
    return (await response.json()) as T
  }
  return (await response.text()) as T
}

/* ---------------------------------------------------------------- API --- */

export const api = {
  auth: {
    register(payload: {
      email: string
      password: string
      full_name: string
      organization?: string
    }): Promise<TokenResponse> {
      return request('/auth/register', {
        method: 'POST',
        body: payload,
        anonymous: true,
      })
    },

    login(email: string, password: string): Promise<TokenResponse> {
      return request('/auth/login', {
        method: 'POST',
        body: { email, password },
        anonymous: true,
      })
    },

    me(): Promise<User> {
      return request('/auth/me')
    },

    logout(): Promise<void> {
      return request('/auth/logout', { method: 'POST' })
    },
  },

  verifications: {
    upload(file: File, force = false): Promise<UploadAccepted> {
      const form = new FormData()
      form.append('file', file)
      return request(`/verifications${force ? '?force=true' : ''}`, {
        method: 'POST',
        body: form,
      })
    },

    status(id: string): Promise<VerificationProgress> {
      return request(`/verifications/${id}/status`)
    },

    detail(id: string, includeText = false): Promise<VerificationDetail> {
      return request(
        `/verifications/${id}${includeText ? '?include_text=true' : ''}`,
      )
    },

    list(params: {
      page?: number
      page_size?: number
      verdict?: string
      status?: string
      search?: string
    } = {}): Promise<PaginatedVerifications> {
      const query = new URLSearchParams()
      for (const [key, value] of Object.entries(params)) {
        if (value !== undefined && value !== '') query.set(key, String(value))
      }
      const suffix = query.toString()
      return request(`/verifications${suffix ? `?${suffix}` : ''}`)
    },

    stats(): Promise<Stats> {
      return request('/verifications/stats/summary')
    },

    remove(id: string): Promise<void> {
      return request(`/verifications/${id}`, { method: 'DELETE' })
    },
  },

  reports: {
    /** Absolute URLs, for download links and new-tab navigation. */
    markdownUrl: (id: string) => `${API_BASE}/reports/${id}/markdown`,
    evidenceUrl: (id: string) => `${API_BASE}/reports/${id}/evidence`,
    printUrl: (id: string) => `${API_BASE}/reports/${id}/print`,

    /**
     * Fetch a report export as a blob.
     *
     * A plain <a href> cannot carry the Authorization header, so an
     * authenticated download has to go through fetch and an object URL.
     */
    async download(url: string, filename: string): Promise<void> {
      const response = await fetch(url, {
        headers: tokens.access
          ? { Authorization: `Bearer ${tokens.access}` }
          : {},
      })
      if (!response.ok) throw await parseError(response)

      const blob = await response.blob()
      const objectUrl = URL.createObjectURL(blob)
      const anchor = document.createElement('a')
      anchor.href = objectUrl
      anchor.download = filename
      document.body.appendChild(anchor)
      anchor.click()
      anchor.remove()
      // Revoking immediately can cancel the download in some browsers.
      setTimeout(() => URL.revokeObjectURL(objectUrl), 10_000)
    },

    /** Open the printable report in a new tab, carrying auth via a blob URL. */
    async openPrintable(id: string): Promise<void> {
      const response = await fetch(`${API_BASE}/reports/${id}/print`, {
        headers: tokens.access
          ? { Authorization: `Bearer ${tokens.access}` }
          : {},
      })
      if (!response.ok) throw await parseError(response)

      const html = await response.text()
      const blob = new Blob([html], { type: 'text/html' })
      const objectUrl = URL.createObjectURL(blob)
      window.open(objectUrl, '_blank', 'noopener')
      setTimeout(() => URL.revokeObjectURL(objectUrl), 60_000)
    },
  },

  system: {
    capabilities(): Promise<Capabilities> {
      return request('/health/capabilities', { anonymous: true })
    },

    health(): Promise<{ status: string; version: string }> {
      return request('/health', { anonymous: true })
    },
  },
}
