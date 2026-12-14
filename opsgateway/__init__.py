"""C-Engine OCI operational gateway.

A lightweight, read-only-by-default FastAPI service that *observes* the running
C-Engine trading instances (account01 / account02) on the OCI host and exposes an
authenticated HTTP + WebSocket surface for the BLKPVNTHR.OS trading dashboard.

Design contract (see opsgateway/README.md and ADR):

* It is OFF the trading execution critical path. It never imports the engine
  composition root (``cengine.*`` → ``order_manager`` → native adapters); it reads
  the same durable artifacts the engine produces (journald, the audit JSONL, the
  DuckDB/Parquet lakehouse, broker read-only REST) so a gateway crash, overload, or
  redeploy can never perturb ``trade.py`` / ``trade2.py``.
* It never acquires the account-scoped single-writer lease
  (``RuntimeOwnershipGuard``). All broker access is read-only REST. Manual order
  submission is delegated to the lease-owning engine via an account-scoped request
  inbox the engine drains through its existing ``OrderManager.submit`` chokepoint.
* Credentials never reach the browser and are never logged (see redaction.py).
* It never fabricates runtime or financial values: when a source is unavailable it
  returns an explicit ``unavailable`` / ``stale`` state.
"""

__all__ = ["__version__"]

__version__ = "0.1.0"
