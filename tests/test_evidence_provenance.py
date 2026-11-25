"""§7: the EvidenceProvenance taxonomy and its integrity gate.

Paper execution evidence is prospective broker-simulation evidence, not genuine live
execution; only GENUINE_LIVE may back a profitability claim. This guards against
labeling paper/replay/simulated/shadow evidence as realized live performance.
"""

from __future__ import annotations

from cengine.decision_events import EvidenceProvenance


def test_only_genuine_live_can_claim_profitability():
    assert EvidenceProvenance.GENUINE_LIVE.profitability_claim_allowed is True
    for p in EvidenceProvenance:
        if p is EvidenceProvenance.GENUINE_LIVE:
            continue
        assert p.profitability_claim_allowed is False, p


def test_paper_classes_identified_and_distinct_from_live():
    assert EvidenceProvenance.PAPER_FILL.is_paper is True
    assert EvidenceProvenance.PAPER_POSITION_OUTCOME.is_paper is True
    assert EvidenceProvenance.GENUINE_LIVE.is_paper is False
    assert EvidenceProvenance.HISTORICAL_SIMULATED.is_paper is False


def test_all_eleven_provenance_classes_present():
    assert len(list(EvidenceProvenance)) == 11
