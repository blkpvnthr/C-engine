import { usePolling } from '../api/hooks'
import { tradingApi } from '../api/client'
import type { Portfolio } from '../api/types'
import { fmtSignedUsd, fmtPct, fmtUsd, signClass, signLabel } from '../format'
import { DataStateBadge } from './ui'

function Metric({ label, value, sub, variant, valueClass, srHint }: {
  label: string
  value: string
  sub?: string
  variant: 'equity' | 'pos' | 'neg' | 'neutral'
  valueClass?: string
  srHint?: string
}) {
  return (
    <div className={`cengine-metric cengine-metric--${variant}`}>
      <span className="cengine-metric__label">{label}</span>
      <span className={`cengine-metric__value ${valueClass ?? ''}`}>
        {value}
        {srHint && <span className="sr-only"> ({srHint})</span>}
      </span>
      {sub && <span className={`cengine-metric__sub ${valueClass ?? ''}`}>{sub}</span>}
    </div>
  )
}

export function MetricsRow({ account }: { account: string }) {
  const { data } = usePolling((s) => tradingApi.portfolio(account, s), [account], 5000)
  const p: Portfolio | null = data?.data ?? null
  const pnl = p?.daily_pnl ?? null
  const pnlVariant = pnl == null ? 'neutral' : pnl > 0 ? 'pos' : pnl < 0 ? 'neg' : 'neutral'

  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
        <span className="cengine-card__title">Portfolio Overview</span>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          {data && data.state !== 'ok' && data.as_of_ns && (
            <span className="muted" style={{ fontSize: 10.5 }}>
              as of {new Date(data.as_of_ns / 1e6).toLocaleString('en-US', { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false })}
            </span>
          )}
          {data && <DataStateBadge state={data.state} detail={data.detail} />}
        </div>
      </div>
      <div className="cengine-metrics-row">
        <Metric label="Portfolio Equity" variant="equity" value={fmtUsd(p?.equity)}
          sub={p ? `prev close ${fmtUsd(p.last_equity)}` : undefined} />
        <Metric label="Daily P&L" variant={pnlVariant}
          value={fmtSignedUsd(pnl)} valueClass={signClass(pnl)}
          srHint={signLabel(pnl)}
          sub={fmtPct(p?.daily_pnl_pct)} />
        <Metric label="Buying Power" variant="neutral" value={fmtUsd(p?.buying_power)} />
        <Metric label="Available Cash" variant="neutral" value={fmtUsd(p?.cash)} />
      </div>
    </div>
  )
}
