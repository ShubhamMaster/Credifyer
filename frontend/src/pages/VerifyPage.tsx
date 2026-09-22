/** Upload a certificate and watch the verification run. */

import { useCallback, useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { PageHeader } from '@/components/layout/AppShell'
import {
  Alert,
  Button,
  Card,
  CardBody,
  CardHeader,
  toast,
} from '@/components/ui'
import { ScanEye, ShieldCheck, Upload } from '@/components/ui/icons'
import { PipelineProgress } from '@/components/verification/PipelineProgress'
import { UploadDropzone } from '@/components/verification/UploadDropzone'
import { api, ApiError } from '@/lib/api'
import { humanise } from '@/lib/format'
import type { Capabilities } from '@/lib/types'
import { useVerification } from '@/lib/useVerification'
import '@/components/verification/verification.css'

export default function VerifyPage() {
  const navigate = useNavigate()

  const [file, setFile] = useState<File | null>(null)
  const [uploading, setUploading] = useState(false)
  const [uploadError, setUploadError] = useState<string | null>(null)
  const [verificationId, setVerificationId] = useState<string | null>(null)
  const [capabilities, setCapabilities] = useState<Capabilities | null>(null)

  const { progress, detail, error: pollError } = useVerification(verificationId)

  // Load capabilities so the page can say honestly what is and is not running.
  useEffect(() => {
    let cancelled = false
    api.system
      .capabilities()
      .then((data) => {
        if (!cancelled) setCapabilities(data)
      })
      .catch(() => {
        // Non-critical: the page works without it, just without the banner.
      })
    return () => {
      cancelled = true
    }
  }, [])

  // Navigate to the result once the run finishes.
  useEffect(() => {
    if (detail && detail.status === 'completed') {
      navigate(`/results/${detail.id}`, { replace: true })
    }
  }, [detail, navigate])

  const handleUpload = useCallback(async () => {
    if (!file) return

    setUploading(true)
    setUploadError(null)

    try {
      const accepted = await api.verifications.upload(file)

      if (accepted.duplicate_of) {
        toast('Already verified', {
          tone: 'info',
          message: 'Showing the previous result for this exact file.',
        })
        navigate(`/results/${accepted.duplicate_of}`)
        return
      }

      setVerificationId(accepted.id)
    } catch (cause) {
      const message =
        cause instanceof ApiError
          ? cause.detail
          : 'The upload failed. Please try again.'
      setUploadError(message)
      toast('Upload failed', { tone: 'danger', message })
    } finally {
      setUploading(false)
    }
  }, [file, navigate])

  function reset() {
    setFile(null)
    setVerificationId(null)
    setUploadError(null)
  }

  const running = verificationId !== null && !pollError

  const maxUploadMb = capabilities?.limits.max_upload_mb ?? 15
  const degraded = capabilities?.degraded_components ?? []

  return (
    <div className="container">
      <PageHeader
        title="Verify a certificate"
        description="Upload a certificate image or PDF. Credifyer extracts its fields, verifies the issuing organisation, checks the claims for consistency and plausibility, and inspects the document for signs of manipulation."
      />

      {degraded.length > 0 && (
        <div className="capability-banner">
          <Alert tone="warning" title="Some components are unavailable">
            {degraded.includes('ocr') && (
              <p>
                No OCR engine is installed, so text cannot be extracted.{' '}
                {capabilities?.ocr.hint}
              </p>
            )}
            {degraded.includes('mfan') && (
              <p>
                The MFAN forensic model is not loaded — image forensics will use
                the classical methods only (Error Level Analysis, copy-move,
                noise residual and JPEG ghost).
              </p>
            )}
            {degraded.includes('llm') && (
              <p>
                The {humanise(capabilities?.llm.provider)} report writer is
                unreachable, so
                reports will be generated deterministically from the evidence.
                The verdict is unaffected — it never depended on the model.
              </p>
            )}
          </Alert>
        </div>
      )}

      <div
        className="grid"
        style={{ gridTemplateColumns: 'minmax(0, 1fr)', maxWidth: '760px' }}
      >
        {!running ? (
          <>
            <UploadDropzone
              onFileSelected={setFile}
              maxSizeMb={maxUploadMb}
              disabled={uploading}
            />

            {uploadError && <Alert tone="danger">{uploadError}</Alert>}

            {file && (
              <div className="row" style={{ justifyContent: 'flex-end' }}>
                <Button variant="ghost" onClick={reset} disabled={uploading}>
                  Cancel
                </Button>
                <Button
                  size="lg"
                  onClick={handleUpload}
                  loading={uploading}
                  leadingIcon={!uploading ? <Upload size={17} /> : undefined}
                >
                  {uploading ? 'Uploading…' : 'Start verification'}
                </Button>
              </div>
            )}

            <Card flat>
              <CardHeader
                title="What gets checked"
                subtitle="Six independent checks, each producing traceable evidence"
              />
              <CardBody>
                <ul
                  className="stack"
                  style={{
                    ['--stack-gap' as string]: 'var(--space-3)',
                    listStyle: 'none',
                    padding: 0,
                    fontSize: 'var(--text-sm)',
                  }}
                >
                  {[
                    [
                      'Text extraction',
                      'Reads the organisation, recipient, role and dates from the document.',
                    ],
                    [
                      'Organisation verification',
                      'Confirms the named organisation exists and has a genuine web presence.',
                    ],
                    [
                      'Role plausibility',
                      'Checks the claimed role or programme makes sense for that organisation.',
                    ],
                    [
                      'Internal consistency',
                      'Tests whether the certificate contradicts itself on dates, duration or parties.',
                    ],
                    [
                      'Integrity signals',
                      'Verifies any digital signature, QR code or published SHA-256 hash.',
                    ],
                    [
                      'Image forensics',
                      'Looks for copy-move, splicing, removal and retouching in the image.',
                    ],
                  ].map(([name, description]) => (
                    <li key={name} className="row" style={{ alignItems: 'flex-start' }}>
                      <span
                        style={{
                          color: 'var(--color-primary)',
                          marginTop: '2px',
                          flexShrink: 0,
                        }}
                      >
                        <ShieldCheck size={16} />
                      </span>
                      <span>
                        <strong style={{ color: 'var(--text-strong)' }}>
                          {name}.
                        </strong>{' '}
                        <span className="text-muted">{description}</span>
                      </span>
                    </li>
                  ))}
                </ul>
              </CardBody>
            </Card>
          </>
        ) : (
          <Card>
            <CardHeader
              title={
                <span className="row">
                  <span
                    style={{ color: 'var(--color-primary)' }}
                    className="anim-pulse"
                  >
                    <ScanEye size={20} />
                  </span>
                  Verifying {file?.name}
                </span>
              }
              subtitle="Gathering evidence. This usually takes 10–30 seconds."
            />
            <CardBody>
              {progress ? (
                <PipelineProgress progress={progress} />
              ) : (
                <p className="text-muted">Starting the verification…</p>
              )}

              {pollError && (
                <div style={{ marginTop: 'var(--space-6)' }}>
                  <Alert tone="danger" title="Verification failed">
                    {pollError}
                  </Alert>
                  <div
                    className="row"
                    style={{
                      justifyContent: 'flex-end',
                      marginTop: 'var(--space-4)',
                    }}
                  >
                    <Button variant="secondary" onClick={reset}>
                      Try another file
                    </Button>
                  </div>
                </div>
              )}
            </CardBody>
          </Card>
        )}
      </div>
    </div>
  )
}
