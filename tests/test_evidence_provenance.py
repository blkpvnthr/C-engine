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


def test_m10_multi_asset_provenance_present_and_non_profitable():
    """M10.3: crypto/overnight observations are intelligence-only, never profitability."""
    m10 = (EvidenceProvenance.HISTORICAL_CRYPTO_REPLAY,
           EvidenceProvenance.LIVE_CRYPTO_OBSERVATION,
           EvidenceProvenance.LIVE_CRYPTO_ORDERBOOK,
           EvidenceProvenance.HISTORICAL_BOATS_REPLAY,
           EvidenceProvenance.LIVE_OVERNIGHT_INDICATIVE)
    for p in m10:
        assert p.profitability_claim_allowed is False, p
        assert p.is_paper is False, p
    # Overnight/BOATS data is delayed/indicative; live crypto and genuine-live are not.
    assert EvidenceProvenance.LIVE_OVERNIGHT_INDICATIVE.is_delayed is True
    assert EvidenceProvenance.HISTORICAL_BOATS_REPLAY.is_delayed is True
    assert EvidenceProvenance.LIVE_CRYPTO_OBSERVATION.is_delayed is False
    assert EvidenceProvenance.GENUINE_LIVE.is_delayed is False


def test_provenance_taxonomy_count():
    # 11 original + 5 M10 multi-asset/session observations
    assert len(list(EvidenceProvenance)) == 16
