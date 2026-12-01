"""btc-race-24h-20261201-1800: two-tier dip-buying bot for CBBTC/USDC.

Idea
----
Bitcoin's 1-minute price mean-reverts in small wiggles around its recent
average, but a round trip costs roughly 15 bps (4 bps fee + 2 bps slippage
each way, plus a little pool impact).  A tight band that sells as soon as
the price crosses its short average therefore pays the whole edge back in
costs.  This bot instead buys only a real dip and sells only at a real
profit, so every completed round trip clears its costs with room to spare:

  * Tier "snap": 10-bar SMA, buy 20 bps below it, sell 35 bps above the
    lot's own entry price.
  * Tier "drift": 30-bar SMA, buy 35 bps below it, sell 55 bps above the
    lot's own entry price.

Each tier trades 100 USDC lots out of a 500 USDC virtual budget, at most
5 lots at once, and spaces new lots at least half its buy dip below the
previous lot's entry price, so a grinding downtrend averages in slowly
instead of spending the budget at once.  A 150 bps stop-loss on each lot
caps the damage if a dip turns into a rout; it never fired on the dev
window, where the bot's worst peak-to-trough drawdown was under 1%.

Mechanics
---------
Orders decided on bar k fill at bar k+1's open, so the bot keeps a ledger
of lots (quantity + entry close) per tier and reconciles it from the fills
each batch reports: a buy fill adds a lot, a rejected buy refunds the
tier's budget, a sell fill returns its proceeds to the budget, a rejected
sell puts its lot back.  Sells are decided before buys, at most one order
per tier per bar, and buys are gated on cash actually on hand.  A sell
below the harness's 1 USDC minimum notional is skipped unless it empties
the whole position.

All arithmetic is exact integers on raw price units (price_scale 5, quote
in micro-USDC).  No clock, no environment, no randomness: the bot is
fully deterministic.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

BPS = 10_000
LOT = 100_000_000            # 100 USDC, in micro-USDC
BUDGET = 500_000_000         # 500 USDC per tier, in micro-USDC
MAX_LOTS = 5
STOP_BPS = 150               # stop-loss, bps below a lot's entry price
MIN_SELL_MICRO = 1_000_000   # 1 USDC minimum sell value
MAX_SLIPPAGE_BPS = 300

# (sma_bars, buy dip bps, spacing bps, profit-target bps)
TIERS = (
    (10, 20, 10, 35),        # snap: quick dips off the 10-bar average
    (30, 35, 18, 55),        # drift: deeper dips off the 30-bar average
)


class Tier:
    """One dip-buying tier: its lots, virtual budget and in-flight orders."""

    __slots__ = ("sma_bars", "dip", "spacing", "target", "budget",
                 "lots", "pending", "last_buy_px")

    def __init__(self, sma_bars, dip, spacing, target):
        self.sma_bars = sma_bars
        self.dip = dip
        self.spacing = spacing
        self.target = target
        self.budget = BUDGET
        # Lots oldest first; each is [qty, entry_close].
        self.lots = []
        # client_id -> ("buy", entry_px) or ("sell", qty, entry_px, index)
        self.pending = {}
        # Entry price of a buy sent but not yet filled, else None.
        self.last_buy_px = None

    def sma_below(self, closes, px):
        """True when px sits at least `dip` bps below the tier's SMA."""
        n = self.sma_bars
        if len(closes) < n:
            return False
        return px * BPS * n < sum(closes[-n:]) * (BPS - self.dip)

    def spaced_below(self, px):
        """True when px sits at least `spacing` bps below the last buy."""
        ref = self.last_buy_px
        if ref is None and self.lots:
            ref = self.lots[-1][1]
        if ref is None:
            return True
        return px * BPS <= ref * (BPS - self.spacing)

    def buys_open(self):
        """Lots held plus buys in flight."""
        return len(self.lots) + sum(1 for r in self.pending.values() if r[0] == "buy")


class Bot:
    """Owns the price history, the tiers and the position ledger."""

    def __init__(self):
        self.symbol = None
        self.closes = []
        self.tiers = [Tier(*spec) for spec in TIERS]
        # Filled quantity minus quantity of sells sent but not yet filled.
        self.held_qty = 0

    def on_hello(self, state):
        self.symbol = state.hello["symbols"][0]["symbol"]

    def reconcile(self, batch):
        """Fold this batch's fills into the tiers' ledgers and budgets."""
        for fill in batch.get("fills", []):
            cid = fill.get("client_id")
            if cid is None:
                continue
            for tier in self.tiers:
                rec = tier.pending.pop(cid, None)
                if rec is None:
                    continue
                if rec[0] == "buy":
                    if fill.get("status") == "filled":
                        qty = int(fill.get("qty", 0))
                        if qty > 0:
                            tier.lots.append([qty, rec[1]])
                            self.held_qty += qty
                        else:
                            tier.budget += LOT
                    else:
                        tier.budget += LOT
                    if not any(r[0] == "buy" for r in tier.pending.values()):
                        tier.last_buy_px = None
                else:
                    _, qty, cost, index = rec
                    if fill.get("status") == "filled":
                        proceeds = int(fill.get("notional_quote_units", 0))
                        if proceeds > 0:
                            tier.budget += proceeds
                    else:
                        tier.lots.insert(index, [qty, cost])
                        self.held_qty += qty
                break

    def tier_order(self, state, tier, px, cash_left):
        """One tier's order for this bar, or None.  Sells before buys."""
        for index, (qty, cost) in enumerate(tier.lots):
            take_profit = px * BPS >= cost * (BPS + tier.target)
            stopped_out = px * BPS <= cost * (BPS - STOP_BPS)
            if take_profit or stopped_out:
                if (state.value(self.symbol, qty) < MIN_SELL_MICRO
                        and qty < self.held_qty):
                    # Below the minimum sell value and not the whole
                    # position: leave the lot held.
                    return None
                sell_qty = qty if qty <= self.held_qty else self.held_qty
                if sell_qty <= 0:
                    return None
                cid = state.client_id()
                tier.lots.pop(index)
                tier.pending[cid] = ("sell", sell_qty, cost, index)
                self.held_qty -= sell_qty
                return {"side": "sell", "symbol": self.symbol, "qty": sell_qty,
                        "max_slippage_bps": MAX_SLIPPAGE_BPS,
                        "client_id": cid}
        if (tier.buys_open() < MAX_LOTS and tier.budget >= LOT
                and cash_left >= LOT and tier.sma_below(self.closes, px)
                and tier.spaced_below(px)):
            cid = state.client_id()
            tier.budget -= LOT
            tier.last_buy_px = px
            tier.pending[cid] = ("buy", px)
            return {"side": "buy", "symbol": self.symbol,
                    "notional_quote_units": LOT,
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                    "client_id": cid}
        return None

    def on_batch(self, state, batch):
        # Validate this batch's bar before trusting it: every price field
        # must be present and positive.  A malformed bar is skipped (it
        # never enters the SMA history and never produces an order), but
        # its fills are still reconciled so earlier orders settle.
        bar = next((b for b in batch.get("bars", [])
                    if b.get("symbol") == self.symbol), None)
        if bar is None:
            self.reconcile(batch)
            return []
        try:
            px = int(bar["c"])
            o_px, h_px, l_px = int(bar["o"]), int(bar["h"]), int(bar["l"])
        except (KeyError, TypeError, ValueError):
            self.reconcile(batch)
            return []
        if px <= 0 or o_px <= 0 or h_px <= 0 or l_px <= 0:
            self.reconcile(batch)
            return []
        self.closes.append(px)
        if state.warming_up:
            # Warm-up bars build SMA history but never trade.
            return []
        self.reconcile(batch)
        orders = []
        cash_left = state.cash
        for tier in self.tiers:
            order = self.tier_order(state, tier, px, cash_left)
            if order is not None:
                orders.append(order)
                if order["side"] == "buy":
                    cash_left -= LOT
        return orders


BOT = Bot()


def on_hello(state):
    BOT.on_hello(state)


def on_batch(state, batch):
    return BOT.on_batch(state, batch)


makefun_bars.run(on_batch, on_hello=on_hello)
