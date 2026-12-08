import { usePolling } from '../api/hooks'
import { tradingApi } from '../api/client'
import { useTradingUi } from '../store'
import { AccountTabs } from '../components/AccountTabs'
import { MetricsRow } from '../components/MetricsRow'
import { PerformanceChart } from '../components/PerformanceChart'
import { LiveTerminal } from '../components/LiveTerminal'
import { PositionsPanel } from '../components/PositionsPanel'
import { OrdersPanel } from '../components/OrdersPanel'
import { EngineStatusPanel } from '../components/EngineStatusPanel'
import { WatchlistPanel } from '../components/WatchlistPanel'
import { OrderEditor } from '../components/OrderEditor'

export default function OverviewPage() {
  const { account } = useTradingUi()
  const accountsRes = usePolling((s) => tradingApi.accounts(s), [], 15000)
  const info = accountsRes.data?.accounts.find((a) => a.account === account)

  return (
    <>
      <AccountTabs />
      <MetricsRow account={account} />
      <div className="cengine-grid">
        {/* main column */}
        <div className="cengine-col">
          <PerformanceChart account={account} />
          <LiveTerminal account={account} />
          <div className="cengine-split">
            <PositionsPanel account={account} />
            <OrdersPanel account={account} />
          </div>
        </div>
        {/* right rail: Order Editor on top, Engine Status at the bottom */}
        <div className="cengine-col">
          <OrderEditor account={account} info={info} />
          <WatchlistPanel account={account} />
          <EngineStatusPanel account={account} />
        </div>
      </div>
    </>
  )
}
