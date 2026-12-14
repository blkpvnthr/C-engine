import { useEffect, useMemo, useState } from 'react'
import { Plus, X } from 'lucide-react'
import { usePolling } from '../api/hooks'
import { tradingApi } from '../api/client'
import { fmtPct, fmtUsd } from '../format'
import { Card, DataStateBadge, Pill } from './ui'

export function WatchlistPanel({ account }: { account: string }) {
  const [symbols, setSymbols] = useState<string[]>([])
  const [loaded, setLoaded] = useState(false)
  const [input, setInput] = useState('')

  // Load persisted watchlist for the account (re-loads on account switch).
  useEffect(() => {
    let active = true
    setLoaded(false)
    tradingApi.watchlist(account).then((w) => { if (active) { setSymbols(w.symbols); setLoaded(true) } })
      .catch(() => { if (active) { setSymbols([]); setLoaded(true) } })
    return () => { active = false }
  }, [account])

  const persist = (next: string[]) => {
    setSymbols(next)
    tradingApi.setWatchlist(account, next).catch(() => { /* non-fatal; UI already updated */ })
  }
  const add = () => {
    const s = input.toUpperCase().trim()
    if (s && !symbols.includes(s)) persist([...symbols, s])
    setInput('')
  }
  const remove = (s: string) => persist(symbols.filter((x) => x !== s))

  const quotes = usePolling(
    (sig) => (symbols.length ? tradingApi.quote(account, symbols, sig) : Promise.resolve(null as never)),
    [account, symbols.join(',')],
    8000,
  )
  const q = quotes.data?.data ?? {}

  const rows = useMemo(() => symbols.map((s) => ({ symbol: s, ...(q[s] ?? { price: null, change_pct: null, stale: true }) })), [symbols, q])

  return (
    <Card title="Market Watchlist"
      right={quotes.data ? <DataStateBadge state={quotes.data.state} detail="live quotes via IEX" /> : undefined}>
      <div style={{ display: 'flex', gap: 6, marginBottom: 8 }}>
        <input className="cengine-input" placeholder="add symbol (e.g. AAPL)" value={input}
          onChange={(e) => setInput(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && add()} aria-label="Add symbol" />
        <button className="cengine-btn cengine-btn--accent" onClick={add} aria-label="Add"><Plus size={14} /></button>
      </div>
      <table className="cengine-table">
        <thead><tr><th>Symbol</th><th className="n">% Chg</th><th className="n">Last</th><th /></tr></thead>
        <tbody>
          {loaded && rows.length === 0 && (
            <tr><td colSpan={4} style={{ textAlign: 'center', color: 'var(--text-muted)', padding: 14 }}>watchlist empty</td></tr>
          )}
          {rows.map((r) => (
            <tr key={r.symbol}>
              <td style={{ fontWeight: 600 }}>{r.symbol}</td>
              <td className={`n ${r.change_pct == null ? 'muted' : r.change_pct > 0 ? 'pos' : r.change_pct < 0 ? 'neg' : 'muted'}`}>
                {r.stale ? <Pill tone="stale">stale</Pill> : fmtPct(r.change_pct)}
              </td>
              <td className="n">{fmtUsd(r.price)}</td>
              <td style={{ width: 24 }}>
                <button className="cengine-nav-item" style={{ margin: 0, padding: 2, width: 'auto' }}
                  onClick={() => remove(r.symbol)} aria-label={`Remove ${r.symbol}`}><X size={13} /></button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </Card>
  )
}
