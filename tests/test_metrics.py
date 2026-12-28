from cengine.metrics import PortfolioMetricsCollector
from cengine.portfolio import AccountSnapshot, AccountState, BrokerPosition, PositionBook
from cengine.reservations import RiskReservation, RiskReservationBook
from order_manager import Side


class Prices:
    def price_ticks(self, symbol: str) -> int:
        assert symbol == "AAPL"
        return 110


def test_portfolio_metrics_include_exposure_reservations_and_drawdown():
    account = AccountState()
    account.replace_from_broker(AccountSnapshot(1_000, 2_000, 3_000, 25, 1))
    positions = PositionBook()
    positions.replace_from_broker((BrokerPosition("AAPL", 2, 100),), (), 1)
    reservations = RiskReservationBook()
    reservations.reserve(RiskReservation("c1", "AAPL", Side.BUY, 3, 105))
    collector = PortfolioMetricsCollector(account, positions, reservations, Prices())

    first = collector.snapshot(10)
    assert first.gross_exposure_ticks == 220
    assert first.net_exposure_ticks == 220
    assert first.reserved_notional_ticks == 315
    assert first.drawdown_bps == 0

    account.replace_from_broker(AccountSnapshot(900, 1_800, 2_700, 25, 2))
    assert collector.snapshot(11).drawdown_bps == 1_000


class FlatPrice:
    def __init__(self, px: int) -> None:
        self._px = px

    def price_ticks(self, symbol: str) -> int:
        return self._px


def test_fractional_subshare_position_is_counted_and_valued():
    # A broker position of 0.714435 shares (whole-share floor == 0) must still be counted and must
    # contribute its exact value to exposure. The snapshot previously used position.quantity (the
    # toward-zero whole-share FLOOR), so a sub-1-share fractional holding floored to 0 and vanished
    # from both position_count and gross/net exposure — diverging from the broker API, which reports
    # it. Live incident: account01 held XLF 135.03 + XLV 0.714435 but metrics showed positions=1 and
    # excluded XLV from exposure. Exposure must be computed from the exact quantity_nanos.
    account = AccountState()
    account.replace_from_broker(AccountSnapshot(2_333, 12_000, 9_868, 0, 1))
    positions = PositionBook()
    positions.replace_from_broker((
        BrokerPosition("XLF", 135, 5_488),                             # 135 whole shares
        BrokerPosition("XLV", 0, 17_754, quantity_nanos=714_435_000),  # 0.714435 shares, floor 0
    ), (), 1)
    collector = PortfolioMetricsCollector(account, positions, RiskReservationBook(), FlatPrice(110))

    m = collector.snapshot(10)
    assert m.position_count == 2                      # the sub-1-share fractional position is counted
    frac_value = (714_435_000 * 110) // 1_000_000_000  # exact value from nanos (78 ticks)
    assert m.gross_exposure_ticks == 135 * 110 + frac_value
    assert m.net_exposure_ticks == m.gross_exposure_ticks
