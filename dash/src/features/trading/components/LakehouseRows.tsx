import { useMemo } from 'react'
import { usePolling } from '../api/hooks'
import type { Envelope } from '../api/types'
import { Card, DataStateBadge, EmptyRow } from './ui'

function cell(key: string, value: unknown): string {
  if (value == null) return '—'
  if (key.endsWith('_ns') && typeof value === 'number') {
    return new Date(value / 1e6).toLocaleString('en-US', { hour12: false })
  }
  if (typeof value === 'object') return JSON.stringify(value).slice(0, 60)
  const s = String(value)
  return s.length > 48 ? `${s.slice(0, 48)}…` : s
}

/**
 * Generic renderer for a gateway DuckDB/lakehouse view. Columns are derived from the
 * data (preferred keys first), so it adapts to whatever the view actually contains and
 * surfaces the honest ok/stale/unavailable state rather than guessing a schema.
 */
export function LakehouseRows({ title, fetcher, prefer = [], deps, note }: {
  title: string
  fetcher: (signal: AbortSignal) => Promise<Envelope<Record<string, unknown>[]>>
  prefer?: string[]
  deps: ReadonlyArray<unknown>
  note?: string
}) {
  const { data } = usePolling(fetcher, deps, 10000)
  const rows = data?.data ?? []
  const cols = useMemo(() => {
    const seen = new Set<string>()
    const keys: string[] = []
    for (const p of prefer) if (rows.some((r) => p in r)) { keys.push(p); seen.add(p) }
    for (const r of rows) for (const k of Object.keys(r)) {
      if (!seen.has(k) && !k.startsWith('event_id') && keys.length < 8) { keys.push(k); seen.add(k) }
    }
    return keys
  }, [rows, prefer])

  return (
    <Card title={title} right={data ? <DataStateBadge state={data.state} detail={data.detail} /> : undefined}>
      {note && <div className="muted" style={{ fontSize: 10.5, marginBottom: 8 }}>{note}</div>}
      <div style={{ overflowX: 'auto', maxHeight: 520, overflowY: 'auto' }}>
        <table className="cengine-table">
          <thead><tr>{cols.map((c) => <th key={c}>{c.replace(/_/g, ' ')}</th>)}</tr></thead>
          <tbody>
            {rows.length === 0 && <EmptyRow cols={Math.max(cols.length, 1)}>
              {data?.state === 'unavailable' ? (data.detail ?? 'unavailable') : 'no records yet'}
            </EmptyRow>}
            {rows.map((r, i) => (
              <tr key={i}>{cols.map((c) => <td key={c} className={typeof r[c] === 'number' ? 'n' : ''}>{cell(c, r[c])}</td>)}</tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  )
}
