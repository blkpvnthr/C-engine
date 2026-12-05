"""M10 Stage 9 — inert com.cengine.account02 launchd service definition + scripts (§12)."""

from __future__ import annotations

import plistlib
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TEMPLATE = REPO / "deploy" / "launchd" / "com.cengine.account02.plist.template"
SCRIPT = REPO / "scripts" / "account02_service.sh"


def _rendered_plist() -> dict:
    raw = TEMPLATE.read_text(encoding="utf-8")
    raw = raw.replace("__REPO__", "/opt/cengine")
    raw = raw.replace("__PYTHON__", "/opt/cengine/.venv/bin/python")
    return plistlib.loads(raw.encode("utf-8"))


def test_plist_template_exists_and_is_wellformed():
    assert TEMPLATE.exists()
    pl = _rendered_plist()  # raises if not valid plist XML
    assert pl["Label"] == "com.cengine.account02"


def test_plist_runs_trade2_via_shared_runtime():
    pl = _rendered_plist()
    args = pl["ProgramArguments"]
    assert any(a.endswith("trade2.py") for a in args)
    # NOT a subprocess of trade.py and NOT `python -m cengine.runtime`
    assert not any("trade.py" == Path(a).name for a in args)
    assert "cengine.runtime" not in args


def test_plist_pins_account02_and_holds_no_secrets():
    pl = _rendered_plist()
    env = pl["EnvironmentVariables"]
    assert env["CENGINE_ACCOUNT"] == "account02"
    # The precise safety property: the plist SETS no credential env var (only the
    # account selector + PYTHONUNBUFFERED). Credentials come from the protected .env.
    assert set(env) == {"CENGINE_ACCOUNT", "PYTHONUNBUFFERED"}
    for forbidden in ("ALPACA_API_KEY", "ALPACA_SECRET_KEY", "APCA_API_KEY_ID",
                      "ALPACA_API_KEY2", "ALPACA_SECRET_KEY2"):
        assert forbidden not in env  # no credential KEY is set in the plist


def test_plist_lifecycle_and_logging_fields():
    pl = _rendered_plist()
    assert pl["ProcessType"] == "Standard"          # trader, not Background
    assert pl["KeepAlive"]["Crashed"] is True
    assert pl["KeepAlive"]["SuccessfulExit"] is False
    assert int(pl["ThrottleInterval"]) >= 60         # restart throttling
    assert int(pl["ExitTimeOut"]) >= 30              # graceful shutdown window
    assert "logs/account02" in pl["StandardOutPath"]
    assert "logs/account02" in pl["StandardErrorPath"]


def test_service_script_exists_and_guards_mutations():
    assert SCRIPT.exists()
    import os

    assert os.access(SCRIPT, os.X_OK), "service script must be executable"
    body = SCRIPT.read_text(encoding="utf-8")
    # mutating ops require explicit --confirm
    assert "_require_confirm" in body
    assert '"--confirm"' in body
    # only ever touches the account02 label (never the live services): no launchctl
    # command line may reference com.cengine.runtime or a com.quantumquant.* service.
    assert "com.cengine.account02" in body
    for line in body.splitlines():
        if "launchctl" in line:
            assert "com.quantumquant" not in line
            assert "com.cengine.runtime" not in line
    # provides all five operations
    for op in ("install", "activate", "status", "shutdown", "rollback"):
        assert f"{op})" in body
