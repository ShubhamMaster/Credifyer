/**
 * Authentication context.
 *
 * Restores the session on mount from the stored token, exposes sign-in /
 * sign-up / sign-out, and renders nothing routable until that restore settles
 * — otherwise a refresh on a protected page flashes the sign-in screen before
 * the token check completes.
 */

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react'
import { api, ApiError, setSessionExpiredHandler, tokens } from './api'
import type { User } from './types'

interface AuthState {
  user: User | null
  /** True until the initial token check has finished. */
  initialising: boolean
  signIn: (email: string, password: string) => Promise<void>
  signUp: (payload: {
    email: string
    password: string
    full_name: string
    organization?: string
  }) => Promise<void>
  signOut: () => Promise<void>
  isAuthenticated: boolean
}

const AuthContext = createContext<AuthState | null>(null)

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null)
  const [initialising, setInitialising] = useState(true)

  // Restore the session once, on mount.
  useEffect(() => {
    let cancelled = false

    async function restore() {
      if (!tokens.access) {
        if (!cancelled) setInitialising(false)
        return
      }

      try {
        const profile = await api.auth.me()
        if (!cancelled) setUser(profile)
      } catch (error) {
        // An expired access token is the normal case here: the client already
        // attempted a refresh inside `api`, so reaching this means the refresh
        // token is gone too.
        if (error instanceof ApiError && error.isAuthError) tokens.clear()
      } finally {
        if (!cancelled) setInitialising(false)
      }
    }

    void restore()
    return () => {
      cancelled = true
    }
  }, [])

  // Let the API client drop the user when a refresh ultimately fails.
  useEffect(() => {
    setSessionExpiredHandler(() => setUser(null))
  }, [])

  const signIn = useCallback(async (email: string, password: string) => {
    const response = await api.auth.login(email, password)
    tokens.set(response.access_token, response.refresh_token)
    setUser(response.user)
  }, [])

  const signUp = useCallback(
    async (payload: {
      email: string
      password: string
      full_name: string
      organization?: string
    }) => {
      const response = await api.auth.register(payload)
      tokens.set(response.access_token, response.refresh_token)
      setUser(response.user)
    },
    [],
  )

  const signOut = useCallback(async () => {
    try {
      await api.auth.logout()
    } catch {
      // A failed logout call must not strand the user in a signed-in UI;
      // clearing local tokens is what actually ends the session.
    } finally {
      tokens.clear()
      setUser(null)
    }
  }, [])

  const value = useMemo<AuthState>(
    () => ({
      user,
      initialising,
      signIn,
      signUp,
      signOut,
      isAuthenticated: user !== null,
    }),
    [user, initialising, signIn, signUp, signOut],
  )

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export function useAuth(): AuthState {
  const context = useContext(AuthContext)
  if (!context) {
    throw new Error('useAuth must be used inside an <AuthProvider>.')
  }
  return context
}
