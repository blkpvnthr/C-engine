# C-Engine Operations Gateway — Production Security & Deployment Qualification

**Scope:** Security, deployment, and integration qualification of the C-Engine Operations
Gateway behind `https://api.glacial.cool`, serving the GLACIAL dashboard (`https://glacial.cool`).
**Verdict:** Phases 1–4 **VERIFIED**; Phase 5 **CODE-READY, config BLOCKED on Vercel**; manual
order submission remains **OFF** (not activated). Trading engines untouched throughout.

Legend: ✅ verified · ⏳ ready/awaiting external input · 🚫 intentionally not done.

---

## 1. Security findings & remediation (Phase 1)

| # | Finding (pre-existing) | Severity | Remediation | Status |
|---|---|---|---|---|
| 1 | `may_access`: missing/empty/malformed `cengine_accounts` → **ALL accounts** (fail-open) | Critical | Explicit set-membership; empty ⇒ no access. Owner allowlist grants all. | ✅ |
| 2 | Anonymous Supabase identities accepted | High | Rejected in production (HTTP 401 + WS 4401) | ✅ |
| 3 | Token cache fixed 300 s — outlived `exp`/revocation | High | Cache clamped to `min(ttl, exp)`; expired token rejected w/o upstream call | ✅ |
| 4 | `dev_allow_anon` could short-circuit auth | High | `=false` in `/etc/cengine/gateway.env`; verified 401 externally | ✅ |
| 5 | Verifier project not pinned | Med | Pinned to GLACIAL project `aibxlxndnlsqlutwuriw.supabase.co` | ✅ |
| 6 | Account authz not uniformly enforced | Med | Every `/api/trading/{account}/*` route gated by `may_read`; account-agnostic routes require auth | ✅ |
| 7 | No permission tiers | Med | `read / paper_order / live_order / admin` (`permissions.py`); order routes require the tier (403) | ✅ |
| 8 | WS verified once at connect; no mid-stream expiry | Med | WS rejects anon + closes 4401 on token expiry mid-stream | ✅ |
| 9 | `Authorization: Bearer <jwt>` redaction left the token | High | Full value redacted; +standalone `Bearer` rule | ✅ |
| 10 | Paper/live credential separation | — | Already zero-fallback (`accounts.py`); **locked by tests** | ✅ |
| — | OpenAPI schema reachable | Low | `openapi_url=None` in prod; nginx 403; verified 403/404 | ✅ |

Modified/new code: `opsgateway/{permissions.py(new),auth.py,config.py,app.py,redaction.py}`,
tests `tests/opsgateway/test_gateway_security.py(new)`. Commit `1a8f1a7`.

## 2. Regression test results (Phase 3) ✅

`tests/opsgateway/` — **53 passed** (`/Users/.../.venv/bin/python -m pytest`), fully offline
(faked IdP + injected clock), no network, no broker, **no live orders**. Coverage: missing /
invalid / expired / anonymous token; missing / empty / malformed account metadata; 01→02 and
02→01 cross-account denial; unauthorized order submission (403); order-perm-present-but-switch-off
(disabled); IdP outage ⇒ **503 not 401**; token-exp vs cache; WS authz + expiry (4401/4403);
rate limiting (429); CORS origin lock; OpenAPI-private; credential/JWT redaction.

## 3. Authentication & authorization matrix ✅

| Caller | `/health` | `/api/trading/accounts` | own account read | other account | order submit |
|---|---|---|---|---|---|
| no token | 200 | **401** | 401 | 401 | 401 |
| invalid / expired / anonymous | 200 | **401** | 401 | 401 | 401 |
| valid, no `cengine_accounts`, non-owner | 200 | 200 (empty list) | **403** | 403 | 403 |
| valid, `cengine_accounts=[account01]` | 200 | 200 (acct01) | 200 (acct01) | **403** (acct02) | 403 (no order perm) |
| owner (`CENGINE_GATEWAY_OWNER_EMAILS`) | 200 | 200 (all) | 200 | 200 | 403 (order switch OFF) |

(External 401/403/404 rows independently verified over HTTPS — §5.)

## 4. OCI service configuration (Phase 2) ✅

- `/etc/cengine/gateway.env` — **root:root, 0600**; `CENGINE_GATEWAY_SUPABASE_URL` (GLACIAL),
  `_ANON_KEY` (transferred over SSH, never printed), `DEV_ALLOW_ANON=false`,
  `ALLOWED_ORIGINS=https://glacial.cool`, `OWNER_EMAILS=contact@quantumquant.trade`.
- `/etc/systemd/system/cengine-gateway.service` — `User=ubuntu`; `WorkingDirectory=/home/ubuntu/cengine-gateway`
  + its `.venv`; **binds 127.0.0.1:8793**; `enabled` (reboot-persist); `Restart=on-failure`;
  graceful `SIGTERM`/`TimeoutStopSec=15`; journald (`SyslogIdentifier=cengine-gateway`); hardened
  (`ProtectSystem=strict`, `ProtectHome=read-only`, `ReadWritePaths=/opt/cengine/state`,
  `NoNewPrivileges`, `PrivateTmp`, no unrestricted sudo); `adm`+`systemd-journal` for terminal reads.
- Replaced the unmanaged nohup gateway (inherited from an abandoned SSH session). **Staged on a
  temp port 8799 and verified (401 unauth / 404 openapi) before** stopping the nohup. Engines
  (`cengine-account01/02`, `cengine-runtime`) never stopped — all `active` after cutover.
- Repo artifacts: `deploy/systemd/cengine-gateway.service`, `deploy/nginx-glacial-api.conf`,
  `deploy/cengine-gateway.env.example`.

## 5. External HTTPS verification (Phase 4) ✅

`https://api.glacial.cool` (nginx → 127.0.0.1:8793; TLS, HTTP→HTTPS redirect, `server_tokens off`
all preserved):

```
/health                           -> 200
/api/trading/accounts (no token)  -> 401
/api/trading/account01/portfolio  -> 401
/api/trading/account02/portfolio  -> 401   (LIVE account data NOT public without auth)
/api/trading/accounts (bad token) -> 401
/openapi.json                     -> 403
/ (root / any other path)         -> 403
```

Exposed routes: `/health`, `/api/trading/*`, `/ws/trading/*` (WebSocket upgrade via map).
Everything else 403. OpenAPI/docs private.

## 6. Gateway recovery verification ✅

`systemctl restart cengine-gateway` ⇒ `active`, `/health`=200 within seconds; `is-enabled=enabled`
(survives reboot); `Restart=on-failure` recovers crashes. Bind confirmed `127.0.0.1:8793` only.

## 7. Paper/live isolation evidence ✅

`accounts.py` resolves account02 strictly from `*2` env vars with **zero fallback** to the primary
pair, and account02 never inherits account01's (possibly live) endpoint. Locked by
`test_account02_strict_isolation_no_fallback`, `test_account02_never_inherits_live_endpoint`,
`test_repr_masks_credentials`. Credentials are masked in `__repr__` and redacted in all streamed output.

## 8. Frontend integration (Phase 5) ⏳ CODE-READY / config BLOCKED

- Dash client already supports an absolute cross-origin base: `VITE_TRADING_API_BASE` →
  `https://api.glacial.cool/api/trading`; `wsUrl` converts `https→wss` for the live terminal. No
  code change required.
- **Owner-gated (needs Vercel dashboard access):** set these GLACIAL Vercel env vars + redeploy:
  - `VITE_TRADING_API_BASE=https://api.glacial.cool`
  - `VITE_SUPABASE_URL=https://aibxlxndnlsqlutwuriw.supabase.co`  (GLACIAL project — MUST match the gateway)
  - `VITE_SUPABASE_ANON_KEY=<GLACIAL anon key>`
- **Identity requirement:** the owner must sign in with a GLACIAL-project account whose email is
  `contact@quantumquant.trade` (the allowlist) to receive data; any other identity is fail-closed.

## 9. Remaining blockers

1. **Vercel env + redeploy** (Phase 5) — owner action; values in §8.
2. **Owner GLACIAL-project identity** — ensure `contact@quantumquant.trade` exists in
   `aibxlxndnlsqlutwuriw` (and open sign-up is disabled there as defense-in-depth).
3. **Manual order submission** — intentionally OFF (`ENABLE_ORDER_SUBMISSION=0`); live arming needs
   separate explicit authorization (and the engine-side inbox consumer is still default-off).
4. **Authorized-200 end-to-end** — verifiable only after (1)+(2); the gateway path is proven to
   fail-closed (401/403) but a real owner JWT was not minted during qualification.

## 10. Rollback

- **Gateway service →** `sudo systemctl disable --now cengine-gateway`, then restore code
  `mv /home/ubuntu/cengine-gateway/opsgateway{.bak,}` and relaunch the prior process, or simply
  re-enable after a fix. (`opsgateway.bak` is the pre-hardening snapshot.)
- **nginx →** `sudo cp /etc/nginx/sites-available/glacial-api.bak /etc/nginx/sites-available/glacial-api && sudo nginx -t && sudo systemctl reload nginx` (reverts to `/health`-only).
- **env →** `/etc/cengine/gateway.env` is additive; removing it + setting `DEV_ALLOW_ANON=true`
  reverts to the prior (loopback-only) dev posture.
