"""V12 M4 — theoretical-average campaign accounting.

Implements the campaign-management mathematics exactly as specified, from ACTUAL executed fills:

  Q  remaining position quantity (shares)
  A  ordinary weighted-average inventory cost
  R  cumulative realized net campaign P&L
  C  estimated remaining liquidation cost (consistent with the execution-cost model; 0 under zero-cost)
  B  theoretical campaign break-even:         B = A − (R − C)/Q
  Campaign P&L at liquidation price P:         R + Q(P − A) − C

Invariants enforced: realized P&L is accumulated on sells at average cost with no double counting; the
theoretical average is undefined when the campaign is closed (Q=0); liquidating the entire remaining Q
at B yields zero total campaign P&L under C=0; a full liquidation reconciles total realized to the
campaign P&L. Tester/core/tactical inventory is tracked for observation only and never rewarded
directly. A profit-funded position is explicitly NOT treated as risk-free.
"""
from __future__ import annotations


class Campaign:
    def __init__(self, symbol, liquidation_cost_rate=0.0):
        self.symbol = symbol
        self.cost_rate = float(liquidation_cost_rate)   # per-share fraction of price (0 under zero-cost)
        self.qty = 0.0            # Q
        self.avg = 0.0            # A (undefined when closed)
        self.realized = 0.0       # R
        self.fills = []           # actual executed fills (amount signed shares, price)
        self.additions = 0; self.reductions = 0
        self.add_notional = 0.0; self.reduce_notional = 0.0
        self.tester = 0.0         # first-entry inventory (observation)
        self.peak_total = 0.0; self.trough_total = 0.0   # campaign MFE/MAE in total-P&L terms
        self.closed = False
        self.closed_realized = None

    # ---- execution ingestion (actual fills only) ----
    def add_fill(self, amount, price):
        amount = float(amount); price = float(price)
        if amount == 0:
            return
        if self.closed:
            raise ValueError("campaign already closed; open a new campaign")
        self.fills.append((amount, price))
        if amount > 0:                      # buy — weighted-average cost update
            new_qty = self.qty + amount
            self.avg = (self.avg * self.qty + price * amount) / new_qty
            self.qty = new_qty
            self.additions += 1; self.add_notional += amount * price
            if self.tester == 0.0:
                self.tester = amount        # first entry designated tester
        else:                               # sell — realize at average cost, no double count
            if -amount > self.qty + 1e-9:
                raise ValueError("sell exceeds inventory (long-only invariant)")
            sell = min(-amount, self.qty)
            if sell <= 0:
                raise ValueError("non-positive sell")
            self.realized += (price - self.avg) * sell
            self.qty -= sell
            self.reductions += 1; self.reduce_notional += sell * price
            if self.qty <= 1e-12:
                self.qty = 0.0
        if self.qty == 0.0:
            self.closed = True
            self.closed_realized = self.realized
            self.avg = 0.0                  # undefined when closed

    # ---- accounting ----
    def remaining_liquidation_cost(self, price=None):
        """C — estimated cost to liquidate the remaining Q. Price-dependent under a realistic model."""
        if self.qty == 0.0:
            return 0.0
        p = self.avg if price is None else float(price)
        return self.qty * p * self.cost_rate

    def break_even(self, price=None):
        """B = A − (R − C)/Q. Undefined (None) when the campaign is closed."""
        if self.qty == 0.0:
            return None
        C = self.remaining_liquidation_cost(price)
        return self.avg - (self.realized - C) / self.qty

    def campaign_pnl(self, price):
        """Total campaign P&L if the remaining Q is liquidated at `price`: R + Q(P−A) − C."""
        price = float(price)
        if self.qty == 0.0:
            return self.realized
        C = self.remaining_liquidation_cost(price)
        return self.realized + self.qty * (price - self.avg) - C

    def unrealized(self, price):
        return 0.0 if self.qty == 0.0 else self.qty * (float(price) - self.avg)

    def mark(self, price):
        """Update campaign MFE/MAE from a mark (total P&L = realized + unrealized)."""
        total = self.campaign_pnl(price)
        self.peak_total = max(self.peak_total, total)
        self.trough_total = min(self.trough_total, total)
        return total

    # ---- observation features (for RL; never a direct reward) ----
    def observation(self, price, equity=None):
        B = self.break_even(price)
        total = self.campaign_pnl(price)
        core = max(0.0, min(self.tester, self.qty))     # retained share of the tester entry
        tactical = max(0.0, self.qty - core)
        return dict(
            symbol=self.symbol, qty=self.qty, avg=self.avg if self.qty else None,
            theoretical_break_even=B, realized=self.realized, unrealized=self.unrealized(price),
            total_pnl=total, realized_per_remaining_share=(self.realized / self.qty) if self.qty else None,
            distance_from_break_even=((price - B) if B is not None else None),
            tester=self.tester, core=core, tactical=tactical,
            additions=self.additions, reductions=self.reductions,
            campaign_mfe=self.peak_total, campaign_mae=self.trough_total,
            profit_giveback=(self.peak_total - total),
            # a profit-funded position is NOT risk-free: downside to equity is qty*(price) exposure
            downside_exposure_value=self.qty * float(price),
            downside_exposure_frac_equity=((self.qty * float(price) / equity) if equity else None),
            closed=self.closed)
