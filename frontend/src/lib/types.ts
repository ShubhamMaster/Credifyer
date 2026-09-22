/**
 * API response types.
 *
 * These mirror `backend/app/schemas/` exactly. Keeping them hand-written
 * rather than generated keeps the contract visible at review time — a backend
 * field rename shows up here as a diff rather than as a silent `undefined`.
 */

import type { CheckStatus, Verdict } from '@/theme/theme'

/* ---------------------------------------------------------------- auth --- */

export interface User {
  id: string
  email: string
  full_name: string
  organization: string | null
  role: 'admin' | 'reviewer'
  is_active: boolean
  created_at: string
  last_login_at: string | null
}

export interface TokenResponse {
  access_token: string
  refresh_token: string
  token_type: string
  expires_in: number
  user: User
}

/* -------------------------------------------------------- verification --- */

export type VerificationStatus =
  | 'pending'
  | 'processing'
  | 'completed'
  | 'failed'

export type Severity = 'info' | 'low' | 'medium' | 'high' | 'critical'

export interface Finding {
  code: string
  summary: string
  severity: Severity
  source: string | null
  detail: Record<string, unknown>
}

export interface Check {
  name: 'ocr' | 'organization' | 'role' | 'consistency' | 'integrity' | 'forensics'
  status: CheckStatus
  score: number
  confidence: number
  counts_toward_score: boolean
  findings: Finding[]
  duration_ms: number
  error: string | null
}

export interface ExtractedFields {
  organization: string | null
  recipient_name: string | null
  role: string | null
  credential_type: string | null
  start_date: string | null
  end_date: string | null
  issue_date: string | null
  certificate_id: string | null
  duration_text: string | null
  ocr_confidence: number
  needs_manual_review: boolean
  field_confidence: Record<string, number>
}

export interface DocumentInfo {
  filename: string
  mime_type: string
  size_bytes: number
  sha256: string
  page_count: number
  width: number
  height: number
  is_pdf: boolean
  has_embedded_text: boolean
}

export interface VerificationProgress {
  id: string
  status: VerificationStatus
  progress: number
  current_stage: string | null
  error_message: string | null
  verdict: Verdict | null
  confidence_score: number | null
}

export interface VerificationDetail {
  id: string
  status: VerificationStatus
  progress: number
  error_message: string | null

  verdict: Verdict | null
  confidence_score: number | null
  verdict_rationale: string[]

  document: DocumentInfo | null
  fields: ExtractedFields | null
  checks: Check[]

  report_markdown: string | null
  report_provider: string | null
  report_model: string | null
  report_generated_at: string | null

  warnings: string[]
  created_at: string
  started_at: string | null
  completed_at: string | null
  duration_ms: number | null
  ocr_text: string | null
}

export interface VerificationSummary {
  id: string
  original_filename: string
  mime_type: string
  file_size_bytes: number
  status: VerificationStatus
  verdict: Verdict | null
  confidence_score: number | null
  extracted_organization: string | null
  extracted_recipient: string | null
  extracted_role: string | null
  created_at: string
  completed_at: string | null
  duration_ms: number | null
}

export interface PaginatedVerifications {
  items: VerificationSummary[]
  total: number
  page: number
  page_size: number
  pages: number
}

export interface UploadAccepted {
  id: string
  status: VerificationStatus
  message: string
  duplicate_of: string | null
}

export interface Stats {
  total: number
  completed: number
  processing: number
  failed: number
  by_verdict: Record<string, number>
  average_score: number | null
  average_duration_ms: number | null
  recent_7_days: number
}

/* -------------------------------------------------------------- system --- */

export interface Capabilities {
  ocr: {
    configured: string
    active_engine: string | null
    available: boolean
    hint: string | null
  }
  forensics: {
    enabled: boolean
    classical_methods: string[]
    mfan: {
      available: boolean
      device: string | null
      weights_path: string | null
      parameter_count: number
      input_size: number
      reason: string | null
      classical_forensics: boolean
      degraded: boolean
    }
  }
  llm: {
    enabled: boolean
    provider: string
    model: string | null
    available: boolean
    fallback: string
    decides_verdict: boolean
  }
  organization: {
    enabled: boolean
    search_api: string
    search_api_configured: boolean
    cache_ttl_hours: number
  }
  limits: {
    max_upload_mb: number
    allowed_types: string[]
    pipeline_timeout_seconds: number
  }
  degraded_components: string[]
  fully_operational: boolean
}
