import { createClient, type SupabaseClient } from '@supabase/supabase-js'

/**
 * Supabase config comes from Vite env vars (see `.env.example`). When absent the
 * app runs fully in guest/mock mode — no Supabase project or network calls
 * required; services fall back to seed data and localStorage.
 */
const url = import.meta.env.VITE_SUPABASE_URL
const anonKey = import.meta.env.VITE_SUPABASE_ANON_KEY

export const isSupabaseConfigured = Boolean(url && anonKey)

/** Null in guest mode. */
export const supabase: SupabaseClient | null = isSupabaseConfigured
  ? createClient(url as string, anonKey as string, {
      auth: {
        // OAuth returns to `/auth/callback?code=…`, which owns the PKCE exchange
        // explicitly (see `oauth-callback.ts`). `detectSessionInUrl` is OFF on
        // purpose: it would race that route for the same one-time code, and it
        // swallows exchange failures (logs internally, emits no event), which is
        // what previously turned a failed Google sign-in into a silent guest.
        // persist + auto-refresh keep the session across reloads.
        flowType: 'pkce',
        detectSessionInUrl: false,
        persistSession: true,
        autoRefreshToken: true,
      },
    })
  : null
