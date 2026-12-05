"""Dashboard panel rendering for the sentiment subsystem (M9 §15).

Formats the service's ``dashboard_stats()`` dict into the milestone's panels. It
only ever displays *observed* values -- missing data renders as ``n/a``, never a
fabricated healthy state. Two outputs are provided: ``panel_lines`` (list of
``(tag, message)`` tuples for the engine's ``ConsoleDecisionStream._emit``) and
``format_panels`` (a boxed multi-line string for standalone display / the report).
"""

from __future__ import annotations


def _g(d: dict, *path, default="n/a"):
    cur = d
    for key in path:
        if not isinstance(cur, dict) or key not in cur or cur[key] is None:
            return default
        cur = cur[key]
    return cur


def panel_lines(stats: dict) -> list[tuple[str, str]]:
    """Return (tag, message) lines for the engine's decision stream."""
    if not stats:
        return [("SENTIMENT", "subsystem initializing / no assessment yet")]
    lines: list[tuple[str, str]] = []

    feed = stats.get("feed", {})
    lines.append((
        "MKT-DATA",
        f"primary={_g(feed,'requested')} active={_g(feed,'active')} state={_g(feed,'state')} "
        f"failovers={_g(feed,'failovers',default=0)} degraded={_g(feed,'degraded',default=False)}",
    ))

    sent = stats.get("sentiment")
    if sent:
        dims = sent.get("dimensions", {})
        dim_str = " ".join(f"{k}={v:+.0f}" for k, v in dims.items())
        lines.append((
            "SENTIMENT",
            f"composite={_g(sent,'composite'):+} conf={_g(sent,'confidence')} "
            f"cov={_g(sent,'coverage')} {_g(sent,'label')} news={_g(sent,'news_score')} "
            f"clusters={_g(sent,'news_clusters',default=0)} "
            f"degraded={_g(sent,'degraded')} | {dim_str}",
        ))

    reg = stats.get("regime")
    if reg:
        lines.append((
            "REGIME",
            f"{_g(reg,'current')} (prev {_g(reg,'previous')}) conf={_g(reg,'confidence')} "
            f"cov={_g(reg,'coverage')} dur={_g(reg,'duration',default=0)} "
            f"p_trans={_g(reg,'transition_prob')} vol_shock={_g(reg,'vol_shock')} "
            f"-> {_g(reg,'strategy')} degraded={_g(reg,'degraded')}",
        ))

    models = stats.get("models", {})
    lines.append((
        "MODELS",
        f"finbert={_g(models,'finbert',default=False)} "
        f"roberta={_g(models,'roberta',default=False)} "
        f"finvader={_g(models,'finvader',default=False)} "
        f"available={','.join(models.get('available', [])) or 'none'}",
    ))

    lh = stats.get("lakehouse", {})
    lines.append((
        "DATA-ENG",
        f"records={_g(lh,'total_records',default=0)} "
        f"sip_snap={_g(lh,'sip_snapshot_records',default=0)} "
        f"iex_snap={_g(lh,'iex_snapshot_records',default=0)} "
        f"sources_ok={sum(1 for s in stats.get('sources', []) if s.get('available'))}"
        f"/{len(stats.get('sources', []))}",
    ))
    return lines


def format_panels(stats: dict) -> str:
    """Boxed multi-section rendering matching the §15 layout (for the report)."""
    if not stats:
        return "[SENTIMENT INTELLIGENCE] not yet assessed"
    feed = stats.get("feed", {})
    sent = stats.get("sentiment", {}) or {}
    reg = stats.get("regime", {}) or {}
    models = stats.get("models", {})
    lh = stats.get("lakehouse", {})
    sources = stats.get("sources", [])
    lt = feed.get("last_transition")

    def row(label, value):
        return f"{label:<26}{value}"

    out = []
    out.append("[MARKET DATA INFRASTRUCTURE]")
    out.append(row("Primary feed:", feed.get("requested", "n/a")))
    out.append(row("Fallback feed:", feed.get("iex_health", {}).get("feed", "iex")))
    out.append(row("Active feed:", feed.get("active", "n/a")))
    out.append(row("Feed state:", feed.get("state", "n/a")))
    out.append(row("Failover count:", feed.get("failovers", 0)))
    out.append(row("Last transition:", lt.get("reason") if lt else "none"))
    out.append(row("Degraded:", feed.get("degraded", False)))
    out.append("")
    out.append("[SENTIMENT INTELLIGENCE]")
    out.append(row("Composite sentiment:", sent.get("composite", "n/a")))
    out.append(row("Confidence:", sent.get("confidence", "n/a")))
    out.append(row("Evidence coverage:", sent.get("coverage", "n/a")))
    for dim, val in (sent.get("dimensions", {}) or {}).items():
        out.append(row(f"  {dim}:", val))
    out.append(row("News sentiment:", sent.get("news_score", "n/a")))
    out.append("")
    out.append("[MARKET REGIME]")
    out.append(row("Current regime:", reg.get("current", "n/a")))
    out.append(row("Previous regime:", reg.get("previous", "n/a")))
    out.append(row("Confidence:", reg.get("confidence", "n/a")))
    out.append(row("Evidence coverage:", reg.get("coverage", "n/a")))
    out.append(row("Regime duration:", reg.get("duration", "n/a")))
    out.append(row("Transition prob:", reg.get("transition_prob", "n/a")))
    out.append(row("Vol shock:", reg.get("vol_shock", "n/a")))
    out.append(row("Strategy rec:", reg.get("strategy", "n/a")))
    out.append(row("Degraded mode:", reg.get("degraded", "n/a")))
    out.append("")
    out.append("[MODEL INFRASTRUCTURE]")
    out.append(row("FinBERT:", models.get("finbert", False)))
    out.append(row("RoBERTa:", models.get("roberta", False)))
    out.append(row("FinVADER:", models.get("finvader", False)))
    out.append(row("Available:", ",".join(models.get("available", [])) or "none"))
    out.append("")
    out.append("[DATA ENGINEERING]")
    n_ok = sum(1 for s in sources if s.get("available"))
    out.append(row("Source availability:", f"{n_ok}/{len(sources)}"))
    out.append(row("SIP Parquet records:", lh.get("sip_snapshot_records", 0)))
    out.append(row("IEX Parquet records:", lh.get("iex_snapshot_records", 0)))
    out.append(row("Total records:", lh.get("total_records", 0)))
    return "\n".join(out)
