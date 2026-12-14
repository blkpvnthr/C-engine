import { useState } from 'react'
import { usePolling } from '../api/hooks'
import { tradingApi } from '../api/client'
import { LiveTerminal } from '../components/LiveTerminal'
import { Card } from '../components/ui'
import { fmtBytes, fmtDuration } from '../format'

type Stream = 'account01' | 'account02' | 'combined'

function HostStrip() {
  const { data } = usePolling((s) => tradingApi.host(s), [], 5000)
  const h = data?.data
  const cell = (label: string, value: string) => (
    <div style={{ display: 'flex', flexDirection: 'column' }}>
      <span className="muted" style={{ fontSize: 10 }}>{label}</span>
      <span style={{ fontVariantNumeric: 'tabular-nums', fontSize: 12.5 }}>{value}</span>
    </div>
  )
  return (
    <Card title="OCI Host Telemetry">
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(90px, 1fr))', gap: 12 }}>
        {cell('Host', h?.hostname ?? '—')}
        {cell('CPU', h?.cpu_percent != null ? `${h.cpu_percent}%` : '—')}
        {cell('Load', h ? `${h.load_1 ?? '—'}` : '—')}
        {cell('Mem used', h?.mem_used_percent != null ? `${h.mem_used_percent}%` : '—')}
        {cell('Mem free', fmtBytes(h?.mem_available_bytes))}
        {cell('Disk used', h?.disk_used_percent != null ? `${h.disk_used_percent}%` : '—')}
        {cell('Uptime', fmtDuration(h?.uptime_seconds))}
        {cell('Release', h?.deployed_tag ?? '—')}
      </div>
    </Card>
  )
}

export default function TerminalPage() {
  const [stream, setStream] = useState<Stream>('account01')
  return (
    <>
      <HostStrip />
      <Card title="Runtime Stream" bodyClassName="">
        <div className="cengine-seg" role="group" aria-label="Select stream">
          <button aria-pressed={stream === 'account01'} onClick={() => setStream('account01')}>Account 01</button>
          <button aria-pressed={stream === 'account02'} onClick={() => setStream('account02')}>Account 02</button>
          <button aria-pressed={stream === 'combined'} onClick={() => setStream('combined')}>Combined</button>
        </div>
      </Card>
      {stream === 'combined' ? (
        <>
          <LiveTerminal account="account01" height={300} title="Account 01" />
          <LiveTerminal account="account02" height={300} title="Account 02" />
        </>
      ) : (
        <LiveTerminal account={stream} height={520} />
      )}
    </>
  )
}
