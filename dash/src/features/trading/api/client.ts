/**
 * The single boundary between the trading dashboard and the C-Engine operational
 * gateway on OCI. Modeled on admin/api/client.ts and holding the SAME discipline:
 *
 *   IT NEVER FALLS BACK TO FABRICATED DATA. Every failure throws a typed
 *   TradingApiError and the gateway's own Envelope carries an explicit
 *   ok/stale/unavailable state — a trading surface must never present a guessed
 *   number as a real one.
 *
 * Auth: attaches the user's OWN short-lived Supabase access token when a session
 * exists (same pattern as the CFO console). In local/tunnel development the gateway
 * runs with dev-anon, so a missing token is accepted; in production the gateway
 * verifies the token and resolves per-account authorization server-side. No broker
 * or SSH credential ever reaches the browser.
 */
import { isSupabaseConfigured, supabase } from '@/lib/supabase/client'
import type {
  AccountInfo, Envelope, EngineStatus, HostTelemetry, OrderPreviewRequest,
  OrderPreviewResponse, OrderRow, OrderSubmitResponse, PerfHistory, Portfolio,
  PositionRow, Watchlist,
} from './types'

const BASE = (import.meta.env.VITE_TRADING_API_BASE ?? '/trading-api') as string
const API = `${BASE.replace(/\/$/, '')}/api/trading`

export class TradingApiError extends Error {
  status: number
  code: string
  constructor(status: number, code: string, message: string) {
    super(message)
    this.name = 'TradingApiError'
    this.status = status
    this.code = code
  }
}

async function authHeader(): Promise<Record<string, string>> {
  if (!isSupabaseConfigured || !supabase) return {}
  try {
    const { data } = await supabase.auth.getSession()
    const token = data.session?.access_token
    return token ? { Authorization: `Bearer ${token}` } : {}
  } catch {
    return {}
  }
}

/**
 * The current Supabase access token for WebSocket auth. Browsers cannot set the
 * Authorization header on a WebSocket, so the token is passed as a `?token=` query param
 * (the gateway reads it in `_ws_authorize`). Returns '' when there is no session.
 */
export async function wsAuthToken(): Promise<string> {
  if (!isSupabaseConfigured || !supabase) return ''
  try {
    const { data } = await supabase.auth.getSession()
    return data.session?.access_token ?? ''
  } catch {
    return ''
  }
}

async function request<T>(path: string, init?: RequestInit, signal?: AbortSignal): Promise<T> {
  const auth = await authHeader()
  let response: Response
  try {
    response = await fetch(`${API}${path}`, {
      ...init,
      signal,
      headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}), ...auth },
    })
  } catch (err) {
    if ((err as Error)?.name === 'AbortError') throw err
    throw new TradingApiError(0, 'no_service', 'The C-Engine gateway is unreachable.')
  }
  if (response.status === 204) return undefined as T
  if (!response.ok) {
    let body: { detail?: string; code?: string } = {}
    try { body = await response.json() } catch { /* non-JSON */ }
    throw new TradingApiError(
      response.status,
      body.code ?? (response.status === 401 ? 'unauthenticated' : response.status === 403 ? 'forbidden' : 'error'),
      body.detail ?? `Request failed (${response.status})`,
    )
  }
  return (await response.json()) as T
}

/** The dashboard's WebSocket origin (same-origin; vite/nginx upgrade the /trading-api path). */
export function wsUrl(path: string): string {
  const base = BASE.replace(/\/$/, '')
  if (base.startsWith('http')) {
    return base.replace(/^http/, 'ws') + path
  }
  const proto = window.location.protocol === 'https:' ? 'wss' : 'ws'
  return `${proto}://${window.location.host}${base}${path}`
}

export const tradingApi = {
  accounts: (signal?: AbortSignal) =>
    request<{ accounts: AccountInfo[] }>('/accounts', undefined, signal),
  portfolio: (a: string, signal?: AbortSignal) =>
    request<Envelope<Portfolio>>(`/${a}/portfolio`, undefined, signal),
  history: (a: string, timeframe: string, signal?: AbortSignal) =>
    request<Envelope<PerfHistory>>(`/${a}/portfolio/history?timeframe=${encodeURIComponent(timeframe)}`, undefined, signal),
  positions: (a: string, signal?: AbortSignal) =>
    request<Envelope<PositionRow[]>>(`/${a}/positions`, undefined, signal),
  orders: (a: string, signal?: AbortSignal) =>
    request<Envelope<OrderRow[]>>(`/${a}/orders`, undefined, signal),
  status: (a: string, signal?: AbortSignal) =>
    request<Envelope<EngineStatus>>(`/${a}/runtime/status`, undefined, signal),
  logs: (a: string, lines: number, signal?: AbortSignal) =>
    request<Envelope<unknown[]>>(`/${a}/runtime/logs?lines=${lines}`, undefined, signal),
  strategies: (a: string, signal?: AbortSignal) =>
    request<Envelope<Record<string, unknown>[]>>(`/${a}/strategies`, undefined, signal),
  risk: (a: string, signal?: AbortSignal) =>
    request<Envelope<Record<string, unknown>[]>>(`/${a}/risk`, undefined, signal),
  feeds: (a: string, signal?: AbortSignal) =>
    request<Envelope<Record<string, unknown>>>(`/${a}/feeds`, undefined, signal),
  host: (signal?: AbortSignal) =>
    request<Envelope<HostTelemetry>>('/host', undefined, signal),
  assetSearch: (q: string, signal?: AbortSignal) =>
    request<Envelope<Record<string, unknown>[]>>(`/assets/search?q=${encodeURIComponent(q)}`, undefined, signal),
  quote: (account: string, symbols: string[], signal?: AbortSignal) =>
    request<Envelope<Record<string, { price: number | null; change_pct: number | null; stale: boolean }>>>(
      `/quote?account=${account}&symbols=${encodeURIComponent(symbols.join(','))}`, undefined, signal),
  watchlist: (a: string, signal?: AbortSignal) =>
    request<Watchlist>(`/watchlist?account=${a}`, undefined, signal),
  setWatchlist: (a: string, symbols: string[]) =>
    request<Watchlist>('/watchlist', { method: 'PUT', body: JSON.stringify({ account: a, symbols }) }),
  previewOrder: (a: string, body: OrderPreviewRequest) =>
    request<OrderPreviewResponse>(`/${a}/orders/preview`, { method: 'POST', body: JSON.stringify(body) }),
  submitOrder: (a: string, body: OrderPreviewRequest & { idempotency_key: string; confirm_live?: boolean }) =>
    request<OrderSubmitResponse>(`/${a}/orders`, { method: 'POST', body: JSON.stringify(body) }),
}
