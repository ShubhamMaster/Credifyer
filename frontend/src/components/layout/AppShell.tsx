/** Application frame: header, navigation, page slot and footer. */

import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Link, NavLink, useNavigate } from 'react-router-dom'
import { useAuth } from '@/lib/auth'
import { initials } from '@/lib/format'
import { Button } from '@/components/ui'
import {
  ChevronDown,
  History,
  LayoutGrid,
  LogOut,
  ShieldCheck,
  Upload,
} from '@/components/ui/icons'
import './layout.css'

function Brand() {
  return (
    <Link to="/" className="brand" aria-label="Credifyer home">
      <span className="brand__mark">
        <ShieldCheck size={19} />
      </span>
      <span className="brand__text">
        <span className="brand__name">Credifyer</span>
        <span className="brand__tagline">Credential Verification</span>
      </span>
    </Link>
  )
}

const NAV_ITEMS = [
  { to: '/dashboard', label: 'Dashboard', Icon: LayoutGrid },
  { to: '/verify', label: 'Verify', Icon: Upload },
  { to: '/history', label: 'History', Icon: History },
] as const

function UserMenu() {
  const { user, signOut } = useAuth()
  const [open, setOpen] = useState(false)
  const containerRef = useRef<HTMLDivElement>(null)
  const navigate = useNavigate()

  // Close on outside click and on Escape — a dropdown that only closes by
  // re-clicking the trigger traps keyboard users.
  useEffect(() => {
    if (!open) return

    function onPointerDown(event: MouseEvent) {
      if (!containerRef.current?.contains(event.target as Node)) setOpen(false)
    }
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') setOpen(false)
    }

    document.addEventListener('mousedown', onPointerDown)
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('mousedown', onPointerDown)
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [open])

  if (!user) return null

  async function handleSignOut() {
    setOpen(false)
    await signOut()
    navigate('/login', { replace: true })
  }

  return (
    <div className="user-menu" ref={containerRef}>
      <button
        type="button"
        className="user-chip"
        onClick={() => setOpen((value) => !value)}
        aria-expanded={open}
        aria-haspopup="menu"
        aria-label={`Account menu for ${user.full_name}`}
      >
        <span className="user-chip__avatar">{initials(user.full_name)}</span>
        <span className="user-chip__name truncate">{user.full_name}</span>
        <span className="user-chip__caret" aria-hidden="true">
          <ChevronDown size={15} />
        </span>
      </button>

      {open && (
        <div className="user-dropdown" role="menu">
          <div className="user-dropdown__header">
            <div className="user-dropdown__name">{user.full_name}</div>
            <div className="user-dropdown__email">{user.email}</div>
            {user.organization && (
              <div className="user-dropdown__email">{user.organization}</div>
            )}
          </div>
          <button
            type="button"
            role="menuitem"
            className="user-dropdown__item user-dropdown__item--danger"
            onClick={handleSignOut}
          >
            <LogOut size={16} />
            Sign out
          </button>
        </div>
      )}
    </div>
  )
}

export function AppShell({ children }: { children: ReactNode }) {
  const { isAuthenticated } = useAuth()

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main">
        Skip to main content
      </a>

      <header className="app-header">
        <div className="container app-header__inner">
          <Brand />

          {isAuthenticated && (
            <nav className="app-nav" aria-label="Main">
              {NAV_ITEMS.map(({ to, label, Icon }) => (
                <NavLink key={to} to={to} className="app-nav__link">
                  <Icon size={16} />
                  <span>{label}</span>
                </NavLink>
              ))}
            </nav>
          )}

          <div className="spacer" />

          {isAuthenticated ? (
            <UserMenu />
          ) : (
            <div className="row">
              <Link to="/login">
                <Button variant="ghost" size="sm">
                  Sign in
                </Button>
              </Link>
              <Link to="/register">
                <Button size="sm">Create account</Button>
              </Link>
            </div>
          )}
        </div>
      </header>

      <main className="app-main" id="main">
        {children}
      </main>

      <footer className="app-footer">
        <div className="container app-footer__inner">
          <p className="app-footer__note">
            Credifyer computes its verdict from rule-based, evidence-driven
            checks. The language model writes the report; it never decides the
            outcome.
          </p>
          <span>Credifyer v1.0</span>
        </div>
      </footer>
    </div>
  )
}

export function PageHeader({
  title,
  description,
  action,
}: {
  title: string
  description?: string
  action?: ReactNode
}) {
  return (
    <div className="page-header">
      <div>
        <h1 className="page-header__title">{title}</h1>
        {description && <p className="page-header__description">{description}</p>}
      </div>
      {action}
    </div>
  )
}
