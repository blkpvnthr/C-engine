// Formatting helpers — financial semantics with explicit +/- signs (color is never
// the sole signal; the sign and an aria description carry meaning too).

export function fmtUsd(v: number | null | undefined, dp = 2): string {
  if (v == null || Number.isNaN(v)) return '—'
  return v.toLocaleString('en-US', { style: 'currency', currency: 'USD', minimumFractionDigits: dp, maximumFractionDigits: dp })
}

export function fmtSignedUsd(v: number | null | undefined, dp = 2): string {
  if (v == null || Number.isNaN(v)) return '—'
  const sign = v > 0 ? '+' : v < 0 ? '−' : ''
  return `${sign}${fmtUsd(Math.abs(v), dp)}`
}

export function fmtPct(v: number | null | undefined, dp = 2): string {
  if (v == null || Number.isNaN(v)) return '—'
  const sign = v > 0 ? '+' : v < 0 ? '−' : ''
  return `${sign}${Math.abs(v).toFixed(dp)}%`
}

export function fmtQty(v: number | null | undefined): string {
  if (v == null || Number.isNaN(v)) return '—'
  // integer quantities without decimals; fractional with up to 6 dp
  return Number.isInteger(v) ? v.toLocaleString('en-US') : v.toLocaleString('en-US', { maximumFractionDigits: 6 })
}

export function fmtNum(v: number | null | undefined, dp = 2): string {
  if (v == null || Number.isNaN(v)) return '—'
  return v.toLocaleString('en-US', { minimumFractionDigits: dp, maximumFractionDigits: dp })
}

export function signClass(v: number | null | undefined): 'pos' | 'neg' | 'muted' {
  if (v == null || v === 0 || Number.isNaN(v)) return 'muted'
  return v > 0 ? 'pos' : 'neg'
}

/** Accessible text label so meaning survives without color (WCAG — not color-only). */
export function signLabel(v: number | null | undefined): string {
  if (v == null || Number.isNaN(v)) return 'no data'
  if (v > 0) return 'gain'
  if (v < 0) return 'loss'
  return 'unchanged'
}

export function fmtBytes(v: number | null | undefined): string {
  if (v == null) return '—'
  const u = ['B', 'KB', 'MB', 'GB', 'TB']
  let n = v, i = 0
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++ }
  return `${n.toFixed(n < 10 && i > 0 ? 1 : 0)} ${u[i]}`
}

export function fmtDuration(seconds: number | null | undefined): string {
  if (seconds == null) return '—'
  const s = Math.max(0, Math.floor(seconds))
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60)
  if (d > 0) return `${d}d ${h}h`
  if (h > 0) return `${h}h ${m}m`
  if (m > 0) return `${m}m ${s % 60}s`
  return `${s}s`
}

export function relTimeFromNs(ns: number | null | undefined): string {
  if (!ns) return '—'
  const deltaS = (Date.now() - ns / 1e6) / 1000
  if (deltaS < 0) return 'now'
  if (deltaS < 60) return `${Math.floor(deltaS)}s ago`
  if (deltaS < 3600) return `${Math.floor(deltaS / 60)}m ago`
  return `${Math.floor(deltaS / 3600)}h ago`
}

export function fmtClock(ns: number | null | undefined): string {
  if (!ns) return ''
  const d = new Date(ns / 1e6)
  return d.toLocaleTimeString('en-US', { hour12: false })
}
