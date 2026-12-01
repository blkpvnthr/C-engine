# ATPI — December 1, 2026 Session Execution Plan (LIVE_DATA_SHADOW)

Mode: **LIVE_DATA_SHADOW** (genuine real-time SIP data; ATPI inference advisory; **no ATPI broker
orders**). The existing engine (`trade.py`) owns market data, warm-up, protection, and the sole order
path exactly as today; ATPI observes and journals predictions only.

2026-12-01 is a verified regular NYSE session (Tuesday; readiness check confirms trading day).

| Time (ET) | Activity | Command / mechanism |
|---|---|---|
| 7:00 AM | Environment, artifact & config validation | `python tools/atpi_premarket_check.py` (fail-closed) |
| 7:15 AM | Historical warm-up (existing scheduler) | existing continuous warm-up; `python -m cengine.lakehouse historical …` if gaps |
| 8:00 AM | SIP connectivity & entitlement | existing `tools/sip_verify.py` |
| 8:30 AM | Model inference + resource health | readiness check `model.reload_and_infer` |
| 9:00 AM | Final pre-session readiness | `python tools/atpi_premarket_check.py` → must be LIVE_DATA_SHADOW_READY |
| 9:30 AM–4:00 PM | Shadow inference + immutable prediction journaling | `ATPIShadowModel.from_registry()` → `recommend()` → `journal_recommendation()` |
| 4:00 PM | Session close | existing engine close |
| After close | Forward evaluation vs journaled predictions (§60) | re-score journal once outcomes mature |

**Boundaries:** ATPI emits advisory `ATPIRecommendation`s only; the native RiskEngine, −0.5% protective
exit + 5-second backstop, and centralized OrderManager are unchanged; live-capital stays disabled. A
successful WebSocket send is never treated as a confirmed subscription (existing provider-confirmed
lifecycle governs). No launchd task is claimed as installed unless actually installed and verified.
