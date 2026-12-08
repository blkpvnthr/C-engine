import { usePolling } from '../api/hooks'
import { tradingApi } from '../api/client'
import { fmtDuration, relTimeFromNs } from '../format'
import { Card, Dot } from './ui'

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8, padding: '4px 0', borderBottom: '1px solid var(--divider)' }}>
      <span className="muted" style={{ fontSize: 11 }}>{label}</span>
      <span style={{ fontSize: 11.5, textAlign: 'right', fontVariantNumeric: 'tabular-nums' }}>{children}</span>
    </div>
  )
}

export function EngineStatusPanel({ account }: { account: string }) {
  const { data } = usePolling((s) => tradingApi.status(account, s), [account], 5000)
  const s = data?.data
  const running = !!s?.running
  const stateColor = running ? 'var(--positive)' : s?.systemd_state === 'activating' ? '#b45309' : 'var(--negative)'
  const stateText = !s ? '—'
    : running ? 'RUNNING'
    : s.systemd_sub_state === 'auto-restart' ? 'AUTO-RESTART'
    : (s.systemd_state ?? 'STOPPED').toUpperCase()

  return (
    <Card title="Engine Status" right={<Dot color={stateColor} />}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 }}>
        <Dot color={stateColor} />
        <span style={{ fontWeight: 600 }}>{stateText}</span>
        <span className="muted" style={{ fontSize: 10.5, marginLeft: 'auto' }}>{s?.environment?.toUpperCase()}</span>
      </div>
      <Row label="Runtime">{account} · trade{account === 'account02' ? '2' : ''}.py</Row>
      <Row label="Broker">
        <span className={s?.broker_connected ? 'pos' : s?.broker_connected === false ? 'neg' : 'muted'}>
          {s?.broker_connected == null ? '—' : s.broker_connected ? 'connected' : 'offline'}
        </span>
      </Row>
      <Row label="Data feed">{s?.active_feed ?? <span className="muted">—</span>}</Row>
      <Row label="Session">{s?.trading_session ?? <span className="muted">—</span>}</Row>
      <Row label="Last heartbeat">{s?.heartbeat_age_seconds != null ? `${s.heartbeat_age_seconds.toFixed(0)}s ago` : relTimeFromNs(s?.last_heartbeat_ns)}</Row>
      <Row label="Reconciliation">{s?.reconciliation_status ?? <span className="muted">—</span>}</Row>
      <Row label="Uptime">{fmtDuration(s?.uptime_seconds)}</Row>
      <Row label="Restarts">{s?.restart_count ?? '—'}</Row>
      <Row label="PID">{s?.pid ?? '—'}</Row>
      <Row label="Release"><span className="accent">{s?.deployed_tag ?? '—'}</span></Row>
      {s?.deployed_commit && (
        <div className="muted" style={{ fontSize: 10, marginTop: 6 }}>{s.deployed_commit.slice(0, 10)}</div>
      )}
      {!running && s?.detail && (
        <div className="neg" style={{ fontSize: 10.5, marginTop: 6 }}>{s.detail}</div>
      )}
    </Card>
  )
}
