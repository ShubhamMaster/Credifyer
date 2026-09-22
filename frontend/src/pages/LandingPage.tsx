import { Link } from 'react-router-dom'
import { Button } from '@/components/ui'
import {
  Briefcase,
  Building,
  Calendar,
  FileText,
  Fingerprint,
  ScanEye,
  Sparkles,
} from '@/components/ui/icons'
import './landing.css'

const FEATURES = [
  {
    Icon: FileText,
    title: 'Structured field extraction',
    body: 'OCR reads the issuing organisation, recipient, role, dates and certificate number, and reports how confident it is in each one.',
  },
  {
    Icon: Building,
    title: 'Organisation verification',
    body: 'Confirms the named organisation actually exists and has a genuine web presence — the gap that blockchain and forensic systems both leave open.',
  },
  {
    Icon: Briefcase,
    title: 'Role plausibility',
    body: 'Checks whether the claimed role, course or programme is credible for that particular organisation, not merely credible in general.',
  },
  {
    Icon: Calendar,
    title: 'Internal consistency',
    body: 'Catches a certificate that contradicts itself: dates out of order, a duration that does not match the period, missing parties.',
  },
  {
    Icon: Fingerprint,
    title: 'Integrity signals',
    body: 'Verifies any digital signature, QR code or published SHA-256 hash, and records the fingerprint so the result stays reproducible.',
  },
  {
    Icon: ScanEye,
    title: 'Image forensics',
    body: 'Detects copy-move, splicing, removal and retouching using Error Level Analysis, keypoint matching, noise residuals and JPEG ghosts.',
  },
]

export default function LandingPage() {
  return (
    <>
      <section className="hero">
        <span className="hero__orb hero__orb--one" aria-hidden="true" />
        <span className="hero__orb hero__orb--two" aria-hidden="true" />

        <div className="container">
          <div className="hero__inner">
            <span className="hero__eyebrow">
              <Sparkles size={14} />
              Evidence-based credential verification
            </span>

            <h1 className="hero__title">
              Know whether a certificate is{' '}
              <span className="hero__gradient-text">real</span> — and see
              exactly why.
            </h1>

            <p className="hero__lead">
              Credifyer checks a certificate the way a careful reviewer would:
              it reads the document, confirms the organisation exists, tests
              whether the claims hold together, and looks for signs the image
              was edited. Every conclusion traces back to a specific piece of
              evidence.
            </p>

            <div className="hero__actions">
              <Link to="/register">
                <Button size="lg">Get started</Button>
              </Link>
              <Link to="/login">
                <Button size="lg" variant="secondary">
                  Sign in
                </Button>
              </Link>
            </div>

            <p className="hero__note">
              Works on any certificate — the issuer does not need to have
              joined any verification scheme.
            </p>
          </div>
        </div>
      </section>

      <section className="features">
        <div className="container">
          <h2 className="features__title">Six independent checks</h2>
          <p className="features__subtitle">
            Each one gathers evidence on its own. The verdict is computed from
            all of them together, and any check that finds nothing conclusive
            says so rather than guessing.
          </p>

          <div className="grid grid--auto" style={{ ['--grid-min' as string]: '290px' }}>
            {FEATURES.map(({ Icon, title, body }, index) => (
              <article
                className="feature"
                key={title}
                style={{ ['--index' as string]: index }}
              >
                <span className="feature__icon">
                  <Icon size={21} />
                </span>
                <h3 className="feature__title">{title}</h3>
                <p className="feature__body">{body}</p>
              </article>
            ))}
          </div>
        </div>
      </section>

      <section className="guarantee">
        <div className="container">
          <div className="guarantee__card">
            <h2 className="guarantee__title">
              The AI writes the report. It never decides the verdict.
            </h2>
            <p className="guarantee__body">
              Credifyer gathers evidence first and computes the outcome from
              rule-based checks over that evidence. Only then is a language
              model asked to turn the record into readable prose — and its
              output is checked against the evidence before you ever see it. If
              the model is unavailable, the report is generated deterministically
              instead. The verdict is identical either way.
            </p>
          </div>
        </div>
      </section>
    </>
  )
}
