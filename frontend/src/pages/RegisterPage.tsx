import { useMemo, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { Alert, Button, Card, CardBody, Input } from '@/components/ui'
import { Eye, EyeOff, ShieldCheck } from '@/components/ui/icons'
import { ApiError } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import '@/components/verification/verification.css'

/** Mirrors the server policy in `core/security.validate_password_strength`. */
function passwordProblems(password: string): string[] {
  const problems: string[] = []
  if (password.length < 10) problems.push('at least 10 characters')
  if (!/[A-Z]/.test(password)) problems.push('an uppercase letter')
  if (!/[a-z]/.test(password)) problems.push('a lowercase letter')
  if (!/\d/.test(password)) problems.push('a digit')
  return problems
}

export default function RegisterPage() {
  const { signUp } = useAuth()
  const navigate = useNavigate()

  const [fullName, setFullName] = useState('')
  const [email, setEmail] = useState('')
  const [organization, setOrganization] = useState('')
  const [password, setPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const [touchedPassword, setTouchedPassword] = useState(false)

  const problems = useMemo(() => passwordProblems(password), [password])
  const passwordError =
    touchedPassword && problems.length > 0
      ? `Password needs ${problems.join(', ')}.`
      : undefined

  const canSubmit =
    fullName.trim().length >= 2 && email.includes('@') && problems.length === 0

  async function handleSubmit(event: React.FormEvent) {
    event.preventDefault()
    setError(null)
    setSubmitting(true)

    try {
      await signUp({
        email,
        password,
        full_name: fullName,
        organization: organization.trim() || undefined,
      })
      navigate('/dashboard', { replace: true })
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
          <h1 className="auth-card__title">Create your account</h1>
          <p className="auth-card__subtitle">
            Verify certificates with an auditable evidence trail.
          </p>
        </div>

        <Card>
          <CardBody>
            <form className="auth-form" onSubmit={handleSubmit} noValidate>
              {error && <Alert tone="danger">{error}</Alert>}

              <Input
                label="Full name"
                value={fullName}
                onChange={(event) => setFullName(event.target.value)}
                placeholder="Priya Nair"
                autoComplete="name"
                required
                autoFocus
              />

              <Input
                label="Email address"
                type="email"
                value={email}
                onChange={(event) => setEmail(event.target.value)}
                placeholder="you@example.com"
                autoComplete="email"
                required
              />

              <Input
                label="Organisation"
                value={organization}
                onChange={(event) => setOrganization(event.target.value)}
                placeholder="Your employer or institution"
                autoComplete="organization"
                hint="Optional. Shown on reports you generate, for the audit trail."
              />

              <Input
                label="Password"
                type={showPassword ? 'text' : 'password'}
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                onBlur={() => setTouchedPassword(true)}
                placeholder="At least 10 characters"
                autoComplete="new-password"
                required
                error={passwordError}
                hint="At least 10 characters, with upper and lower case and a digit."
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
                disabled={!canSubmit}
              >
                Create account
              </Button>
            </form>

            <p className="auth-footer">
              Already have an account? <Link to="/login">Sign in</Link>
            </p>
          </CardBody>
        </Card>
      </div>
    </div>
  )
}
