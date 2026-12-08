import { useMemo, useState } from 'react'
import { usePolling } from '../api/hooks'
import { tradingApi } from '../api/client'
import type { PositionRow } from '../api/types'
import { fmtPct, fmtQty, fmtSignedUsd, fmtUsd, signClass, signLabel } from '../format'
import { Card, DataStateBadge, EmptyRow, Pill } from './ui'

type SortKey = 'symbol' | 'market_value' | 'unrealized_intraday_pl' | 'unrealized_pl'

export function PositionsPanel({ account, full = false }: { account: string; full?: boolean }) {
  const { data } = usePolling((s) => tradingApi.positions(account, s), [account], 6000)
  const [sort, setSort] = useState<SortKey>('market_value')
  const [asc, setAsc] = useState(false)
  const [query, setQuery] = useState('')
  const [side, setSide] = useState<'all' | 'long' | 'short'>('all')

  const rows = useMemo(() => {
    let r = (data?.data ?? []) as PositionRow[]
    if (query) r = r.filter((p) => p.symbol.toLowerCase().includes(query.toLowerCase()))
    if (side !== 'all') r = r.filter((p) => p.side === side)
    const dir = asc ? 1 : -1
    return [...r].sort((a, b) => {
      const av = sort === 'symbol' ? a.symbol : (a[sort] ?? 0)
      const bv = sort === 'symbol' ? b.symbol : (b[sort] ?? 0)
      return av < bv ? -1 * dir : av > bv ? dir : 0
    })
  }, [data, sort, asc, query, side])

  const setS = (k: SortKey) => { if (k === sort) setAsc(!asc); else { setSort(k); setAsc(false) } }
  const arrow = (k: SortKey) => (sort === k ? (asc ? ' ↑' : ' ↓') : '')

  return (
    <Card title={`Open Positions${rows.length ? ` · ${rows.length}` : ''}`}
      right={<div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
        {full && (
          <>
            <input className="cengine-input" style={{ width: 120 }} placeholder="search symbol"
              value={query} onChange={(e) => setQuery(e.target.value)} aria-label="Search positions" />
            <div className="cengine-seg">
              {(['all', 'long', 'short'] as const).map((s) => (
                <button key={s} aria-pressed={side === s} onClick={() => setSide(s)}>{s}</button>
              ))}
            </div>
          </>
        )}
        {data && <DataStateBadge state={data.state} detail={data.detail} />}
      </div>}
      bodyClassName="" >
      <div style={{ overflowX: 'auto', maxHeight: full ? undefined : 240, overflowY: 'auto' }}>
        <table className="cengine-table">
          <thead>
            <tr>
              <th className="sortable" onClick={() => setS('symbol')}>Symbol{arrow('symbol')}</th>
              <th>Side</th>
              <th className="n">Qty</th>
              <th className="n">Avg Entry</th>
              <th className="n">Current</th>
              <th className="n sortable" onClick={() => setS('market_value')}>Mkt Value{arrow('market_value')}</th>
              <th className="n sortable" onClick={() => setS('unrealized_intraday_pl')}>Daily P&L{arrow('unrealized_intraday_pl')}</th>
              <th className="n sortable" onClick={() => setS('unrealized_pl')}>Total P&L{arrow('unrealized_pl')}</th>
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 && (
              <EmptyRow cols={8}>
                {data?.state === 'unavailable' ? 'positions unavailable' : 'no open positions'}
              </EmptyRow>
            )}
            {rows.map((p) => (
              <tr key={p.symbol}>
                <td style={{ fontWeight: 600 }}>{p.symbol}</td>
                <td>
                  <Pill tone={p.side === 'long' ? 'ok' : 'down'}>{p.side.toUpperCase()}</Pill>
                </td>
                <td className="n">{fmtQty(p.qty)}</td>
                <td className="n">{fmtUsd(p.avg_entry_price)}</td>
                <td className="n">{fmtUsd(p.current_price)}</td>
                <td className="n">{fmtUsd(p.market_value)}</td>
                <td className={`n ${signClass(p.unrealized_intraday_pl)}`}>
                  {fmtSignedUsd(p.unrealized_intraday_pl)}
                  <span className="sr-only"> {signLabel(p.unrealized_intraday_pl)}</span>
                  <span className="muted"> {fmtPct((p.unrealized_intraday_plpc ?? 0) * 100)}</span>
                </td>
                <td className={`n ${signClass(p.unrealized_pl)}`}>
                  {fmtSignedUsd(p.unrealized_pl)}
                  <span className="muted"> {fmtPct((p.unrealized_plpc ?? 0) * 100)}</span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  )
}
