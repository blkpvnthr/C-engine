import { useTradingUi } from '../store'
import { PositionsPanel } from '../components/PositionsPanel'

export default function PositionsPage() {
  const { account } = useTradingUi()
  return <PositionsPanel account={account} full />
}
