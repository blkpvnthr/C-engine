import { useCallback, useEffect, useRef, useState } from 'react'
import { wsAuthToken, wsUrl } from './client'
import type { TerminalFrame } from './types'

export interface TerminalLine {
  id: number
  ts_ns: number | null
  message: string
  severity: 'error' | 'warn' | 'info'
  account: string
}

export type ConnState = 'connecting' | 'open' | 'closed'

interface Options {
  account: string
  combined?: boolean
  severity?: string | null
  symbol?: string | null
  search?: string | null
  maxLines?: number
  paused?: boolean
}

/**
 * Live terminal socket: streams redacted journald output from the gateway with
 * automatic reconnect and cursor-based missed-event recovery. The display buffer is
 * bounded (backpressure + bounded frontend memory). `paused` stops appending to the
 * VISIBLE buffer only — the socket stays open and the engine is never affected.
 */
export function useTerminal(opts: Options) {
  const { account, severity, symbol, search, maxLines = 2000, paused = false } = opts
  const [lines, setLines] = useState<TerminalLine[]>([])
  const [status, setStatus] = useState<ConnState>('connecting')
  const [lastUpdate, setLastUpdate] = useState<number | null>(null)
  const [dropped, setDropped] = useState(0)

  const cursorRef = useRef<string | null>(null)
  const idRef = useRef(0)
  const pausedRef = useRef(paused)
  pausedRef.current = paused
  const wsRef = useRef<WebSocket | null>(null)
  const retryRef = useRef<number | null>(null)
  const closedRef = useRef(false)

  const clear = useCallback(() => setLines([]), [])

  useEffect(() => {
    closedRef.current = false
    // Reset buffer + cursor when the account/filters change (no cross-account bleed).
    setLines([])
    cursorRef.current = null

    const connect = async () => {
      if (closedRef.current) return
      setStatus('connecting')
      const params = new URLSearchParams()
      if (cursorRef.current) params.set('after_cursor', cursorRef.current)
      if (severity) params.set('severity', severity)
      if (symbol) params.set('symbol', symbol)
      if (search) params.set('q', search)
      // Browsers can't set WS Authorization headers; pass the Supabase token via the WS
      // subprotocol (NOT the URL — keeps the bearer out of logs/history). The gateway reads
      // ["bearer", <token>] and echoes "bearer".
      const token = await wsAuthToken()
      if (closedRef.current) return
      const url = wsUrl(`/ws/trading/${account}/terminal?${params.toString()}`)
      let ws: WebSocket
      try {
        ws = token ? new WebSocket(url, ['bearer', token]) : new WebSocket(url)
      } catch {
        scheduleReconnect()
        return
      }
      wsRef.current = ws
      ws.onopen = () => setStatus('open')
      ws.onmessage = (ev) => {
        let frame: TerminalFrame
        try { frame = JSON.parse(ev.data as string) } catch { return }
        if (frame.type === 'heartbeat') {
          setLastUpdate(Date.now())
          if (typeof frame.dropped === 'number' && frame.dropped > 0) setDropped(frame.dropped)
          return
        }
        if (frame.type === 'log') {
          if (frame.cursor) cursorRef.current = frame.cursor // advance recovery cursor
          setLastUpdate(Date.now())
          if (pausedRef.current) return // pause display only
          const line: TerminalLine = {
            id: idRef.current++,
            ts_ns: frame.ts_ns ?? null,
            message: frame.message ?? '',
            severity: frame.severity ?? 'info',
            account: frame.account ?? account,
          }
          setLines((prev) => {
            const next = prev.length >= maxLines ? prev.slice(prev.length - maxLines + 1) : prev
            return [...next, line]
          })
        }
      }
      ws.onclose = () => { setStatus('closed'); scheduleReconnect() }
      ws.onerror = () => { try { ws.close() } catch { /* noop */ } }
    }

    const scheduleReconnect = () => {
      if (closedRef.current || retryRef.current) return
      retryRef.current = window.setTimeout(() => {
        retryRef.current = null
        void connect() // reconnects WITH the stored cursor → recovers events missed while down
      }, 2000)
    }

    void connect()
    return () => {
      closedRef.current = true
      if (retryRef.current) window.clearTimeout(retryRef.current)
      retryRef.current = null
      try { wsRef.current?.close() } catch { /* noop */ }
    }
  }, [account, severity, symbol, search, maxLines])

  return { lines, status, lastUpdate, dropped, clear }
}
