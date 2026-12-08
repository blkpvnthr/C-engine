import { create } from 'zustand'
import { persist } from 'zustand/middleware'

export type AccountId = 'account01' | 'account02'

interface TradingUiState {
  account: AccountId
  sidebarCollapsed: boolean
  setAccount: (a: AccountId) => void
  toggleSidebar: () => void
  setSidebarCollapsed: (v: boolean) => void
}

/**
 * Dashboard UI state. The selected account and sidebar collapse are persisted across
 * navigation and browser sessions (directive §5/§6). Switching the account here is the
 * single trigger that re-keys every data hook, which aborts in-flight requests for the
 * previous account (see usePolling) so a stale response can never populate another
 * account's view.
 */
export const useTradingUi = create<TradingUiState>()(
  persist(
    (set) => ({
      account: 'account01',
      sidebarCollapsed: false,
      setAccount: (account) => set({ account }),
      toggleSidebar: () => set((s) => ({ sidebarCollapsed: !s.sidebarCollapsed })),
      setSidebarCollapsed: (sidebarCollapsed) => set({ sidebarCollapsed }),
    }),
    { name: 'cengine.dashboard.ui' },
  ),
)
