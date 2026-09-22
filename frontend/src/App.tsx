/**
 * Routing and top-level composition.
 *
 * Every page except the landing page is lazily loaded, so the initial bundle
 * carries only the shell and whichever route the user actually landed on.
 */

import { lazy, Suspense, type ReactNode } from 'react'
import { Navigate, Route, Routes, useLocation } from 'react-router-dom'
import { AppShell } from '@/components/layout/AppShell'
import { Spinner, ToastViewport } from '@/components/ui'
import { useAuth } from '@/lib/auth'
import LandingPage from '@/pages/LandingPage'

const LoginPage = lazy(() => import('@/pages/LoginPage'))
const RegisterPage = lazy(() => import('@/pages/RegisterPage'))
const DashboardPage = lazy(() => import('@/pages/DashboardPage'))
const VerifyPage = lazy(() => import('@/pages/VerifyPage'))
const ResultPage = lazy(() => import('@/pages/ResultPage'))
const HistoryPage = lazy(() => import('@/pages/HistoryPage'))
const NotFoundPage = lazy(() => import('@/pages/NotFoundPage'))

function RouteFallback() {
  return (
    <div className="route-fallback">
      <Spinner size="lg" />
      <span>Loading…</span>
    </div>
  )
}

/** Redirects to sign-in, remembering where the user was heading. */
function RequireAuth({ children }: { children: ReactNode }) {
  const { isAuthenticated, initialising } = useAuth()
  const location = useLocation()

  // Without this guard a refresh on a protected page flashes the sign-in
  // screen before the stored token has been checked.
  if (initialising) return <RouteFallback />

  if (!isAuthenticated) {
    return (
      <Navigate to="/login" replace state={{ from: location.pathname }} />
    )
  }

  return <>{children}</>
}

/** Keeps a signed-in user off the sign-in and registration pages. */
function RedirectIfAuthed({ children }: { children: ReactNode }) {
  const { isAuthenticated, initialising } = useAuth()

  if (initialising) return <RouteFallback />
  if (isAuthenticated) return <Navigate to="/dashboard" replace />

  return <>{children}</>
}

function HomeRoute() {
  const { isAuthenticated, initialising } = useAuth()

  if (initialising) return <RouteFallback />
  if (isAuthenticated) return <Navigate to="/dashboard" replace />

  return <LandingPage />
}

export default function App() {
  return (
    <AppShell>
      <Suspense fallback={<RouteFallback />}>
        <Routes>
          <Route path="/" element={<HomeRoute />} />

          <Route
            path="/login"
            element={
              <RedirectIfAuthed>
                <LoginPage />
              </RedirectIfAuthed>
            }
          />
          <Route
            path="/register"
            element={
              <RedirectIfAuthed>
                <RegisterPage />
              </RedirectIfAuthed>
            }
          />

          <Route
            path="/dashboard"
            element={
              <RequireAuth>
                <DashboardPage />
              </RequireAuth>
            }
          />
          <Route
            path="/verify"
            element={
              <RequireAuth>
                <VerifyPage />
              </RequireAuth>
            }
          />
          <Route
            path="/results/:id"
            element={
              <RequireAuth>
                <ResultPage />
              </RequireAuth>
            }
          />
          <Route
            path="/history"
            element={
              <RequireAuth>
                <HistoryPage />
              </RequireAuth>
            }
          />

          <Route path="*" element={<NotFoundPage />} />
        </Routes>
      </Suspense>

      <ToastViewport />
    </AppShell>
  )
}
