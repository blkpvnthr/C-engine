import { useEffect, useState, type FormEvent, type ReactNode } from 'react'
import type { Session } from '@supabase/supabase-js'
import { isSupabaseConfigured, supabase } from '../lib/supabase/client'

/**
 * Authentication gate for the standalone GLACIAL dashboard.
 *
 * The dashboard talks to an authenticated gateway (api.glacial.cool) that fail-closes on
 * a missing/invalid token, so the app cannot render data without a Supabase session.
 * This wraps the router: while the session resolves it shows a splash; with no session it
 * shows the sign-in screen; once signed in it renders the dashboard. onAuthStateChange keeps
 * it live across token refresh + sign-out.
 */
export function LoginGate({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<Session | null>(null)
  const [ready, setReady] = useState(false)

  useEffect(() => {
    const sb = supabase
    if (!isSupabaseConfigured || !sb) {
      setReady(true)
      return
    }
    let active = true
    void (async () => {
      // Complete a magic-link return: exchange ?code=… for a session, then clean the URL.
      const code = new URLSearchParams(window.location.search).get('code')
      if (code) {
        try {
          await sb.auth.exchangeCodeForSession(code)
        } catch {
          /* stale/foreign code → fall through and show the login again */
        }
        window.history.replaceState({}, '', window.location.pathname)
      }
      const { data } = await sb.auth.getSession()
      if (active) {
        setSession(data.session)
        setReady(true)
      }
    })()
    const { data: sub } = sb.auth.onAuthStateChange((_event, next) => setSession(next))
    return () => {
      active = false
      sub.subscription.unsubscribe()
    }
  }, [])

  if (!ready) return <Shell><p className="muted">Loading…</p></Shell>
  if (!isSupabaseConfigured || !supabase) {
    return (
      <Shell>
        <p className="neg" style={{ fontWeight: 600 }}>Authentication is not configured.</p>
        <p className="muted" style={{ fontSize: 13, maxWidth: 360, textAlign: 'center' }}>
          Set <code>VITE_SUPABASE_URL</code> and <code>VITE_SUPABASE_ANON_KEY</code> (the GLACIAL
          project) in the deployment environment, then redeploy.
        </p>
      </Shell>
    )
  }
  if (!session) return <LoginScreen />
  return <>{children}</>
}

function Shell({ children }: { children: ReactNode }) {
  return (
    <div className="cengine" style={{ minHeight: '100vh', display: 'grid', placeItems: 'center',
      background: 'var(--background)', padding: 24 }}>
      <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 14 }}>
        <Brand />
        {children}
      </div>
    </div>
  )
}

function Brand() {
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 4 }}>
      <img src="/glacial-mark.png" alt="" aria-hidden width={40} height={40}
           style={{ display: 'block', objectFit: 'contain' }} />
      <div style={{ lineHeight: 1.1 }}>
        <div style={{ fontWeight: 700, fontSize: 24, letterSpacing: '.16em', color: 'var(--text-primary)' }}>GLACIAL</div>
        <div style={{ fontSize: 9, letterSpacing: '.24em', color: 'var(--text-muted)' }}>FINANCIAL INTELLIGENCE</div>
      </div>
    </div>
  )
}

function LoginScreen() {
  const [mode, setMode] = useState<'password' | 'magiclink'>('password')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [sent, setSent] = useState(false)

  async function onSubmit(e: FormEvent) {
    e.preventDefault()
    if (!supabase) return
    setBusy(true)
    setError(null)
    if (mode === 'password') {
      const { error } = await supabase.auth.signInWithPassword({ email: email.trim(), password })
      setBusy(false)
      if (error) setError(error.message)
      // On success, onAuthStateChange flips the gate — no navigation needed.
    } else {
      const { error } = await supabase.auth.signInWithOtp({
        email: email.trim(),
        options: { emailRedirectTo: `${window.location.origin}/engines/trading` },
      })
      setBusy(false)
      if (error) setError(error.message)
      else setSent(true)
    }
  }

  if (sent) {
    return (
      <Shell>
        <div className="cengine-card" style={{ width: 320, padding: 20, textAlign: 'center', display: 'flex', flexDirection: 'column', gap: 8 }}>
          <p style={{ fontWeight: 600 }}>Check your email</p>
          <p className="muted" style={{ fontSize: 13 }}>
            A sign-in link was sent to <strong>{email}</strong>. Open it <em>in this browser</em> to continue.
          </p>
          <button className="cengine-btn" style={{ padding: '7px 10px', justifyContent: 'center' }}
            onClick={() => { setSent(false); setMode('password') }}>Back</button>
        </div>
      </Shell>
    )
  }

  return (
    <Shell>
      <form onSubmit={onSubmit} className="cengine-card"
        style={{ width: 320, display: 'flex', flexDirection: 'column', gap: 12, padding: 20 }}>
        <div style={{ fontSize: 13, color: 'var(--text-secondary)', textAlign: 'center' }}>
          Sign in to the trading console
        </div>
        <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12 }}>
          <span className="muted">Email</span>
          <input type="email" autoComplete="username" required value={email}
            onChange={(e) => setEmail(e.target.value)} className="cengine-input"
            style={{ padding: '8px 10px' }} />
        </label>
        {mode === 'password' && (
          <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12 }}>
            <span className="muted">Password</span>
            <input type="password" autoComplete="current-password" required value={password}
              onChange={(e) => setPassword(e.target.value)} className="cengine-input"
              style={{ padding: '8px 10px' }} />
          </label>
        )}
        {error && <div className="neg" style={{ fontSize: 12 }}>{error}</div>}
        <button type="submit" disabled={busy} className="cengine-btn"
          style={{ padding: '9px 10px', justifyContent: 'center', opacity: busy ? 0.6 : 1 }}>
          {busy
            ? (mode === 'password' ? 'Signing in…' : 'Sending…')
            : (mode === 'password' ? 'Sign in' : 'Email me a magic link')}
        </button>
        <button type="button"
          onClick={() => { setMode(mode === 'password' ? 'magiclink' : 'password'); setError(null) }}
          style={{ background: 'none', border: 'none', cursor: 'pointer', fontSize: 11.5,
            color: 'var(--text-muted)', textDecoration: 'underline' }}>
          {mode === 'password' ? 'Use a magic link instead' : 'Use a password instead'}
        </button>
      </form>
    </Shell>
  )
}

export async function signOut() {
  if (supabase) await supabase.auth.signOut()
}
