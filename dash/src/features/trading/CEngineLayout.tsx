import { NavLink, Outlet, useLocation } from 'react-router-dom'
import {
  Activity, Atom, BookOpen, ChevronsLeft, ChevronsRight, Database, FlaskConical,
  Landmark, LayoutDashboard, ListOrdered, LogOut, PanelsTopLeft, Settings, Shield, Terminal, Wallet,
} from 'lucide-react'
import { signOut } from '../../app/LoginGate'
import { useEffect, useState } from 'react'
import '../trading/theme.css'
import { useTradingUi } from './store'
import { usePolling } from './api/hooks'
import { tradingApi } from './api/client'
import type { AccountInfo } from './api/types'
import { Dot } from './components/ui'

// One ordered nav. Items with `to` are live routes; `gated` items are placeholders
// (no page yet) rendered as "SOON" and non-navigating.
type NavItem = { to?: string; label: string; icon: typeof LayoutDashboard; end?: boolean; gated?: boolean }
const NAV: NavItem[] = [
  { to: '/engines/trading', label: 'Overview', icon: LayoutDashboard, end: true },
  { to: '/engines/trading/positions', label: 'Positions', icon: Wallet },
  { to: '/engines/trading/orders', label: 'Orders', icon: ListOrdered },
  { to: '/engines/trading/terminal', label: 'Engine Terminal', icon: Terminal },
  { to: '/engines/trading/market-data', label: 'Market Data', icon: Database },
  { label: 'Strategy Lab', icon: FlaskConical, gated: true },
  { to: '/engines/trading/strategies', label: 'Strategies', icon: Activity },
  { to: '/engines/trading/risk', label: 'Risk Management', icon: Shield },
  { label: 'Memory', icon: PanelsTopLeft, gated: true },
  { label: 'Quantum Observatory', icon: Atom, gated: true },
  { label: 'Brokers', icon: Landmark, gated: true },
  { label: 'Knowledge Base', icon: BookOpen, gated: true },
]

const RUNTIME_VERSION = (import.meta.env.VITE_APP_VERSION as string) ?? 'dev'

function AccountSelector({ accounts }: { accounts: AccountInfo[] }) {
  const { account, setAccount } = useTradingUi()
  return (
    <select
      className="cengine-select"
      style={{ width: 'auto', minWidth: 160 }}
      value={account}
      onChange={(e) => setAccount(e.target.value as 'account01' | 'account02')}
      aria-label="Active trading account"
    >
      {(accounts.length ? accounts : [{ account, label: account, environment: 'paper' } as AccountInfo]).map((a) => (
        <option key={a.account} value={a.account}>{a.label}</option>
      ))}
    </select>
  )
}

function Connectivity({ info }: { info: AccountInfo | undefined }) {
  const running = info?.engine_running
  const color = running ? 'var(--positive)' : info ? 'var(--negative)' : 'var(--text-muted)'
  const text = !info ? 'unknown' : running ? 'ENGINE LIVE' : 'ENGINE DOWN'
  return (
    <span className="cengine-pill" title={info ? `${info.environment} · broker ${info.broker_connected ? 'connected' : 'offline'}` : undefined}>
      <Dot color={color} />
      <span>{text}</span>
    </span>
  )
}

function pageTitle(pathname: string): string {
  const hit = [...NAV].reverse().find((n) => !!n.to && (n.end ? pathname === n.to : pathname.startsWith(n.to)))
  return hit?.label ?? 'Overview'
}

export default function CEngineLayout() {
  const { sidebarCollapsed, toggleSidebar, account } = useTradingUi()
  const { pathname } = useLocation()
  const accountsRes = usePolling((s) => tradingApi.accounts(s), [], 15000)
  const accounts = accountsRes.data?.accounts ?? []
  const current = accounts.find((a) => a.account === account)

  // The dashboard owns the full viewport; make sure the body uses the light canvas.
  useEffect(() => {
    document.body.style.background = '#edf1f7'
    return () => { document.body.style.background = '' }
  }, [])

  // Narrow viewports force the icon rail (the sidebar is a fixed overlay there) WITHOUT
  // touching the persisted desktop preference — so a phone view never collapses desktop.
  const [isNarrow, setIsNarrow] = useState(
    () => typeof window !== 'undefined' && window.matchMedia('(max-width: 760px)').matches,
  )
  useEffect(() => {
    const mq = window.matchMedia('(max-width: 760px)')
    const onChange = () => setIsNarrow(mq.matches)
    mq.addEventListener('change', onChange)
    return () => mq.removeEventListener('change', onChange)
  }, [])

  const collapsed = sidebarCollapsed || isNarrow
  return (
    <div className="cengine">
      <div className="cengine-shell">
        <aside className={`cengine-side ${collapsed ? 'cengine-side--collapsed' : ''}`} aria-label="C-Engine navigation">
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '14px 16px', borderBottom: '1px solid var(--divider)', justifyContent: collapsed ? 'center' : 'flex-start' }}>
            {/* Iceberg emblem + typographic GLACIAL wordmark (not the raster lockup). */}
            <img src="/glacial-mark.png" alt="" aria-hidden width={26} height={26}
                 style={{ display: 'block', flex: '0 0 26px', objectFit: 'contain' }} />
            {!collapsed && (
              <div style={{ lineHeight: 1.15 }}>
                <div style={{ fontWeight: 700, fontSize: 16, letterSpacing: '.16em', color: 'var(--text-primary)' }}>GLACIAL</div>
                <div style={{ fontSize: 8.5, letterSpacing: '.22em', color: 'var(--text-muted)' }}>FINANCIAL INTELLIGENCE</div>
              </div>
            )}
          </div>

          <nav style={{ flex: 1, overflowY: 'auto', padding: '8px 0' }}>
            {NAV.map(({ to, label, icon: Icon, end, gated }) =>
              gated || !to ? (
                <div key={label} className="cengine-nav-item" aria-disabled="true"
                  style={{ opacity: 0.45, cursor: 'default' }}
                  title={collapsed ? `${label} (coming soon)` : undefined}>
                  <Icon size={18} />
                  {!collapsed && <span style={{ flex: 1 }}>{label}</span>}
                  {!collapsed && (
                    <span style={{ fontSize: 8, letterSpacing: '.08em', color: 'var(--text-muted)',
                      border: '1px solid var(--card-border)', borderRadius: 999, padding: '1px 5px' }}>SOON</span>
                  )}
                </div>
              ) : (
                <NavLink key={to} to={to} end={end}
                  className={({ isActive }) => `cengine-nav-item ${isActive ? 'cengine-nav-item--active' : ''}`}
                  title={collapsed ? label : undefined}>
                  <Icon size={18} />{!collapsed && <span>{label}</span>}
                </NavLink>
              )
            )}
          </nav>

          <div style={{ borderTop: '1px solid var(--divider)', padding: '10px 14px', fontSize: 10.5, color: 'var(--text-muted)' }}>
            {!collapsed && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 3, marginBottom: 8 }}>
                <span>runtime <span className="accent">{RUNTIME_VERSION}</span></span>
                <span>{current?.account ? `${current.account} · ${current.environment}` : 'resolving…'}</span>
                <span>OCI · c-engine · aarch64</span>
              </div>
            )}
            <button className="cengine-nav-item" onClick={toggleSidebar} aria-label="Toggle sidebar" style={{ margin: 0, width: '100%' }}>
              {collapsed ? <ChevronsRight size={18} /> : <><ChevronsLeft size={18} /><span>Collapse</span></>}
            </button>
            <button className="cengine-nav-item" onClick={() => void signOut()} aria-label="Sign out" style={{ margin: 0, width: '100%' }}>
              <LogOut size={18} />{!collapsed && <span>Sign out</span>}
            </button>
          </div>
        </aside>

        <div className="cengine-main">
          <header className="cengine-topbar">
            <div style={{ display: 'flex', alignItems: 'baseline', gap: 8, minWidth: 0 }}>
              <span className="muted" style={{ fontSize: 11 }}>Trading /</span>
              <span style={{ fontWeight: 600, fontSize: 14 }}>{pageTitle(pathname)}</span>
            </div>
            <div style={{ flex: 1 }} />
            <Connectivity info={current} />
            <AccountSelector accounts={accounts} />
            <NavLink to="/settings" className="cengine-btn" aria-label="Settings" style={{ padding: '6px 8px' }}>
              <Settings size={16} />
            </NavLink>
          </header>
          <main className="cengine-content">
            <Outlet />
          </main>
        </div>
      </div>
    </div>
  )
}
