// TS mirror of the opsgateway pydantic contract (opsgateway/models.py).

export type DataState = 'ok' | 'stale' | 'unavailable'

export interface Envelope<T> {
  account: string
  state: DataState
  as_of_ns: number | null
  source: string
  detail: string | null
  data: T
}

export interface AccountInfo {
  account: string
  environment: 'paper' | 'live'
  configured: boolean
  engine_running: boolean
  broker_connected: boolean
  masked_account_number: string | null
  label: string
}

export interface Portfolio {
  account: string
  environment: string
  equity: number | null
  last_equity: number | null
  cash: number | null
  buying_power: number | null
  daily_pnl: number | null
  daily_pnl_pct: number | null
  long_market_value: number | null
  short_market_value: number | null
  position_market_value: number | null
  currency: string
  broker_account_status: string | null
  pattern_day_trader: boolean | null
}

export interface PositionRow {
  symbol: string
  asset_class: string | null
  side: string
  qty: number
  avg_entry_price: number | null
  current_price: number | null
  market_value: number | null
  cost_basis: number | null
  unrealized_pl: number | null
  unrealized_plpc: number | null
  unrealized_intraday_pl: number | null
  unrealized_intraday_plpc: number | null
}

export interface OrderRow {
  id: string | null
  client_order_id: string | null
  created_at: string | null
  submitted_at: string | null
  filled_at: string | null
  symbol: string
  side: string
  type: string | null
  time_in_force: string | null
  requested_qty: number | null
  filled_qty: number | null
  limit_price: number | null
  stop_price: number | null
  avg_fill_price: number | null
  status: string
  source: string
}

export interface PerfPoint { t: number; equity: number; pnl: number | null }
export interface PerfHistory {
  account: string
  timeframe: string
  base_value: number | null
  points: PerfPoint[]
  synthetic: boolean
}

export interface EngineStatus {
  account: string
  environment: string
  systemd_state: string | null
  systemd_sub_state: string | null
  engine_state: string | null
  running: boolean
  pid: number | null
  uptime_seconds: number | null
  restart_count: number | null
  last_heartbeat_ns: number | null
  heartbeat_age_seconds: number | null
  broker_connected: boolean | null
  reconciliation_status: string | null
  active_feed: string | null
  trading_session: string | null
  deployed_commit: string | null
  deployed_tag: string | null
  detail: string | null
}

export interface HostTelemetry {
  hostname: string | null
  uptime_seconds: number | null
  cpu_count: number | null
  cpu_percent: number | null
  load_1: number | null
  load_5: number | null
  load_15: number | null
  mem_total_bytes: number | null
  mem_available_bytes: number | null
  mem_used_percent: number | null
  disk_total_bytes: number | null
  disk_free_bytes: number | null
  disk_used_percent: number | null
  deployed_commit: string | null
  deployed_tag: string | null
}

export interface PreviewCheck { name: string; ok: boolean; detail: string }
export interface OrderPreviewRequest {
  symbol: string
  side: 'buy' | 'sell'
  qty?: number | null
  notional?: number | null
  type?: string
  time_in_force?: string
  limit_price?: number | null
  stop_price?: number | null
  extended_hours?: boolean
}
export interface OrderPreviewResponse {
  account: string
  environment: string
  symbol: string
  side: string
  tradable: boolean
  fractionable: boolean | null
  estimated_price: number | null
  estimated_value: number | null
  buying_power: number | null
  checks: PreviewCheck[]
  acceptable: boolean
  requires_live_confirmation: boolean
  warnings: string[]
}
export interface OrderSubmitResponse {
  account: string
  accepted: boolean
  request_id: string | null
  status: string
  detail: string
}

export interface Watchlist { account: string; symbols: string[] }

export interface TerminalFrame {
  type: 'log' | 'heartbeat' | 'eof' | 'error'
  message?: string
  severity?: 'error' | 'warn' | 'info'
  account?: string
  ts_ns?: number | null
  cursor?: string | null
  identifier?: string | null
  dropped?: number
  detail?: string
}

export interface EventFrame {
  type: 'event' | 'heartbeat' | 'unavailable'
  account?: string
  sequence?: number
  kind?: string
  timestamp_ns?: number
  payload?: unknown
  last_sequence?: number
  detail?: string
}
