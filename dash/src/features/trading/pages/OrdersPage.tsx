import { useTradingUi } from '../store'
import { OrdersPanel } from '../components/OrdersPanel'

export default function OrdersPage() {
  const { account } = useTradingUi()
  return <OrdersPanel account={account} full />
}
