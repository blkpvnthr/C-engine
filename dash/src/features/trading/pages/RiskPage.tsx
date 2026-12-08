import { tradingApi } from '../api/client'
import { useTradingUi } from '../store'
import { LakehouseRows } from '../components/LakehouseRows'

export default function RiskPage() {
  const { account } = useTradingUi()
  return (
    <LakehouseRows
      title="Risk Decisions"
      fetcher={(s) => tradingApi.risk(account, s)}
      deps={[account]}
      prefer={['event_type', 'symbol_id', 'strategy_family', 'availability_timestamp_ns']}
      note="Observe-only. The authoritative risk engine is native C++ and fail-closed; approvals/reductions/rejections are surfaced here but controlled in-engine."
    />
  )
}
