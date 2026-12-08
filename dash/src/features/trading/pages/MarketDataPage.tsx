import { usePolling } from '../api/hooks'
import { tradingApi } from '../api/client'
import { useTradingUi } from '../store'
import { Card, DataStateBadge, Pill } from '../components/ui'

export default function MarketDataPage() {
  const { account } = useTradingUi()
  const { data } = usePolling((s) => tradingApi.feeds(account, s), [account], 10000)
  const f = (data?.data ?? {}) as {
    configured_feed?: string | null
    active_feed?: string | null
    trading_session?: string | null
    warmup?: { warmed?: number; total?: number; membership_version?: number } | null
  }
  const warmed = f.warmup?.warmed ?? 0
  const total = f.warmup?.total ?? 0
  const pct = total ? Math.round((warmed / total) * 100) : 0

  const Row = ({ label, children }: { label: string; children: React.ReactNode }) => (
    <div style={{ display: 'flex', justifyContent: 'space-between', padding: '6px 0', borderBottom: '1px solid var(--divider)' }}>
      <span className="muted" style={{ fontSize: 11.5 }}>{label}</span><span style={{ fontSize: 12 }}>{children}</span>
    </div>
  )

  return (
    <div className="cengine-split">
      <Card title="Feed & Session Policy" right={data ? <DataStateBadge state={data.state} detail={data.detail} /> : undefined}>
        <Row label="Configured feed"><Pill tone="accent">{f.configured_feed ?? '—'}</Pill></Row>
        <Row label="Active feed">{f.active_feed ?? <span className="muted">— (emitted at session start)</span>}</Row>
        <Row label="Trading session">{f.trading_session ?? <span className="muted">—</span>}</Row>
        <div className="muted" style={{ fontSize: 10.5, marginTop: 10 }}>
          Feed policy supports SIP (consolidated), IEX (single-exchange), BOATS (overnight) and delayed-SIP;
          the engine selects per session. The gateway reports the configured feed; the live active feed
          appears in the terminal FEED banner at session start.
        </div>
      </Card>
      <Card title="Historical Warm-up">
        <Row label="Symbols warmed">{total ? `${warmed} / ${total}` : '—'}</Row>
        <Row label="Membership version">{f.warmup?.membership_version ?? '—'}</Row>
        <div style={{ marginTop: 10 }}>
          <div style={{ height: 8, borderRadius: 999, background: 'var(--surface-2)', overflow: 'hidden', border: '1px solid var(--card-border)' }}>
            <div style={{ height: '100%', width: `${pct}%`, background: 'var(--accent)' }} />
          </div>
          <div className="muted" style={{ fontSize: 10.5, marginTop: 4 }}>{pct}% warmed</div>
        </div>
      </Card>
    </div>
  )
}
