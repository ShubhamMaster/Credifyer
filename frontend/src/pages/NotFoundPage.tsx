import { Link } from 'react-router-dom'
import { Button } from '@/components/ui'
import './landing.css'

export default function NotFoundPage() {
  return (
    <div className="container not-found">
      <div className="stack" style={{ alignItems: 'center' }}>
        <span className="not-found__code">404</span>
        <h1>Page not found</h1>
        <p className="text-muted" style={{ maxWidth: '44ch' }}>
          That page does not exist. It may have been moved, or the link may be
          out of date.
        </p>
        <div className="row" style={{ marginTop: 'var(--space-4)' }}>
          <Link to="/">
            <Button>Go home</Button>
          </Link>
          <Link to="/verify">
            <Button variant="secondary">Verify a certificate</Button>
          </Link>
        </div>
      </div>
    </div>
  )
}
