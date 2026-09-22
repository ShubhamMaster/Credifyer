import { useState } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import { Alert, Button, Card, CardBody, Input } from '@/components/ui'
import { Eye, EyeOff, ShieldCheck } from '@/components/ui/icons'
import { ApiError } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import '@/components/verification/verification.css'

export default function LoginPage() {
  const { signIn } = useAuth()
  const navigate = useNavigate()
  const location = useLocation()

  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)

  // Return the user to wherever they were headed before the redirect.
  const from =
    (location.state as { from?: string } | null)?.from ?? '/dashboard'

  async function handleSubmit(event: React.FormEvent) {
    event.preventDefault()
    setError(null)
    setSubmitting(true)

    try {
      await signIn(email, password)
      navigate(from, { replace: true })
    } catch (cause) {
      setError(
        cause instanceof ApiError
          ? cause.detail
          : 'Something went wrong. Please try again.',
      )
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="container auth-page">
      <div className="auth-card">
        <div className="auth-card__header">
          <span className="auth-card__icon">
            <ShieldCheck size={26} />
          </span>
          <h1 className="auth-card__title">Welcome back</h1>
          <p className="auth-card__subtitle">
            Sign in to verify certificates and review past results.
          </p>
        </div>

        <Card>
          <CardBody>
            <form className="auth-form" onSubmit={handleSubmit} noValidate>
              {error && <Alert tone="danger">{error}</Alert>}

              <Input
                label="Email address"
                type="email"
                value={email}
                onChange={(event) => setEmail(event.target.value)}
                placeholder="you@example.com"
                autoComplete="email"
                required
                autoFocus
              />

              <Input
                label="Password"
                type={showPassword ? 'text' : 'password'}
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                placeholder="Your password"
                autoComplete="current-password"
                required
                affix={
                  <button
                    type="button"
                    className="field__affix"
                    onClick={() => setShowPassword((value) => !value)}
                    aria-label={
                      showPassword ? 'Hide password' : 'Show password'
                    }
                  >
                    {showPassword ? <EyeOff size={16} /> : <Eye size={16} />}
                  </button>
                }
              />

              <Button
                type="submit"
                size="lg"
                block
                loading={submitting}
                disabled={!email || !password}
              >
                Sign in
              </Button>
            </form>

            <p className="auth-footer">
              Don&apos;t have an account? <Link to="/register">Create one</Link>
            </p>
          </CardBody>
        </Card>
      </div>
    </div>
  )
}
