# C-Engine Trading Dashboard (`dash/`)

The standalone operational trading dashboard, co-located with the gateway it observes
(`../opsgateway`). Read-only observability + an authorized manual-order editor over the
C-Engine OCI operational gateway. **It never fabricates data** — every value carries the
gateway's explicit `ok` / `stale` / `unavailable` state.

## Architecture

```
browser ──/trading-api (same-origin)──▶ Vite dev proxy ──▶ 127.0.0.1:8793 ──▶ OCI gateway
                                                              (SSH tunnel in dev)     │  read-only
                                                                                       ▼
                                                           Alpaca REST · DuckDB · journald · /proc
```

- `src/features/trading/` — the dashboard itself (layout, 7 pages, components, `api/` client,
  `store`, `theme.css`). Extracted verbatim from BLKPVNTHR-OS `src/features/trading` so the two
  stay in sync; the only host dependency is `src/lib/supabase/client.ts` (the auth-bearer source).
- `src/router.tsx` / `src/main.tsx` — the standalone shell. Routes live under `/engines/trading`
  to match the production URL and the layout's absolute nav links.

## Develop

```bash
# 1) open the authorized tunnel to the OCI gateway (keeps :8793 local)
ssh -N -L 127.0.0.1:8793:127.0.0.1:8793 cengine &
# 2) run the site (http://localhost:5180/engines/trading)
npm install
npm run dev
```

The gateway runs dev-anon locally, so no Supabase project is required to see data. Set
`VITE_SUPABASE_URL` / `VITE_SUPABASE_ANON_KEY` (see `.env.example`) to attach a real session.

## Build

```bash
npm run build   # tsc -b && vite build → dist/
```

## Production

Served same-origin behind nginx with `location /trading-api/` → the gateway
(`../deploy/nginx-trading-gateway.conf`), authorization-gated. No broker or SSH credential
ever reaches the browser.
