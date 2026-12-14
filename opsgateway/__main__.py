"""Run the operational gateway: ``python -m opsgateway`` (PYTHONPATH=/opt/cengine).

Binds to 127.0.0.1 by default; reached in development over the authorized SSH tunnel.
Public exposure is a separate, authorization-gated step (security-list + TLS + proxy).
"""

from __future__ import annotations

import logging

import uvicorn

from .app import create_app
from .config import load_settings


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s opsgateway %(message)s",
    )
    settings = load_settings()
    settings.validate()
    app = create_app(settings)
    logging.getLogger("opsgateway").info(
        "starting gateway host=%s port=%s accounts=%s auth=%s order_submit=%s",
        settings.host, settings.port, list(settings.accounts),
        "dev-anon" if settings.dev_allow_anon else "supabase-jwt",
        settings.enable_order_submission,
    )
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="info", access_log=False)


if __name__ == "__main__":
    main()
