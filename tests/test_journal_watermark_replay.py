"""AuditJournal startup replay must be watermark-gated (startup-performance correctness).

On construction, AuditJournal catches its sinks up from the on-disk journal. It must replay to each
sink ONLY the records beyond that sink's durable watermark. Otherwise a large journal re-ingests
every record into a durable sink (e.g. the DuckDB journal sink: hash + watermark query + insert per
record) on EVERY boot — O(journal size) DB work that spun the live engine for minutes before it
could trade (observed: account02's 244MB journal). A sink with no watermark still receives every
record (unchanged behavior for in-memory sinks).
"""
from cengine.journal import AuditJournal


def _seed_journal(path, n):
    j = AuditJournal(str(path))  # no sinks
    for i in range(n):
        j.append("test", i + 1, {"i": i})  # sequences 1..n
    j.close()


class _WatermarkSink:
    def __init__(self, watermark):
        self._wm = watermark
        self.seen = []

    def watermark(self):
        return self._wm

    def write(self, record):
        self.seen.append(int(record["sequence"]))

    def close(self):
        pass


class _PlainSink:
    def __init__(self):
        self.seen = []

    def write(self, record):
        self.seen.append(int(record["sequence"]))

    def close(self):
        pass


def test_replay_skips_records_at_or_below_sink_watermark(tmp_path):
    p = tmp_path / "audit.jsonl"
    _seed_journal(p, 5)                       # sequences 1..5 on disk
    sink = _WatermarkSink(watermark=3)        # already holds 1..3
    AuditJournal(str(p), sinks=(sink,))       # construction replays
    assert sink.seen == [4, 5]                # only records beyond the watermark


def test_fully_caught_up_sink_receives_nothing(tmp_path):
    p = tmp_path / "audit.jsonl"
    _seed_journal(p, 6)
    sink = _WatermarkSink(watermark=6)        # durable store already has the whole journal
    AuditJournal(str(p), sinks=(sink,))
    assert sink.seen == []                    # zero replay -> zero DB ops -> no startup spin


def test_watermarkless_sink_still_gets_full_replay(tmp_path):
    p = tmp_path / "audit.jsonl"
    _seed_journal(p, 4)
    sink = _PlainSink()                       # no watermark() -> treated as 0
    AuditJournal(str(p), sinks=(sink,))
    assert sink.seen == [1, 2, 3, 4]          # back-compat: full catch-up
