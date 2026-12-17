"""Canonical DuckDB trading schema (DuckDB directive §3).

Fourteen account-scoped record types, one per directive bullet. Every table is
stamped with the non-secret ``account_key`` and carries a primary key so ingestion
is idempotent (``INSERT ... ON CONFLICT DO NOTHING``). Monetary values are stored as
integer price *ticks* (consistent with the engine's native tick representation);
free-form structured detail is stored as JSON text. This is a canonical operational
schema — it never stores credentials.
"""

from __future__ import annotations

SCHEMA_VERSION = "trading-1.0.0"

# Internal bookkeeping table (not one of the 14 record types).
SCHEMA_META_TABLE = "_trading_schema_meta"
SCHEMA_META_DDL = f"""
CREATE TABLE IF NOT EXISTS {SCHEMA_META_TABLE} (
    version VARCHAR NOT NULL,
    account_key VARCHAR NOT NULL,
    created_ns BIGINT NOT NULL
)
"""

# The 14 canonical record types. Insertion order matters only for readability.
TABLES: dict[str, str] = {
    "account_identity": """
        CREATE TABLE IF NOT EXISTS account_identity (
            account_key          VARCHAR NOT NULL,
            brokerage_account_id VARCHAR NOT NULL,
            environment          VARCHAR NOT NULL,
            owner                VARCHAR,
            created_ns           BIGINT,
            PRIMARY KEY (account_key)
        )
    """,
    "account_snapshots": """
        CREATE TABLE IF NOT EXISTS account_snapshots (
            account_key         VARCHAR NOT NULL,
            as_of_ns            BIGINT  NOT NULL,
            cash_ticks          BIGINT,
            buying_power_ticks  BIGINT,
            equity_ticks        BIGINT,
            realized_pnl_ticks  BIGINT,
            intraday_pnl_ticks  BIGINT,
            PRIMARY KEY (account_key, as_of_ns)
        )
    """,
    "positions": """
        CREATE TABLE IF NOT EXISTS positions (
            account_key      VARCHAR NOT NULL,
            symbol           VARCHAR NOT NULL,
            as_of_ns         BIGINT  NOT NULL,
            quantity         BIGINT,
            avg_price_ticks  BIGINT,
            PRIMARY KEY (account_key, symbol, as_of_ns)
        )
    """,
    "orders": """
        CREATE TABLE IF NOT EXISTS orders (
            account_key       VARCHAR NOT NULL,
            client_order_id   VARCHAR NOT NULL,
            venue_order_id    VARCHAR,
            symbol            VARCHAR,
            side              VARCHAR,
            order_type        VARCHAR,
            tif               VARCHAR,
            quantity          BIGINT,
            limit_price_ticks BIGINT,
            stop_price_ticks  BIGINT,
            strategy          VARCHAR,
            created_ns        BIGINT,
            status            VARCHAR,
            PRIMARY KEY (account_key, client_order_id)
        )
    """,
    "order_events": """
        CREATE TABLE IF NOT EXISTS order_events (
            account_key     VARCHAR NOT NULL,
            client_order_id VARCHAR NOT NULL,
            event_seq       BIGINT  NOT NULL,
            ts_ns           BIGINT,
            status          VARCHAR,
            detail          VARCHAR,
            PRIMARY KEY (account_key, client_order_id, event_seq)
        )
    """,
    "fills": """
        CREATE TABLE IF NOT EXISTS fills (
            account_key     VARCHAR NOT NULL,
            client_order_id VARCHAR NOT NULL,
            fill_seq        BIGINT  NOT NULL,
            ts_ns           BIGINT,
            quantity        BIGINT,
            price_ticks     BIGINT,
            PRIMARY KEY (account_key, client_order_id, fill_seq)
        )
    """,
    "strategy_recommendations": """
        CREATE TABLE IF NOT EXISTS strategy_recommendations (
            account_key       VARCHAR NOT NULL,
            recommendation_id VARCHAR NOT NULL,
            ts_ns             BIGINT,
            symbol            VARCHAR,
            strategy          VARCHAR,
            side              VARCHAR,
            score             DOUBLE,
            detail            VARCHAR,
            PRIMARY KEY (account_key, recommendation_id)
        )
    """,
    "risk_decisions": """
        CREATE TABLE IF NOT EXISTS risk_decisions (
            account_key     VARCHAR NOT NULL,
            decision_id     VARCHAR NOT NULL,
            ts_ns           BIGINT,
            client_order_id VARCHAR,
            approved        BOOLEAN,
            reason          VARCHAR,
            policy_version  VARCHAR,
            PRIMARY KEY (account_key, decision_id)
        )
    """,
    "protective_exits": """
        CREATE TABLE IF NOT EXISTS protective_exits (
            account_key VARCHAR NOT NULL,
            exit_id     VARCHAR NOT NULL,
            ts_ns       BIGINT,
            symbol      VARCHAR,
            trigger     VARCHAR,
            quantity    BIGINT,
            detail      VARCHAR,
            PRIMARY KEY (account_key, exit_id)
        )
    """,
    "reconciliation_events": """
        CREATE TABLE IF NOT EXISTS reconciliation_events (
            account_key VARCHAR NOT NULL,
            recon_id    VARCHAR NOT NULL,
            ts_ns       BIGINT,
            kind        VARCHAR,
            detail      VARCHAR,
            PRIMARY KEY (account_key, recon_id)
        )
    """,
    "runtime_audit_events": """
        CREATE TABLE IF NOT EXISTS runtime_audit_events (
            account_key  VARCHAR NOT NULL,
            sequence     BIGINT  NOT NULL,
            kind         VARCHAR,
            ts_ns        BIGINT,
            payload_json VARCHAR,
            sha256       VARCHAR,
            PRIMARY KEY (account_key, sequence)
        )
    """,
    "feed_transition_events": """
        CREATE TABLE IF NOT EXISTS feed_transition_events (
            account_key   VARCHAR NOT NULL,
            transition_id VARCHAR NOT NULL,
            ts_ns         BIGINT,
            from_feed     VARCHAR,
            to_feed       VARCHAR,
            reason        VARCHAR,
            session       VARCHAR,
            PRIMARY KEY (account_key, transition_id)
        )
    """,
    "market_data_quality_events": """
        CREATE TABLE IF NOT EXISTS market_data_quality_events (
            account_key VARCHAR NOT NULL,
            event_id    VARCHAR NOT NULL,
            ts_ns       BIGINT,
            symbol      VARCHAR,
            feed        VARCHAR,
            kind        VARCHAR,
            detail      VARCHAR,
            PRIMARY KEY (account_key, event_id)
        )
    """,
    "research_metadata": """
        CREATE TABLE IF NOT EXISTS research_metadata (
            account_key VARCHAR NOT NULL,
            key         VARCHAR NOT NULL,
            ts_ns       BIGINT,
            value_json  VARCHAR,
            PRIMARY KEY (account_key, key)
        )
    """,
}

# Primary-key columns per table (used to build idempotent ON CONFLICT clauses).
PRIMARY_KEYS: dict[str, tuple[str, ...]] = {
    "account_identity": ("account_key",),
    "account_snapshots": ("account_key", "as_of_ns"),
    "positions": ("account_key", "symbol", "as_of_ns"),
    "orders": ("account_key", "client_order_id"),
    "order_events": ("account_key", "client_order_id", "event_seq"),
    "fills": ("account_key", "client_order_id", "fill_seq"),
    "strategy_recommendations": ("account_key", "recommendation_id"),
    "risk_decisions": ("account_key", "decision_id"),
    "protective_exits": ("account_key", "exit_id"),
    "reconciliation_events": ("account_key", "recon_id"),
    "runtime_audit_events": ("account_key", "sequence"),
    "feed_transition_events": ("account_key", "transition_id"),
    "market_data_quality_events": ("account_key", "event_id"),
    "research_metadata": ("account_key", "key"),
}

# ---------------------------------------------------------------------------
# M11.3-B — durable execution-acceptance state (directive §5/§6/§7/§9).
#
# These four tables are kept in a SEPARATE dict (not merged into ``TABLES``) on
# purpose: the schema-migration registry defines its ``v1`` migration as the exact
# rendered DDL of ``TABLES``, so merging here would silently change v1's checksum and
# trip drift detection. Instead they are an explicit additive migration (``v3``) and
# are also created idempotently by ``TradingDatabase._ensure_schema``. They are
# append-only — every fact is idempotent on its primary key (``ON CONFLICT DO
# NOTHING``); current state is a max()/latest-row read, so recovery is a deterministic
# replay of durable facts with no in-place UPDATE. Monetary values are integer *ticks*.
# No credentials or complete brokerage account numbers are ever stored here (the
# ``account_key`` is the non-secret hashed identity, consistent with the other tables).
EXECUTION_DURABILITY_TABLES: dict[str, str] = {
    # The authoritative accepted *economic* fill fact. One row per distinct accepted
    # cumulative quantity for an order; re-delivery of the same cumulative is an
    # idempotent no-op insert. Replaying these rows in event order deterministically
    # reconstructs strategy attribution, strategy-state inventory and cost basis.
    "execution_acceptances": """
        CREATE TABLE IF NOT EXISTS execution_acceptances (
            account_key                VARCHAR NOT NULL,
            client_order_id            VARCHAR NOT NULL,
            cumulative_accepted        BIGINT  NOT NULL,
            venue_order_id             VARCHAR,
            symbol                     VARCHAR,
            strategy                   VARCHAR,
            side                       VARCHAR,
            outcome                    VARCHAR NOT NULL,
            incremental_quantity       BIGINT  NOT NULL,
            fill_price_ticks           BIGINT,
            cumulative_avg_price_ticks BIGINT,
            event_ns                   BIGINT  NOT NULL,
            ingest_ns                  BIGINT  NOT NULL,
            venue_sequence             BIGINT,
            seq_scope                  VARCHAR,
            PRIMARY KEY (account_key, client_order_id, cumulative_accepted)
        )
    """,
    # Scoped replay watermark. The provider sequence's ordering guarantee is per-ORDER
    # (OrderManager validates out-of-order per client_order_id), so the watermark is
    # scoped, NOT a single per-account maximum (which would be an invalid universal
    # replay cursor). Append-only; current watermark is max(venue_sequence) per scope.
    "execution_recovery_watermarks": """
        CREATE TABLE IF NOT EXISTS execution_recovery_watermarks (
            account_key    VARCHAR NOT NULL,
            scope_kind     VARCHAR NOT NULL,
            scope_id       VARCHAR NOT NULL,
            venue_sequence BIGINT  NOT NULL,
            updated_ns     BIGINT  NOT NULL,
            PRIMARY KEY (account_key, scope_kind, scope_id, venue_sequence)
        )
    """,
    # Quarantine event log. Append-only; the current quarantine state of a scope is the
    # ``state`` of its latest (max event_seq) row. Enforced against execution eligibility
    # (a quarantined scope cannot increase exposure), not merely audited.
    "execution_quarantine": """
        CREATE TABLE IF NOT EXISTS execution_quarantine (
            account_key VARCHAR NOT NULL,
            scope       VARCHAR NOT NULL,
            event_seq   BIGINT  NOT NULL,
            state       VARCHAR NOT NULL,
            reason      VARCHAR,
            ts_ns       BIGINT  NOT NULL,
            PRIMARY KEY (account_key, scope, event_seq)
        )
    """,
    # Idempotent projection-completion tracking. A downstream economic projection
    # (position_book / strategy_state / native_risk / ...) is "applied" for a given
    # accepted economic point iff a row exists. A durable acceptance whose projection
    # row is missing is incomplete work to recover after a crash.
    "execution_projection_state": """
        CREATE TABLE IF NOT EXISTS execution_projection_state (
            account_key         VARCHAR NOT NULL,
            projection          VARCHAR NOT NULL,
            client_order_id     VARCHAR NOT NULL,
            cumulative_accepted BIGINT  NOT NULL,
            applied_ns          BIGINT  NOT NULL,
            PRIMARY KEY (account_key, projection, client_order_id, cumulative_accepted)
        )
    """,
}

# M11.4 — additive fractional nano-unit columns on execution_acceptances (increment 10).
# Added as explicit forward-only ALTERs (NOT folded into the CREATE DDL above, which would change
# migration v3's checksum and trip drift detection — exactly the hazard noted for the durability
# tables). ``ADD COLUMN IF NOT EXISTS ... DEFAULT 0`` is idempotent and defaults existing rows to 0
# (= whole-share, byte-identical: recovery falls back to ``incremental_quantity * 1e9`` for a 0),
# so an existing account database — including the live account02 DB — upgrades in place with no
# SCHEMA_VERSION bump and no fail-closed open.
EXECUTION_ACCEPTANCE_NANOS_MIGRATION: tuple[str, ...] = (
    "ALTER TABLE execution_acceptances "
    "ADD COLUMN IF NOT EXISTS cumulative_accepted_nanos BIGINT DEFAULT 0",
    "ALTER TABLE execution_acceptances "
    "ADD COLUMN IF NOT EXISTS incremental_nanos BIGINT DEFAULT 0",
)

EXECUTION_DURABILITY_PRIMARY_KEYS: dict[str, tuple[str, ...]] = {
    "execution_acceptances": ("account_key", "client_order_id", "cumulative_accepted"),
    "execution_recovery_watermarks": (
        "account_key", "scope_kind", "scope_id", "venue_sequence"),
    "execution_quarantine": ("account_key", "scope", "event_seq"),
    "execution_projection_state": (
        "account_key", "projection", "client_order_id", "cumulative_accepted"),
}

# Convenience union for callers that persist execution-durability facts.
ALL_TABLES: dict[str, str] = {**TABLES, **EXECUTION_DURABILITY_TABLES}
