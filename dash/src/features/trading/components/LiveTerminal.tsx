import { useEffect, useMemo, useRef, useState } from 'react'
import { Download, Maximize2, Minimize2, Pause, Play, Trash2 } from 'lucide-react'
import { useTerminal } from '../api/useTerminal'
import { fmtClock } from '../format'
import { Dot } from './ui'

const SEVERITIES = ['all', 'error', 'warn', 'info'] as const

export function LiveTerminal({ account, height = 260, title = 'Live Engine Terminal' }: {
  account: string
  height?: number
  title?: string
}) {
  const [severity, setSeverity] = useState<string>('all')
  const [symbol, setSymbol] = useState('')
  const [search, setSearch] = useState('')
  const [paused, setPaused] = useState(false)
  const [autoScroll, setAutoScroll] = useState(true)
  const [fullscreen, setFullscreen] = useState(false)

  // Server-side filters are applied via the socket query (re-subscribes). Symbol/search
  // are debounced into the socket key by passing them straight through (cheap here).
  const { lines, status, lastUpdate, dropped, clear } = useTerminal({
    account,
    severity: severity === 'all' ? null : severity,
    symbol: symbol.trim() || null,
    search: search.trim() || null,
    paused,
  })

  const scrollRef = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (autoScroll && !paused && scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight
    }
  }, [lines, autoScroll, paused])

  const statusColor = status === 'open' ? 'var(--positive)' : status === 'connecting' ? '#b45309' : 'var(--negative)'
  const ageLabel = lastUpdate ? `${Math.max(0, Math.round((Date.now() - lastUpdate) / 1000))}s ago` : '—'

  const exportLog = () => {
    const text = lines.map((l) => `${fmtClock(l.ts_ns)} [${l.account}] ${l.message}`).join('\n')
    const url = URL.createObjectURL(new Blob([text], { type: 'text/plain' }))
    const a = document.createElement('a')
    a.href = url
    a.download = `cengine-${account}-terminal-${new Date().toISOString().slice(0, 19)}.log`
    a.click()
    URL.revokeObjectURL(url)
  }

  const bodyHeight = useMemo(() => (fullscreen ? 'calc(100vh - 150px)' : height), [fullscreen, height])

  return (
    <section
      className="cengine-card"
      style={fullscreen ? { position: 'fixed', inset: 16, zIndex: 60, display: 'flex', flexDirection: 'column' } : undefined}
    >
      <header className="cengine-card__head" style={{ flexWrap: 'wrap', gap: 8 }}>
        <span className="cengine-card__title" style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <Dot color={statusColor} />{title} · {account}
        </span>
        <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
          <div className="cengine-seg" role="group" aria-label="Severity filter">
            {SEVERITIES.map((s) => (
              <button key={s} aria-pressed={severity === s} onClick={() => setSeverity(s)}>{s}</button>
            ))}
          </div>
          <input className="cengine-input" style={{ width: 90 }} placeholder="symbol"
            value={symbol} onChange={(e) => setSymbol(e.target.value.toUpperCase())} aria-label="Filter by symbol" />
          <input className="cengine-input" style={{ width: 110 }} placeholder="search"
            value={search} onChange={(e) => setSearch(e.target.value)} aria-label="Search terminal" />
          <button className="cengine-btn" style={{ padding: '6px 8px' }} onClick={() => setPaused((p) => !p)}
            aria-pressed={paused} title={paused ? 'Resume display' : 'Pause display (engine keeps running)'}>
            {paused ? <Play size={14} /> : <Pause size={14} />}
          </button>
          <button className="cengine-btn" style={{ padding: '6px 8px' }} onClick={clear} title="Clear visible output (logs are not deleted)">
            <Trash2 size={14} />
          </button>
          <button className="cengine-btn" style={{ padding: '6px 8px' }} onClick={exportLog} title="Export visible log">
            <Download size={14} />
          </button>
          <button className="cengine-btn" style={{ padding: '6px 8px' }} onClick={() => setFullscreen((f) => !f)} title="Fullscreen">
            {fullscreen ? <Minimize2 size={14} /> : <Maximize2 size={14} />}
          </button>
        </div>
      </header>

      <div ref={scrollRef} className="cengine-term" style={{ height: bodyHeight, flex: fullscreen ? 1 : undefined }}
        onScroll={(e) => {
          const el = e.currentTarget
          const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 24
          if (atBottom !== autoScroll) setAutoScroll(atBottom)
        }}>
        {lines.length === 0 && (
          <div className="muted" style={{ padding: 8 }}>
            {status === 'open' ? 'connected — waiting for engine output…' : status === 'connecting' ? 'connecting to engine journal…' : 'disconnected — retrying…'}
          </div>
        )}
        {lines.map((l) => (
          <div key={l.id} className="cengine-term__line">
            <span className="cengine-term__ts">{fmtClock(l.ts_ns)}</span>
            <span className={`cengine-term__msg--${l.severity}`} style={{ flex: 1 }}>{l.message}</span>
          </div>
        ))}
      </div>

      <footer style={{ display: 'flex', gap: 12, padding: '6px 12px', borderTop: '1px solid var(--divider)', fontSize: 10.5 }} className="muted">
        <span style={{ color: statusColor }}>{status}</span>
        <span>{lines.length} lines{paused ? ' · PAUSED (display only)' : ''}</span>
        <span>updated {ageLabel}</span>
        {dropped > 0 && <span className="neg">dropped {dropped} (backpressure)</span>}
        <span style={{ marginLeft: 'auto' }}>auto-scroll {autoScroll ? 'on' : 'off'}</span>
      </footer>
    </section>
  )
}
