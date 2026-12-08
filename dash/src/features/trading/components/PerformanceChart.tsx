import { useState } from 'react'
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { usePolling } from '../api/hooks'
import { tradingApi } from '../api/client'
import { fmtUsd } from '../format'
import { Card, DataStateBadge } from './ui'

const TIMEFRAMES = ['1D', '1W', '1M', '1Y', 'ALL'] as const

function tickTime(t: number, tf: string): string {
  const d = new Date(t * 1000)
  if (tf === '1D') return d.toLocaleTimeString('en-US', { hour: '2-digit', minute: '2-digit', hour12: false })
  return d.toLocaleDateString('en-US', { month: 'short', day: 'numeric' })
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
function ChartTooltip({ active, payload }: any) {
  if (!active || !payload?.length) return null
  const pt = payload[0].payload
  return (
    <div style={{ background: 'var(--surface)', border: '1px solid var(--card-border)', borderRadius: 6, padding: '6px 10px', fontSize: 11 }}>
      <div className="muted">{new Date(pt.t * 1000).toLocaleString('en-US', { hour12: false })}</div>
      <div style={{ fontWeight: 600, fontVariantNumeric: 'tabular-nums' }}>{fmtUsd(pt.equity)}</div>
    </div>
  )
}

export function PerformanceChart({ account }: { account: string }) {
  const [tf, setTf] = useState<string>('1M')
  const { data } = usePolling((s) => tradingApi.history(account, tf, s), [account, tf], 30000)
  const points = data?.data?.points ?? []

  return (
    <Card
      title="Portfolio Performance"
      right={
        <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          {data && <DataStateBadge state={data.state} detail={data.detail} />}
          <div className="cengine-seg" role="group" aria-label="Timeframe">
            {TIMEFRAMES.map((t) => (
              <button key={t} aria-pressed={tf === t} onClick={() => setTf(t)}>{t}</button>
            ))}
          </div>
        </div>
      }
      bodyClassName=""
    >
      <div style={{ height: 240, width: '100%' }}>
        {points.length === 0 ? (
          <div style={{ height: '100%', display: 'grid', placeItems: 'center', color: 'var(--text-muted)', fontSize: 12 }}>
            {data?.state === 'unavailable'
              ? 'No portfolio history available for this account (not fabricated).'
              : 'Loading history…'}
          </div>
        ) : (
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={points} margin={{ top: 8, right: 8, bottom: 0, left: 8 }}>
              <defs>
                <linearGradient id="cengineEquityFill" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor="#03e3fc" stopOpacity={0.28} />
                  <stop offset="100%" stopColor="#03e3fc" stopOpacity={0.02} />
                </linearGradient>
              </defs>
              <CartesianGrid stroke="var(--divider)" vertical={false} />
              <XAxis dataKey="t" tickFormatter={(t) => tickTime(t, tf)} stroke="var(--text-muted)"
                tick={{ fontSize: 10, fontFamily: 'var(--font-family)' }} minTickGap={48} />
              <YAxis orientation="right" width={62} stroke="var(--text-muted)" domain={['auto', 'auto']}
                tick={{ fontSize: 10, fontFamily: 'var(--font-family)' }}
                tickFormatter={(v) => `$${Math.round(v).toLocaleString()}`} />
              <Tooltip content={<ChartTooltip />} cursor={{ stroke: 'var(--accent)', strokeDasharray: '3 3' }} />
              <Area type="monotone" dataKey="equity" stroke="#03e3fc" strokeWidth={1.6}
                fill="url(#cengineEquityFill)" isAnimationActive={false} dot={false} />
            </AreaChart>
          </ResponsiveContainer>
        )}
      </div>
    </Card>
  )
}
