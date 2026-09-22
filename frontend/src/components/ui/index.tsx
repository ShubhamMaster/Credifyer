/**
 * UI primitives.
 *
 * Every component binds to semantic tokens only. Tone-aware components take a
 * `tone` and spread the matching CSS variables, so a colour decision lives in
 * tokens.css rather than in any component.
 */

import {
  forwardRef,
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
  type ButtonHTMLAttributes,
  type InputHTMLAttributes,
  type ReactNode,
} from 'react'
import { toneVars, type Tone } from '@/theme/theme'
import { AlertCircle, AlertTriangle, Check, Info, X } from './icons'
import './ui.css'

/* ---------------------------------------------------------------- Button --*/

type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'soft' | 'danger'
type ButtonSize = 'sm' | 'md' | 'lg'

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant
  size?: ButtonSize
  /** Renders a spinner and disables the button. */
  loading?: boolean
  block?: boolean
  iconOnly?: boolean
  leadingIcon?: ReactNode
  trailingIcon?: ReactNode
}

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(
  function Button(
    {
      variant = 'primary',
      size = 'md',
      loading = false,
      block = false,
      iconOnly = false,
      leadingIcon,
      trailingIcon,
      children,
      className = '',
      disabled,
      type = 'button',
      ...props
    },
    ref,
  ) {
    const classes = [
      'btn',
      `btn--${variant}`,
      size !== 'md' && `btn--${size}`,
      block && 'btn--block',
      iconOnly && 'btn--icon',
      className,
    ]
      .filter(Boolean)
      .join(' ')

    return (
      <button
        ref={ref}
        type={type}
        className={classes}
        disabled={disabled || loading}
        // Announces the busy state to screen readers, which a spinner alone
        // does not.
        aria-busy={loading || undefined}
        {...props}
      >
        {loading ? (
          <Spinner onPrimary={variant === 'primary' || variant === 'danger'} />
        ) : (
          leadingIcon
        )}
        {children}
        {!loading && trailingIcon}
      </button>
    )
  },
)

/* --------------------------------------------------------------- Spinner --*/

export function Spinner({
  size = 'md',
  onPrimary = false,
  label = 'Loading',
}: {
  size?: 'md' | 'lg'
  onPrimary?: boolean
  label?: string
}) {
  const classes = [
    'spinner',
    size === 'lg' && 'spinner--lg',
    onPrimary && 'spinner--on-primary',
  ]
    .filter(Boolean)
    .join(' ')

  return <span className={classes} role="status" aria-label={label} />
}

/* ------------------------------------------------------------------ Card --*/

export function Card({
  children,
  className = '',
  flat = false,
  interactive = false,
  ...props
}: {
  children: ReactNode
  className?: string
  flat?: boolean
  interactive?: boolean
} & React.HTMLAttributes<HTMLDivElement>) {
  const classes = [
    'card',
    flat && 'card--flat',
    interactive && 'card--interactive',
    className,
  ]
    .filter(Boolean)
    .join(' ')

  return (
    <div className={classes} {...props}>
      {children}
    </div>
  )
}

export function CardHeader({
  title,
  subtitle,
  action,
}: {
  title: ReactNode
  subtitle?: ReactNode
  action?: ReactNode
}) {
  return (
    <div className="card__header">
      <div>
        <div className="card__title">{title}</div>
        {subtitle && <div className="card__subtitle">{subtitle}</div>}
      </div>
      {action}
    </div>
  )
}

export function CardBody({
  children,
  tight = false,
  className = '',
}: {
  children: ReactNode
  tight?: boolean
  className?: string
}) {
  return (
    <div
      className={`card__body ${tight ? 'card__body--tight' : ''} ${className}`.trim()}
    >
      {children}
    </div>
  )
}

export function CardFooter({ children }: { children: ReactNode }) {
  return <div className="card__footer">{children}</div>
}

/* ----------------------------------------------------------------- Badge --*/

export function Badge({
  children,
  tone = 'neutral',
  solid = false,
  dot = false,
  size = 'sm',
}: {
  children: ReactNode
  tone?: Tone
  solid?: boolean
  dot?: boolean
  size?: 'sm' | 'lg'
}) {
  const classes = ['badge', solid && 'badge--solid', size === 'lg' && 'badge--lg']
    .filter(Boolean)
    .join(' ')

  return (
    <span className={classes} style={toneVars(tone)}>
      {dot && <span className="badge__dot" />}
      {children}
    </span>
  )
}

/* ----------------------------------------------------------------- Input --*/

interface InputProps extends InputHTMLAttributes<HTMLInputElement> {
  label?: string
  hint?: string
  error?: string
  required?: boolean
  affix?: ReactNode
}

export const Input = forwardRef<HTMLInputElement, InputProps>(function Input(
  { label, hint, error, required, affix, className = '', id, ...props },
  ref,
) {
  const generatedId = useId()
  const inputId = id ?? generatedId
  const hintId = `${inputId}-hint`
  const errorId = `${inputId}-error`

  const describedBy = [hint && hintId, error && errorId]
    .filter(Boolean)
    .join(' ')

  return (
    <div className="field">
      {label && (
        <label className="field__label" htmlFor={inputId}>
          {label}
          {required && (
            <span className="field__required" aria-hidden="true">
              *
            </span>
          )}
        </label>
      )}

      <div className="field__control">
        <input
          ref={ref}
          id={inputId}
          className={[
            'input',
            error && 'input--invalid',
            affix && 'input--with-affix',
            className,
          ]
            .filter(Boolean)
            .join(' ')}
          aria-invalid={error ? true : undefined}
          aria-describedby={describedBy || undefined}
          required={required}
          {...props}
        />
        {affix}
      </div>

      {hint && !error && (
        <span className="field__hint" id={hintId}>
          {hint}
        </span>
      )}
      {error && (
        // role="alert" so the message is announced the moment it appears,
        // rather than only when focus reaches the field.
        <span className="field__error" id={errorId} role="alert">
          <AlertCircle size={13} />
          {error}
        </span>
      )}
    </div>
  )
})

/* ------------------------------------------------------------ ProgressBar --*/

export function ProgressBar({
  value,
  indeterminate = false,
  label,
}: {
  value?: number
  indeterminate?: boolean
  label?: string
}) {
  const clamped = Math.max(0, Math.min(100, value ?? 0))

  return (
    <div
      className={`progress ${indeterminate ? 'progress--indeterminate' : ''}`}
      role="progressbar"
      aria-valuenow={indeterminate ? undefined : clamped}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-label={label ?? 'Progress'}
    >
      <div
        className="progress__fill"
        style={indeterminate ? undefined : { width: `${clamped}%` }}
      />
    </div>
  )
}

/* ------------------------------------------------------------------ Alert --*/

const TONE_ICONS: Record<Tone, typeof Info> = {
  success: Check,
  warning: AlertTriangle,
  danger: AlertCircle,
  info: Info,
  neutral: Info,
}

export function Alert({
  tone = 'info',
  title,
  children,
}: {
  tone?: Tone
  title?: string
  children: ReactNode
}) {
  const IconComponent = TONE_ICONS[tone]

  return (
    <div className="alert" style={toneVars(tone)} role="alert">
      <span className="alert__icon">
        <IconComponent size={18} />
      </span>
      <div>
        {title && <div className="alert__title">{title}</div>}
        <div className="alert__body">{children}</div>
      </div>
    </div>
  )
}

/* ------------------------------------------------------------- EmptyState --*/

export function EmptyState({
  icon,
  title,
  description,
  action,
}: {
  icon?: ReactNode
  title: string
  description?: string
  action?: ReactNode
}) {
  return (
    <div className="empty">
      {icon && <div className="empty__icon">{icon}</div>}
      <div className="empty__title">{title}</div>
      {description && <p className="empty__description">{description}</p>}
      {action && <div className="empty__action">{action}</div>}
    </div>
  )
}

/* ------------------------------------------------------------------ Tabs --*/

export function Tabs<T extends string>({
  tabs,
  active,
  onChange,
  ariaLabel,
}: {
  tabs: ReadonlyArray<{ id: T; label: string; count?: number }>
  active: T
  onChange: (id: T) => void
  ariaLabel: string
}) {
  return (
    <div className="tabs" role="tablist" aria-label={ariaLabel}>
      {tabs.map((tab) => (
        <button
          key={tab.id}
          type="button"
          role="tab"
          className="tab"
          aria-selected={tab.id === active}
          onClick={() => onChange(tab.id)}
        >
          {tab.label}
          {tab.count !== undefined && ` (${tab.count})`}
        </button>
      ))}
    </div>
  )
}

/* --------------------------------------------------------------- Tooltip --*/

export function Tooltip({
  content,
  children,
}: {
  content: string
  children: ReactNode
}) {
  const [visible, setVisible] = useState(false)

  return (
    <span
      className="tooltip-wrapper"
      onMouseEnter={() => setVisible(true)}
      onMouseLeave={() => setVisible(false)}
      // Keyboard users need the tooltip too, not just mouse users.
      onFocus={() => setVisible(true)}
      onBlur={() => setVisible(false)}
    >
      {children}
      {visible && (
        <span className="tooltip" role="tooltip">
          {content}
        </span>
      )}
    </span>
  )
}

/* ----------------------------------------------------------------- Toast --*/

export interface ToastMessage {
  id: number
  tone: Tone
  title: string
  message?: string
}

let toastCounter = 0
const toastListeners = new Set<(toast: ToastMessage) => void>()

/** Show a toast from anywhere, including outside React. */
export function toast(
  title: string,
  options: { tone?: Tone; message?: string } = {},
): void {
  const entry: ToastMessage = {
    id: ++toastCounter,
    tone: options.tone ?? 'info',
    title,
    message: options.message,
  }
  toastListeners.forEach((listener) => listener(entry))
}

const TOAST_DURATION_MS = 5000

export function ToastViewport() {
  const [messages, setMessages] = useState<ToastMessage[]>([])
  const timers = useRef(new Map<number, ReturnType<typeof setTimeout>>())

  const dismiss = useCallback((id: number) => {
    setMessages((current) => current.filter((m) => m.id !== id))
    const timer = timers.current.get(id)
    if (timer) {
      clearTimeout(timer)
      timers.current.delete(id)
    }
  }, [])

  useEffect(() => {
    const listener = (entry: ToastMessage) => {
      setMessages((current) => [...current, entry])
      timers.current.set(
        entry.id,
        setTimeout(() => dismiss(entry.id), TOAST_DURATION_MS),
      )
    }

    toastListeners.add(listener)
    const pending = timers.current
    return () => {
      toastListeners.delete(listener)
      // Clear on unmount so a pending dismiss cannot setState after teardown.
      pending.forEach(clearTimeout)
      pending.clear()
    }
  }, [dismiss])

  if (messages.length === 0) return null

  return (
    // aria-live="polite" announces toasts without interrupting the user.
    <div className="toast-viewport" aria-live="polite" aria-atomic="false">
      {messages.map((entry) => {
        const IconComponent = TONE_ICONS[entry.tone]
        return (
          <div key={entry.id} className="toast" style={toneVars(entry.tone)}>
            <span className="toast__icon">
              <IconComponent size={18} />
            </span>
            <div className="toast__content">
              <div className="toast__title">{entry.title}</div>
              {entry.message && (
                <div className="toast__message">{entry.message}</div>
              )}
            </div>
            <button
              type="button"
              className="toast__close"
              onClick={() => dismiss(entry.id)}
              aria-label="Dismiss notification"
            >
              <X size={14} />
            </button>
          </div>
        )
      })}
    </div>
  )
}

/* -------------------------------------------------------------- Skeleton --*/

export function Skeleton({
  width,
  height,
  circle = false,
  className = '',
}: {
  width?: string | number
  height?: string | number
  circle?: boolean
  className?: string
}) {
  return (
    <span
      className={`skeleton ${circle ? 'skeleton--circle' : 'skeleton--text'} ${className}`.trim()}
      style={{
        display: 'block',
        width: typeof width === 'number' ? `${width}px` : width,
        height: typeof height === 'number' ? `${height}px` : height,
      }}
      aria-hidden="true"
    />
  )
}
