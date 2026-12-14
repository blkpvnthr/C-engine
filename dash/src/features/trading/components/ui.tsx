import type { ReactNode } from 'react'
import type { DataState } from '../api/types'

export function Card({ title, right, children, className = '', bodyClassName = '' }: {
  title?: ReactNode
  right?: ReactNode
  children: ReactNode
  className?: string
  bodyClassName?: string
}) {
  return (
    <section className={`cengine-card ${className}`}>
      {(title || right) && (
        <header className="cengine-card__head">
          <span className="cengine-card__title">{title}</span>
          {right}
        </header>
      )}
      <div className={`cengine-card__body ${bodyClassName}`}>{children}</div>
    </section>
  )
}

export function Pill({ tone = 'default', children }: {
  tone?: 'default' | 'ok' | 'stale' | 'down' | 'accent'
  children: ReactNode
}) {
  const cls = tone === 'default' ? '' : `cengine-pill--${tone}`
  return <span className={`cengine-pill ${cls}`}>{children}</span>
}

const STATE_TONE: Record<DataState, 'ok' | 'stale' | 'down'> = {
  ok: 'ok', stale: 'stale', unavailable: 'down',
}
const STATE_LABEL: Record<DataState, string> = {
  ok: 'LIVE', stale: 'STALE', unavailable: 'UNAVAILABLE',
}

/** Explicit freshness indicator — the dashboard must never imply fresh when it isn't. */
export function DataStateBadge({ state, detail }: { state: DataState; detail?: string | null }) {
  return (
    <Pill tone={STATE_TONE[state]}>
      <span className="cengine-dot" style={{ background: 'currentColor' }} aria-hidden />
      <span title={detail ?? undefined}>{STATE_LABEL[state]}</span>
    </Pill>
  )
}

export function Dot({ color }: { color: string }) {
  return <span className="cengine-dot" style={{ background: color }} aria-hidden />
}

export function EmptyRow({ cols, children }: { cols: number; children: ReactNode }) {
  return (
    <tr>
      <td colSpan={cols} style={{ textAlign: 'center', padding: '18px', color: 'var(--text-muted)' }}>
        {children}
      </td>
    </tr>
  )
}
