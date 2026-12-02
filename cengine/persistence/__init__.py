"""Canonical DuckDB persistence layer (DuckDB Persistence Architecture directive).

DuckDB is the canonical embedded database; Parquet is the archival/research format.
This package owns account-scoped database identity, execution-durability sinks, native
schemas and resource governance. It composes with (does not replace) the analytical
``cengine.lakehouse`` sub-tier, which remains the Parquet + DuckDB-catalog store.
"""
