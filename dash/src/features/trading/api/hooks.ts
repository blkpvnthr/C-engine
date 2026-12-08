import { useCallback, useEffect, useRef, useState } from 'react'
import { TradingApiError } from './client'

export interface AsyncResult<T> {
  data: T | null
  error: string | null
  loading: boolean
  refetch: () => void
}

/**
 * Poll a per-account fetcher. The `key` (usually the account id) is part of the
 * dependency set: when it changes we abort the in-flight request and discard any
 * response that arrives for the OLD key — so switching accounts can never leak one
 * account's data into another's view (directive §6/§18). Never fabricates: on error
 * `data` stays null and `error` is populated.
 */
export function usePolling<T>(
  fetcher: (signal: AbortSignal) => Promise<T>,
  deps: ReadonlyArray<unknown>,
  intervalMs = 5000,
): AsyncResult<T> {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const tick = useRef(0)
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const fetcherRef = useRef(fetcher)
  fetcherRef.current = fetcher

  const run = useCallback((signal: AbortSignal, generation: number) => {
    fetcherRef.current(signal)
      .then((res) => {
        if (signal.aborted || generation !== tick.current) return
        setData(res)
        setError(null)
        setLoading(false)
      })
      .catch((err: unknown) => {
        if (signal.aborted || generation !== tick.current) return
        if ((err as Error)?.name === 'AbortError') return
        setError(err instanceof TradingApiError ? err.message : 'request failed')
        setLoading(false)
      })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    const generation = ++tick.current
    const controller = new AbortController()
    setLoading(true)
    setData(null) // clear immediately on key change — no stale cross-account paint
    setError(null)
    run(controller.signal, generation)
    const id = window.setInterval(() => run(controller.signal, generation), intervalMs)
    return () => {
      controller.abort()
      window.clearInterval(id)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, intervalMs, run])

  const refetch = useCallback(() => {
    const generation = ++tick.current
    const controller = new AbortController()
    run(controller.signal, generation)
  }, [run])

  return { data, error, loading, refetch }
}
