import { useMemo, useState } from 'react'
import { usePolling } from '../api/hooks'
import { tradingApi } from '../api/client'
import type { OrderRow } from '../api/types'
import { fmtQty, fmtUsd } from '../format'
import { Card, DataStateBadge, EmptyRow, Pill } from './ui'

const STATUS_TONE: Record<string, 'ok' | 'stale' | 'down' | 'default' | 'accent'> = {
  filled: 'ok', partially_filled: 'accent', new: 'default', accepted: 'default',
  pending_new: 'stale', canceled: 'down', rejected: 'down', expired: 'down',
}

function fmtTime(s: string | null): string {
  if (!s) return '—'
  const d = new Date(s)
  return Number.isNaN(d.getTime()) ? s : d.toLocaleString('en-US', { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false })
}

export function OrdersPanel({ account, full = false }: { account: string; full?: boolean }) {
  const { data } = usePolling((s) => tradingApi.orders(account, s), [account], 6000)
  const [query, setQuery] = useState('')
  const [status, setStatus] = useState('all')

  const rows = useMemo(() => {
    let r = (data?.data ?? []) as OrderRow[]
    if (query) r = r.filter((o) => o.symbol.toLowerCase().includes(query.toLowerCase()))
    if (status !== 'all') r = r.filter((o) => o.status === status)
    return r
  }, [data, query, status])

  return (
    <Card title={`Recent Orders${rows.length ? ` · ${rows.length}` : ''}`}
      right={<div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
        {full && (
          <>
            <input className="cengine-input" style={{ width: 120 }} placeholder="search symbol"
              value={query} onChange={(e) => setQuery(e.target.value)} aria-label="Search orders" />
            <select className="cengine-select" style={{ width: 'auto' }} value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status filter">
              {['all', 'filled', 'partially_filled', 'new', 'canceled', 'rejected'].map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
          </>
        )}
        {data && <DataStateBadge state={data.state} detail={data.detail} />}
      </div>}>
      <div style={{ overflowX: 'auto', maxHeight: full ? undefined : 240, overflowY: 'auto' }}>
        <table className="cengine-table">
          <thead>
            <tr>
              <th>Time</th>
              <th>Symbol</th>
              <th>Side</th>
              <th>Type</th>
              <th className="n">Qty</th>
              <th className="n">Filled</th>
              <th className="n">Avg Fill</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 && (
              <EmptyRow cols={8}>{data?.state === 'unavailable' ? 'orders unavailable' : 'no orders'}</EmptyRow>
            )}
            {rows.map((o) => (
              <tr key={o.id ?? `${o.symbol}-${o.submitted_at}`}>
                <td className="muted">{fmtTime(o.submitted_at ?? o.created_at)}</td>
                <td style={{ fontWeight: 600 }}>{o.symbol}</td>
                <td><span className={o.side === 'buy' ? 'pos' : 'neg'}>{o.side?.toUpperCase()}</span></td>
                <td className="muted">{o.type ?? '—'}</td>
                <td className="n">{fmtQty(o.requested_qty)}</td>
                <td className="n">{fmtQty(o.filled_qty)}</td>
                <td className="n">{fmtUsd(o.avg_fill_price)}</td>
                <td><Pill tone={STATUS_TONE[o.status] ?? 'default'}>{o.status}</Pill></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  )
}
