import { tradingApi } from '../api/client'
import { useTradingUi } from '../store'
import { LakehouseRows } from '../components/LakehouseRows'

export default function StrategiesPage() {
  const { account } = useTradingUi()
  return (
    <LakehouseRows
      title="Strategy Recommendations & Decisions"
      fetcher={(s) => tradingApi.strategies(account, s)}
      deps={[account]}
      prefer={['event_type', 'strategy_family', 'strategy_version', 'symbol_id', 'regime_version', 'availability_timestamp_ns']}
      note="Analytical, point-in-time decision attribution from the lakehouse (observe-only; strategy families are research-gated and do not auto-execute)."
    />
  )
}
