# MongoDB Decommission Verification (directive §4 / §12)

**Method:** READ-ONLY audit (grep/ripgrep, Read, `importlib.util.find_spec` — no import, no connection). No file modified; no Mongo service contacted. Worktree `worktree-M10`. Date 2026-12-02. Independently consistent with the reconnaissance findings.

## Verdict
**MongoDB is ABSENT from the required canonical runtime execution path. YES — the runtime starts and runs without MongoDB.**

The live composition root (`_engine_composition_root`) and `MarketEngine.__init__` build a local **Parquet** audit-journal replica (`ParquetJournalStore`) over the authoritative **JSONL** `AuditJournal`; they never import `pymongo`, never instantiate `MongoDailyJournalStore`, never read `mongodb_*` config. `pymongo` is an opt-in extra (`pyproject.toml` `nosql`) and is **not installed** in the venv (`find_spec('pymongo')` → False; `motor` → False). The decommission is explicitly marked at `trade.py` ("MongoDB journaling requirement removed … No network journal dependency gates startup").

## Classification summary (full evidence in audit)
- **DEAD** (present, never invoked by runtime): `cengine/nosql_journal.py::MongoDailyJournalStore` (lazy `pymongo` import only reached if instantiated — runtime never does); `tests/test_nosql_journal.py` (injects a fake client factory; passes without pymongo/live Mongo).
- **OPTIONAL** (back-compat parsing / tooling, not required): `EngineConfig.mongodb_*` fields + CLI `--mongodb-*` + `CENGINE_MONGODB_*` env (parsed, **never read** — no consumer of `config.mongodb_*`); `pyproject.toml` `nosql` extra; `atlas-credentials.env` file-load in `trade.py` + 3 tools (loads a general creds file; no Mongo client); `cengine/certification/audit.py` lists `cengine.nosql_journal` in an inventory (import succeeds without pymongo via lazy import; makes no connection).
- **DOC/ARTIFACT** (no runtime effect, some stale): `README.md` "Daily NoSQL journal" section; `INTEGRATION.md` lines stating a paper run "needs … Mongo" (**stale/inaccurate** — correct these); `reports/*` historical snapshots.
- **ACTIVE:** none found. `rg 'mongodb' cengine/` → zero (outside the dead `nosql_journal.py`).

## Safe-removal recommendation (only after green regression + paper smoke start)
- Remove `cengine/nosql_journal.py` + `tests/test_nosql_journal.py` **and** drop `"cengine.nosql_journal"` from `cengine/certification/audit.py` in the same change (else certification's live-import fails).
- Remove the `nosql` extra from `pyproject.toml` once the module is gone.
- Correct stale `INTEGRATION.md`/`README.md` Mongo-mandate wording.
- **Retain (low-risk back-compat):** `EngineConfig.mongodb_*` parsing + `atlas-credentials.env` loaders (that file also holds Alpaca creds) — remove only in a deliberate, separately-sequenced config-schema cleanup with a deprecation note.

## Data preservation (do NOT delete)
- Authoritative JSONL `AuditJournal` (`CENGINE_JOURNAL_PATH`, default `./state/audit.jsonl`) — **not Mongo**; the recovery source of truth.
- Parquet audit replica under the lakehouse root.
- Any live MongoDB historical data (`journal_YYYYMMDD` collections) — **OPEN ITEM:** confirm whether any live Mongo data exists and export it before any server teardown. This audit did not connect to any Mongo instance and makes no claim about server-side data existence.

## Attestation
All operations read-only. No Mongo client constructed, no `mongodb://` dialed, no service started/stopped/probed/modified. No files changed by the audit.
