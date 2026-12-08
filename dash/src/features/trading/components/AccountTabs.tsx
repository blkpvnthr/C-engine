import { usePolling } from '../api/hooks'
import { tradingApi } from '../api/client'
import type { AccountId } from '../store'
import { useTradingUi } from '../store'
import { Dot } from './ui'

/**
 * Prominent account switcher on the Overview — tab between Account 01 / Account 02.
 * Switching here re-keys every data hook on the page (portfolio, positions, orders,
 * terminal, status…) and stays in sync with the topbar selector via the shared store.
 */
export function AccountTabs() {
  const { account, setAccount } = useTradingUi()
  const { data } = usePolling((s) => tradingApi.accounts(s), [], 15000)
  const accounts = data?.accounts ?? [
    { account: 'account01', environment: 'paper', engine_running: false, label: 'Account 01' },
    { account: 'account02', environment: 'live', engine_running: false, label: 'Account 02' },
  ]

  return (
    <div role="tablist" aria-label="Trading account" style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
      {accounts.map((a) => {
        const active = a.account === account
        const live = a.environment === 'live'
        const dot = a.engine_running ? 'var(--positive)' : 'var(--negative)'
        return (
          <button
            key={a.account}
            role="tab"
            aria-selected={active}
            onClick={() => setAccount(a.account as AccountId)}
            className="cengine-card"
            style={{
              display: 'flex', alignItems: 'center', gap: 10, cursor: 'pointer',
              padding: '8px 14px', border: `1.5px solid ${active ? 'var(--accent)' : 'var(--card-border)'}`,
              background: active ? 'color-mix(in srgb, var(--accent) 10%, var(--surface))' : 'var(--surface)',
              fontFamily: 'var(--font-family)', textAlign: 'left',
            }}
          >
            <Dot color={dot} />
            <span style={{ display: 'flex', flexDirection: 'column', lineHeight: 1.15 }}>
              <span style={{ fontWeight: 600, fontSize: 13, color: 'var(--text-primary)' }}>
                {a.account === 'account01' ? 'Account 01' : 'Account 02'}
              </span>
              <span style={{ fontSize: 10, letterSpacing: '.06em', color: live ? 'var(--negative)' : 'var(--text-muted)' }}>
                {a.environment.toUpperCase()} · {a.engine_running ? 'RUNNING' : 'OFFLINE'}
              </span>
            </span>
          </button>
        )
      })}
    </div>
  )
}
