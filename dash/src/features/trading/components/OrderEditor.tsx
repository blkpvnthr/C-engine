import { useEffect, useRef, useState } from 'react'
import { AlertTriangle, Check, X } from 'lucide-react'
import { tradingApi } from '../api/client'
import type { AccountInfo, OrderPreviewRequest, OrderPreviewResponse } from '../api/types'
import { fmtUsd } from '../format'
import { Card, Pill } from './ui'

type Mode = 'shares' | 'notional'
type OType = 'market' | 'limit' | 'stop' | 'stop_limit'

function newKey(): string {
  // idempotency key: timestamp + random suffix (no Date import needed beyond now()).
  return `ui-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`
}

export function OrderEditor({ account, info }: { account: string; info: AccountInfo | undefined }) {
  const isLive = info?.environment === 'live'
  const [symbol, setSymbol] = useState('')
  const [mode, setMode] = useState<Mode>('shares')
  const [qty, setQty] = useState('')
  const [notional, setNotional] = useState('')
  const [otype, setOtype] = useState<OType>('market')
  const [limit, setLimit] = useState('')
  const [stop, setStop] = useState('')
  const [tif, setTif] = useState('day')
  const [ext, setExt] = useState(false)
  const [side, setSide] = useState<'buy' | 'sell'>('buy')

  const [preview, setPreview] = useState<OrderPreviewResponse | null>(null)
  const [previewing, setPreviewing] = useState(false)
  const [confirm, setConfirm] = useState<null | { side: 'buy' | 'sell' }>(null)
  const [confirmLive, setConfirmLive] = useState(false)
  const [result, setResult] = useState<string | null>(null)
  const debounce = useRef<number | null>(null)

  const buildReq = (s: 'buy' | 'sell'): OrderPreviewRequest => ({
    symbol: symbol.toUpperCase().trim(), side: s, type: otype, time_in_force: tif,
    qty: mode === 'shares' && qty ? Number(qty) : null,
    notional: mode === 'notional' && notional ? Number(notional) : null,
    limit_price: limit ? Number(limit) : null,
    stop_price: stop ? Number(stop) : null,
    extended_hours: ext,
  })

  // Debounced inline preview (read-only) so the trader sees validation + est value live.
  useEffect(() => {
    if (debounce.current) window.clearTimeout(debounce.current)
    const ready = symbol.trim() && ((mode === 'shares' && Number(qty) > 0) || (mode === 'notional' && Number(notional) > 0))
    if (!ready) { setPreview(null); return }
    debounce.current = window.setTimeout(() => {
      setPreviewing(true)
      tradingApi.previewOrder(account, buildReq(side))
        .then(setPreview).catch(() => setPreview(null)).finally(() => setPreviewing(false))
    }, 450)
    return () => { if (debounce.current) window.clearTimeout(debounce.current) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [account, symbol, mode, qty, notional, otype, limit, stop, tif, ext, side])

  const openConfirm = (s: 'buy' | 'sell') => { setSide(s); setResult(null); setConfirmLive(false); setConfirm({ side: s }) }

  const submit = async () => {
    if (!confirm) return
    try {
      const res = await tradingApi.submitOrder(account, { ...buildReq(confirm.side), idempotency_key: newKey(), confirm_live: confirmLive })
      setResult(`${res.status.toUpperCase()}: ${res.detail}`)
      if (res.status === 'enqueued') setConfirm(null)
    } catch (e) {
      setResult(`ERROR: ${(e as Error).message}`)
    }
  }

  const acceptable = preview?.acceptable ?? false

  return (
    <Card title="Order Editor" right={<Pill tone={isLive ? 'down' : 'accent'}>{isLive ? 'LIVE' : 'PAPER'}</Pill>}>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
        <div className="cengine-field">
          <label>Symbol</label>
          <input className="cengine-input" value={symbol} onChange={(e) => setSymbol(e.target.value.toUpperCase())}
            placeholder="e.g. SPY" aria-label="Order symbol" />
        </div>

        <div className="cengine-field">
          <label>Quantity</label>
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
            <div className="cengine-seg" role="group" aria-label="Quantity mode" style={{ flex: '0 0 auto' }}>
              <button aria-pressed={mode === 'shares'} onClick={() => setMode('shares')}>Shares</button>
              <button aria-pressed={mode === 'notional'} onClick={() => setMode('notional')}>$ Notl</button>
            </div>
            {mode === 'shares'
              ? <input className="cengine-input num" style={{ flex: 1, minWidth: 80, width: 'auto' }} value={qty} onChange={(e) => setQty(e.target.value)} placeholder="0" inputMode="decimal" aria-label="Share quantity" />
              : <input className="cengine-input num" style={{ flex: 1, minWidth: 80, width: 'auto' }} value={notional} onChange={(e) => setNotional(e.target.value)} placeholder="$0.00" inputMode="decimal" aria-label="Dollar amount" />}
          </div>
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
          <div className="cengine-field">
            <label>Order type</label>
            <select className="cengine-select" value={otype} onChange={(e) => setOtype(e.target.value as OType)}>
              <option value="market">Market</option><option value="limit">Limit</option>
              <option value="stop">Stop</option><option value="stop_limit">Stop Limit</option>
            </select>
          </div>
          <div className="cengine-field">
            <label>Time in force</label>
            <select className="cengine-select" value={tif} onChange={(e) => setTif(e.target.value)}>
              {['day', 'gtc', 'opg', 'cls', 'ioc', 'fok'].map((t) => <option key={t} value={t}>{t.toUpperCase()}</option>)}
            </select>
          </div>
          {(otype === 'limit' || otype === 'stop_limit') && (
            <div className="cengine-field"><label>Limit price</label>
              <input className="cengine-input num" value={limit} onChange={(e) => setLimit(e.target.value)} placeholder="0.00" inputMode="decimal" /></div>
          )}
          {(otype === 'stop' || otype === 'stop_limit') && (
            <div className="cengine-field"><label>Stop price</label>
              <input className="cengine-input num" value={stop} onChange={(e) => setStop(e.target.value)} placeholder="0.00" inputMode="decimal" /></div>
          )}
        </div>

        <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 11.5, color: 'var(--text-secondary)' }}>
          <input type="checkbox" checked={ext} onChange={(e) => setExt(e.target.checked)} /> Extended hours (limit · day only)
        </label>

        <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11.5, borderTop: '1px solid var(--divider)', paddingTop: 8 }}>
          <span className="muted">Est. value</span>
          <span className="num">{previewing ? '…' : fmtUsd(preview?.estimated_value)}</span>
        </div>
        <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11.5 }}>
          <span className="muted">Buying power</span><span className="num">{fmtUsd(preview?.buying_power)}</span>
        </div>

        {preview && !acceptable && (
          <div className="neg" style={{ fontSize: 10.5 }}>
            {preview.checks.filter((c) => !c.ok).map((c) => <div key={c.name}>• {c.detail}</div>)}
          </div>
        )}
        {preview?.warnings?.map((w) => (
          <div key={w} style={{ fontSize: 10.5, color: '#b45309', display: 'flex', gap: 4 }}><AlertTriangle size={12} /> {w}</div>
        ))}

        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
          <button className="cengine-btn cengine-btn--buy" disabled={!acceptable} onClick={() => openConfirm('buy')}>Buy</button>
          <button className="cengine-btn cengine-btn--sell" disabled={!acceptable} onClick={() => openConfirm('sell')}>Sell</button>
        </div>

        {confirm && (
          <div style={{ border: '1px solid var(--card-border)', borderRadius: 6, padding: 10, background: 'var(--surface-2)' }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
              <strong style={{ fontSize: 12 }}>Confirm {confirm.side.toUpperCase()} {symbol}</strong>
              <button className="cengine-nav-item" style={{ margin: 0, width: 'auto', padding: 2 }} onClick={() => setConfirm(null)}><X size={14} /></button>
            </div>
            <div style={{ fontSize: 11, color: 'var(--text-secondary)' }}>
              {mode === 'shares' ? `${qty} shares` : `$${notional} notional`} · {otype} · {tif.toUpperCase()} · est {fmtUsd(preview?.estimated_value)}
            </div>
            <div style={{ fontSize: 10.5, marginTop: 6 }} className="muted">
              Routed through the engine's own order pipeline (risk · eligibility · reconciliation). The dashboard never submits to the broker directly.
            </div>
            {isLive && (
              <label style={{ display: 'flex', gap: 6, alignItems: 'center', fontSize: 11, marginTop: 8, color: 'var(--negative)' }}>
                <input type="checkbox" checked={confirmLive} onChange={(e) => setConfirmLive(e.target.checked)} />
                I confirm this is a LIVE order on real money
              </label>
            )}
            <button className={`cengine-btn ${confirm.side === 'buy' ? 'cengine-btn--buy' : 'cengine-btn--sell'}`}
              style={{ width: '100%', marginTop: 8 }} disabled={isLive && !confirmLive}
              onClick={submit}><Check size={14} style={{ marginRight: 4 }} /> Submit {confirm.side.toUpperCase()}</button>
          </div>
        )}
        {result && <div style={{ fontSize: 11, marginTop: 4 }} className={result.startsWith('ENQUEUED') ? 'pos' : result.startsWith('ERROR') || result.startsWith('REJECTED') ? 'neg' : 'secondary'}>{result}</div>}
      </div>
    </Card>
  )
}
