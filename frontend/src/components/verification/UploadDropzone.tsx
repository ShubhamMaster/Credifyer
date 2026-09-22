/**
 * Certificate upload dropzone.
 *
 * Accepts drag-and-drop, click and keyboard selection, and validates type and
 * size on the client before uploading — a 40 MB file rejected instantly is a
 * better experience than one rejected after a slow upload.
 *
 * Client-side validation is a convenience only; the server re-validates from
 * magic bytes, since anything here is trivially bypassed.
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import { formatBytes } from '@/lib/format'
import { Badge, Button } from '@/components/ui'
import { FileText, Upload, X } from '@/components/ui/icons'
import './verification.css'

const ACCEPTED_MIME = [
  'image/jpeg',
  'image/png',
  'image/webp',
  'image/tiff',
  'image/bmp',
  'application/pdf',
]

const ACCEPT_ATTRIBUTE = '.jpg,.jpeg,.png,.webp,.tif,.tiff,.bmp,.pdf'

interface UploadDropzoneProps {
  onFileSelected: (file: File) => void
  maxSizeMb?: number
  disabled?: boolean
}

export function UploadDropzone({
  onFileSelected,
  maxSizeMb = 15,
  disabled = false,
}: UploadDropzoneProps) {
  const [dragging, setDragging] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [selected, setSelected] = useState<File | null>(null)
  const [previewUrl, setPreviewUrl] = useState<string | null>(null)
  const inputRef = useRef<HTMLInputElement>(null)

  // Object URLs leak until revoked; tie the lifetime to the preview.
  useEffect(() => {
    if (!selected || !selected.type.startsWith('image/')) {
      setPreviewUrl(null)
      return
    }
    const url = URL.createObjectURL(selected)
    setPreviewUrl(url)
    return () => URL.revokeObjectURL(url)
  }, [selected])

  const validate = useCallback(
    (file: File): string | null => {
      if (file.size === 0) return 'That file is empty.'

      if (file.size > maxSizeMb * 1024 * 1024) {
        return `That file is ${formatBytes(file.size)}, which is over the ${maxSizeMb} MB limit.`
      }

      // Some browsers report an empty type for uncommon extensions, so fall
      // back to the extension rather than rejecting a valid file outright.
      if (file.type && !ACCEPTED_MIME.includes(file.type)) {
        return `${file.type} files are not supported. Upload a JPG, PNG, WEBP, TIFF, BMP or PDF.`
      }
      if (!file.type) {
        const extension = file.name.split('.').pop()?.toLowerCase() ?? ''
        const allowed = ['jpg', 'jpeg', 'png', 'webp', 'tif', 'tiff', 'bmp', 'pdf']
        if (!allowed.includes(extension)) {
          return 'That file type is not supported. Upload a JPG, PNG, WEBP, TIFF, BMP or PDF.'
        }
      }

      return null
    },
    [maxSizeMb],
  )

  const accept = useCallback(
    (file: File) => {
      const problem = validate(file)
      if (problem) {
        setError(problem)
        setSelected(null)
        return
      }
      setError(null)
      setSelected(file)
      onFileSelected(file)
    },
    [validate, onFileSelected],
  )

  const handleDrop = useCallback(
    (event: React.DragEvent) => {
      event.preventDefault()
      setDragging(false)
      if (disabled) return

      const file = event.dataTransfer.files?.[0]
      if (file) accept(file)
    },
    [accept, disabled],
  )

  function clearSelection() {
    setSelected(null)
    setError(null)
    if (inputRef.current) inputRef.current.value = ''
  }

  if (selected) {
    return (
      <div className="stack">
        <div className="file-preview anim-scale-in">
          <div className="file-preview__thumb">
            {previewUrl ? (
              <img src={previewUrl} alt="" />
            ) : (
              <FileText size={22} />
            )}
          </div>
          <div className="file-preview__meta">
            <div className="file-preview__name truncate">{selected.name}</div>
            <div className="file-preview__size">
              {formatBytes(selected.size)} · {selected.type || 'unknown type'}
            </div>
          </div>
          <Button
            variant="ghost"
            size="sm"
            iconOnly
            onClick={clearSelection}
            disabled={disabled}
            aria-label="Remove selected file"
          >
            <X size={16} />
          </Button>
        </div>
      </div>
    )
  }

  const classes = [
    'dropzone',
    dragging && 'dropzone--active',
    error && 'dropzone--error',
    disabled && 'dropzone--disabled',
  ]
    .filter(Boolean)
    .join(' ')

  return (
    <div className="stack">
      <div
        className={classes}
        onDragOver={(event) => {
          event.preventDefault()
          if (!disabled) setDragging(true)
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={handleDrop}
      >
        <input
          ref={inputRef}
          type="file"
          className="dropzone__input"
          accept={ACCEPT_ATTRIBUTE}
          disabled={disabled}
          onChange={(event) => {
            const file = event.target.files?.[0]
            if (file) accept(file)
          }}
          aria-label="Choose a certificate file to verify"
        />

        <div className="dropzone__icon">
          <Upload size={30} />
        </div>

        <div>
          <div className="dropzone__title">
            {dragging ? 'Drop to upload' : 'Drop a certificate here'}
          </div>
          <p className="dropzone__hint">
            or click to browse. The file is analysed on the server and never
            shared with third parties.
          </p>
        </div>

        <div className="dropzone__formats">
          <Badge>JPG</Badge>
          <Badge>PNG</Badge>
          <Badge>WEBP</Badge>
          <Badge>TIFF</Badge>
          <Badge>PDF</Badge>
          <Badge tone="info">Max {maxSizeMb} MB</Badge>
        </div>
      </div>

      {error && (
        <p className="field__error" role="alert">
          {error}
        </p>
      )}
    </div>
  )
}
