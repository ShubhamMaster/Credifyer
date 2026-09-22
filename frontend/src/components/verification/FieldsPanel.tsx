/** The structured fields OCR recovered from the certificate. */

import { Alert, Badge } from '@/components/ui'
import {
  Briefcase,
  Building,
  Calendar,
  Clock,
  FileText,
  Fingerprint,
} from '@/components/ui/icons'
import { formatDate, formatPercent, humanise } from '@/lib/format'
import type { ExtractedFields } from '@/lib/types'
import './verification.css'

interface FieldRow {
  key: keyof ExtractedFields
  label: string
  Icon: typeof Building
  format?: (value: string) => string
}

const ROWS: FieldRow[] = [
  { key: 'organization', label: 'Issuing organisation', Icon: Building },
  { key: 'recipient_name', label: 'Recipient', Icon: FileText },
  { key: 'role', label: 'Role / programme', Icon: Briefcase },
  {
    key: 'credential_type',
    label: 'Credential type',
    Icon: FileText,
    format: humanise,
  },
  { key: 'start_date', label: 'Start date', Icon: Calendar, format: formatDate },
  { key: 'end_date', label: 'End date', Icon: Calendar, format: formatDate },
  { key: 'issue_date', label: 'Issue date', Icon: Calendar, format: formatDate },
  { key: 'duration_text', label: 'Stated duration', Icon: Clock },
  { key: 'certificate_id', label: 'Certificate ID', Icon: Fingerprint },
]

export function FieldsPanel({ fields }: { fields: ExtractedFields }) {
  return (
    <div className="stack">
      {fields.needs_manual_review && (
        <Alert tone="warning" title="Confirm these fields by eye">
          Text was extracted with{' '}
          {formatPercent(fields.ocr_confidence)} confidence, or key fields were
          missing. Check the values below against the original document before
          relying on them.
        </Alert>
      )}

      <div className="fields-grid">
        {ROWS.map(({ key, label, Icon, format }) => {
          const raw = fields[key]
          const value = typeof raw === 'string' && raw ? raw : null
          const confidence = fields.field_confidence?.[key]

          return (
            <div className="field-item" key={key}>
              <span className="field-item__label">
                <Icon size={13} />
                {label}
                {confidence !== undefined && value && (
                  <Badge tone={confidence >= 0.8 ? 'success' : 'warning'}>
                    {formatPercent(confidence)}
                  </Badge>
                )}
              </span>
              <span
                className={`field-item__value ${value ? '' : 'field-item__value--empty'}`}
              >
                {value ? (format ? format(value) : value) : 'Not found'}
              </span>
            </div>
          )
        })}
      </div>
    </div>
  )
}
