# C-Engine Trading Dashboard — Deployment & Rollback Runbook

Two deployable units: the **operational gateway** (this repo, OCI) and the **dashboard
frontend** (BLKPVNTHR-OS, Vercel/nginx web tier). The gateway stays off the trading
critical path; neither deploy touches `cengine-account01` / `cengine-account02`.

## 0. Pre-flight (do not skip)
- Confirm engines healthy and untouched: `systemctl is-active cengine-account01 cengine-runtime`.
- Confirm deployed identity: `git -C /opt/cengine describe --tags` → `cengine-oci-deploy-v2.1` (df4e678).
- Gateway auth: set `CENGINE_GATEWAY_SUPABASE_URL` + `CENGINE_GATEWAY_SUPABASE_ANON_KEY`
  in the unit and leave `CENGINE_GATEWAY_DEV_ALLOW_ANON` **unset**. Never public-bind with dev-anon.

## 1. Gateway (OCI) — authorization-gated
```
# ship code with the repo (once opsgateway/ is merged + pulled to /opt/cengine), then:
sudo install -d -o ubuntu -g ubuntu /opt/cengine-gateway
/opt/cengine/.venv/bin/python -m venv /opt/cengine-gateway/.venv
/opt/cengine-gateway/.venv/bin/pip install -r /opt/cengine/opsgateway/requirements.txt duckdb==2.0.1 websockets httpx
sudo cp /opt/cengine/deploy/systemd/cengine-gateway.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now cengine-gateway
systemctl is-active cengine-gateway && curl -s http://127.0.0.1:8793/health
```
Verify over the SSH tunnel first (`ssh -L 8793:127.0.0.1:8793 cengine`) before exposing.

## 2. Public exposure (OCI security-list + nginx) — authorization-gated
- Keep the OCI security list / firewall as-is for the c-engine host (no new public port).
  The gateway is reached only via the web tier's private path.
- On the web tier serving `os.blkpvnthr.com`: add `deploy/nginx-trading-gateway.conf`'s
  `location /trading-api/` block + the `map $http_upgrade $connection_upgrade` line, then
  `sudo nginx -t && sudo systemctl reload nginx`.
- If the web tier ≠ c-engine host, point `proxy_pass` at the c-engine **private** address
  and open that port ONLY on the private subnet (OCI security list, source = web-tier subnet).

## 3. Frontend (BLKPVNTHR-OS)
- Set `VITE_TRADING_API_BASE=/trading-api` (same-origin) in the web build env.
- Merge `feature/cengine-trading-dashboard`; `npm run build`; deploy per existing pipeline
  (nginx `/var/www/blk/current` or Vercel). The `/engines/trading` route then renders.

## 4. Acceptance (must pass before declaring done)
- `/engines/trading` loads; account tabs switch and re-key every component.
- Metrics/positions/orders match the broker; account02 shows honest LIVE+OFFLINE state.
- Terminal streams real journald; pause stops display only; reconnect recovers via cursor.
- Order preview validates; submission stays disabled (inbox consumer not yet wired).
- Closing the browser does not interrupt either engine (`systemctl is-active` unchanged).

## Rollback
- Frontend: redeploy the previous build / revert the merge. The dashboard is additive —
  reverting removes the route with zero effect on trading.
- Gateway: `sudo systemctl disable --now cengine-gateway` (engines unaffected — the
  gateway is a pure observer). Remove the nginx block + reload to cut browser access.
- No data migration is involved; nothing to un-migrate. The engines never depend on the
  gateway, so a full dashboard outage degrades to "no dashboard", never "no trading".
