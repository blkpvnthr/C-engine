import { createBrowserRouter, Navigate, type RouteObject } from 'react-router-dom'
import CEngineLayout from './features/trading/CEngineLayout'
import MarketDataPage from './features/trading/pages/MarketDataPage'
import OrdersPage from './features/trading/pages/OrdersPage'
import OverviewPage from './features/trading/pages/OverviewPage'
import PositionsPage from './features/trading/pages/PositionsPage'
import RiskPage from './features/trading/pages/RiskPage'
import StrategiesPage from './features/trading/pages/StrategiesPage'
import TerminalPage from './features/trading/pages/TerminalPage'

// The dashboard keeps its production URL shape — it lives under `/engines/trading`
// (matching os.blkpvnthr.com/engines/trading and the absolute NAV links in
// CEngineLayout), so no copied code needs path edits. `/` and any stray path land there.
const routes: RouteObject[] = [
  { path: '/login', element: <Navigate to="/engines/trading" replace /> },
  { path: '/', element: <Navigate to="/engines/trading" replace /> },
  {
    path: '/engines/trading',
    element: <CEngineLayout />,
    children: [
      { index: true, element: <OverviewPage /> },
      { path: 'positions', element: <PositionsPage /> },
      { path: 'orders', element: <OrdersPage /> },
      { path: 'terminal', element: <TerminalPage /> },
      { path: 'strategies', element: <StrategiesPage /> },
      { path: 'risk', element: <RiskPage /> },
      { path: 'market-data', element: <MarketDataPage /> },
    ],
  },
  { path: '*', element: <Navigate to="/engines/trading" replace /> },
]

export const router = createBrowserRouter(routes)
