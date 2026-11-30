"""Paper (demo) account: simulated fills against live prices. No real orders.

Sizing and exits are rule-based:
  * risk a fixed fraction of equity per trade; size = risk / stop distance
  * initial stop at a fixed loss; at +2R sell half and move the stop to breakeven
  * trail the rest from the peak; time stop for trades that go nowhere
Fills pay a venue fee and constant-product slippage against the pool reserves.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from . import mathx
from .models import TokenSnapshot
from .orb import reserves_for


@dataclass
class PaperConfig:
    start_cash: float = 10_000.0
    risk_per_trade: float = 0.01     # fraction of equity lost if the stop is hit
    stop_loss: float = 0.30          # 1R = 30% below entry
    partial_at_r: float = 2.0        # sell half at +2R
    trail: float = 0.35              # trailing stop from peak after the partial
    max_position_frac: float = 0.05  # never more than 5% of equity in one token
    max_pool_frac: float = 0.02      # never more than 2% of pool reserves
    max_open: int = 3               # 3 x 1% keeps total open risk under a 4-5% cap
    slippage_est: float = 0.03       # expected round-trip slippage, counted as part of the risk
    time_stop_min: float = 90.0
    fee: float = 0.0125              # venue + priority fee per side
    daily_loss_limit: float = 0.03   # stop opening trades after -3% on the day


class PaperAccount:
    def __init__(self, db, cfg: PaperConfig = PaperConfig()):
        self.db, self.cfg = db, cfg
        if not db.execute("SELECT 1 FROM account").fetchone():
            db.execute("INSERT INTO account VALUES(1,?,?,0,0,?)", (cfg.start_cash, cfg.start_cash, time.time()))
            db.commit()

    # ---- state
    def account(self):
        return dict(self.db.execute("SELECT * FROM account").fetchone())

    def positions(self):
        return [dict(r) for r in self.db.execute("SELECT * FROM positions")]

    def equity(self) -> float:
        return self.account()["cash"] + sum(p["qty"] * p["last_price"] for p in self.positions())

    def day_pnl_frac(self) -> float:
        since = time.time() - 86400
        r = self.db.execute("SELECT equity FROM equity WHERE ts>=? ORDER BY ts LIMIT 1", (since,)).fetchone()
        base = r["equity"] if r else self.account()["start_cash"]
        return self.equity() / base - 1.0

    # ---- fills
    def _fill_price(self, s: TokenSnapshot, qty: float, side: str) -> float:
        reserves, _ = reserves_for(s)
        if reserves <= 0:
            return s.price_usd
        if side == "sell":
            return s.price_usd * mathx.sale_proceeds_frac(reserves, qty)
        return s.price_usd * reserves / max(reserves - qty, reserves * 0.5)  # buying removes tokens

    def _record(self, s, side, qty, price, fee, pnl, reason):
        self.db.execute("INSERT INTO trades(ts,mint,symbol,side,qty,price,usd,fee,pnl,reason) VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (time.time(), s.mint, s.symbol, side, qty, price, qty * price, fee, pnl, reason))

    def open(self, s: TokenSnapshot, score: float) -> dict | None:
        c = self.cfg
        if s.price_usd <= 0 or len(self.positions()) >= c.max_open:
            return None
        if self.db.execute("SELECT 1 FROM positions WHERE mint=?", (s.mint,)).fetchone():
            return None
        if self.day_pnl_frac() <= -c.daily_loss_limit:
            return None
        eq = self.equity()
        # the loss at the stop includes fees on both sides, so size on stop distance + fees + expected slippage
        usd = min(eq * c.risk_per_trade / (c.stop_loss + 2 * c.fee + c.slippage_est), eq * c.max_position_frac, self.account()["cash"] * 0.95)
        reserves, _ = reserves_for(s)
        if reserves > 0:
            usd = min(usd, c.max_pool_frac * reserves * s.price_usd)
        if usd < 5:
            return None
        qty = usd / s.price_usd
        price = self._fill_price(s, qty, "buy")
        qty = usd / price
        fee = usd * c.fee
        self.db.execute("UPDATE account SET cash=cash-?, fees=fees+?", (usd + fee, fee))
        self.db.execute("INSERT INTO positions VALUES(?,?,?,?,?,?,?,?,?,0,?)",
                        (s.mint, s.symbol, qty, usd + fee, price, time.time(), price * (1 - c.stop_loss), price, s.price_usd, score))
        self._record(s, "buy", qty, price, fee, 0.0, f"alert score {score:.0f}")
        self.db.commit()
        return {"mint": s.mint, "symbol": s.symbol, "qty": qty, "price": price, "usd": usd}

    def _sell(self, p: dict, s: TokenSnapshot, frac: float, reason: str) -> float:
        qty = p["qty"] * frac
        price = self._fill_price(s, qty, "sell")
        gross = qty * price
        fee = gross * self.cfg.fee
        cost = p["cost_usd"] * frac
        pnl = gross - fee - cost
        self.db.execute("UPDATE account SET cash=cash+?, fees=fees+?, realized=realized+?", (gross - fee, fee, pnl))
        if frac >= 0.999:
            self.db.execute("DELETE FROM positions WHERE mint=?", (p["mint"],))
        else:
            self.db.execute("UPDATE positions SET qty=qty-?, cost_usd=cost_usd-? WHERE mint=?", (qty, cost, p["mint"]))
        self._record(s, "sell", qty, price, fee, pnl, reason)
        return pnl

    def sync(self, snaps: dict) -> list:
        """Mark open positions to live prices and apply exit rules."""
        c, events = self.cfg, []
        for p in self.positions():
            s = snaps.get(p["mint"])
            if s is None or s.price_usd <= 0:
                continue
            price, entry = s.price_usd, p["entry_price"]
            peak = max(p["peak_price"], price)
            self.db.execute("UPDATE positions SET last_price=?, peak_price=? WHERE mint=?", (price, peak, p["mint"]))
            r_mult = (price / entry - 1.0) / c.stop_loss
            age_min = (time.time() - p["entry_ts"]) / 60
            reason = None
            if price <= p["stop_price"]:
                reason = "stop"
            elif p["took_partial"] and price <= peak * (1 - c.trail):
                reason = "trailing_stop"
            elif not p["took_partial"] and age_min >= c.time_stop_min:  # never reached the partial target in time
                reason = "time_stop"
            if reason:
                pnl = self._sell(p, s, 1.0, reason)
                events.append({"symbol": p["symbol"], "event": reason, "pnl": round(pnl, 2), "r": round(r_mult, 2)})
            elif not p["took_partial"] and r_mult >= c.partial_at_r:
                pnl = self._sell(p, s, 0.5, f"partial_+{c.partial_at_r:g}R")
                self.db.execute("UPDATE positions SET took_partial=1, stop_price=? WHERE mint=?", (entry, p["mint"]))
                events.append({"symbol": p["symbol"], "event": "partial", "pnl": round(pnl, 2), "r": round(r_mult, 2)})
        self.db.execute("INSERT INTO equity VALUES(?,?,?,?)",
                        (time.time(), self.equity(), self.account()["cash"], len(self.positions())))
        self.db.commit()
        return events

    def summary(self) -> dict:
        a, pos = self.account(), self.positions()
        # a trade = all sell legs of one token that is no longer held
        open_mints = {p["mint"] for p in pos}
        sells = [dict(r) for r in self.db.execute("SELECT mint, sum(pnl) AS pnl FROM trades WHERE side='sell' GROUP BY mint")
                 if r["mint"] not in open_mints]
        wins = [t for t in sells if t["pnl"] > 0]
        eq = self.equity()
        return {"start_cash": a["start_cash"], "cash": round(a["cash"], 2), "equity": round(eq, 2),
                "return_pct": round(100 * (eq / a["start_cash"] - 1), 3), "realized": round(a["realized"], 2),
                "fees": round(a["fees"], 2), "open_positions": len(pos), "closed_trades": len(sells),
                "win_rate": round(len(wins) / len(sells), 3) if sells else None,
                "positions": [{"symbol": p["symbol"], "qty": round(p["qty"], 2), "entry": p["entry_price"],
                               "last": p["last_price"], "pnl_pct": round(100 * (p["last_price"] / p["entry_price"] - 1), 2),
                               "stop": p["stop_price"]} for p in pos]}
