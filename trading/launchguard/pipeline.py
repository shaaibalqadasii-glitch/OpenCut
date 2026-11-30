"""RADAR -> SHIELD -> SCANNER/GUARD -> CARTOGRAPHER -> ORB -> alert -> paper account."""
from __future__ import annotations

import time

from . import cartographer, orb, scanner, shield, store
from .connectors import dexscreener, solana_rpc, telegram
from .connectors.http import ConnectorError
from .models import ScoreReport, TokenSnapshot


class TooBusy(ConnectorError):
    """More transactions than the budget and no exact holder list: a scan could
    not reach usable coverage, so it is not attempted."""


def entry_ok(s: TokenSnapshot) -> list:
    """Price conditions for opening (empty = ok). Do not chase a vertical 5-minute
    move, do not buy into a slide, and require buyers to outnumber sellers."""
    r = []
    if s.change_m5_pct > 20:
        r.append(f"chasing:+{s.change_m5_pct:.0f}%/5m")
    if s.change_m5_pct < -12:
        r.append(f"falling:{s.change_m5_pct:.0f}%/5m")
    if s.buys_m5 < 5:
        r.append("no_recent_buying")
    elif s.sells_m5 > s.buys_m5:
        r.append("sellers_dominate_5m")
    if s.change_h1_pct <= 0:
        r.append("no_uptrend_1h")
    return r


def fetch_chain(mint: str, tx_budget: int = 120, funder_budget: int = 8, log=lambda *_: None,
                require_full: bool = False, tick=lambda: None) -> scanner.ChainData:
    """Pull what the scanner needs from RPC within a request budget: the launch
    window (oldest txs) first, then the most recent activity."""
    supply = solana_rpc.token_supply(mint)
    sigs, complete = solana_rpc.all_signatures(mint, max_pages=3)
    ok = [s for s in sigs if not s.get("err")]
    oldest_first = list(reversed(ok))
    top = solana_rpc.top_holder_balances(mint)
    if require_full and top is None and (len(ok) > tx_budget or not complete):
        raise TooBusy(f"{len(ok)}{'+' if not complete else ''} txs > budget {tx_budget}")
    half = tx_budget // 2
    pick = oldest_first if len(ok) <= tx_budget else oldest_first[:half] + oldest_first[-(tx_budget - half):]
    txs = []
    for i, s in enumerate(pick):
        if i % 20 == 19:
            tick()
        try:
            tx = solana_rpc.transaction(s["signature"])
        except ConnectorError as e:
            log(f"tx fetch failed: {e}")
            continue
        if tx:
            tx["_index"] = i
            txs.append(tx)
    data = scanner.ChainData(mint=mint, supply=supply, txs=txs, total_tx_count=len(ok), history_complete=complete,
                             top_balances=top)
    # funding sources of the biggest holders (for clustering)
    a = scanner.analyze(data)
    for h in a.ranked(funder_budget):
        tick()
        try:
            data.funders[h.wallet] = funder_of(h.wallet)
        except ConnectorError as e:
            log(f"funder lookup failed: {e}")
    return data


def funder_of(wallet: str) -> str | None:
    """Wallet that paid for this wallet's first transaction (None for old wallets)."""
    sigs = solana_rpc.signatures(wallet, 1000)
    if not sigs or len(sigs) >= 1000:
        return None
    tx = solana_rpc.transaction(sigs[-1]["signature"])
    if not tx:
        return None
    k0 = tx["transaction"]["message"]["accountKeys"][0]
    payer = k0["pubkey"] if isinstance(k0, dict) else k0
    return payer if payer != wallet else None


def score_token(snap: TokenSnapshot, data: scanner.ChainData, cfg: orb.OrbConfig = orb.OrbConfig(), kb=None) -> ScoreReport:
    a = scanner.analyze(data)
    cl = cartographer.clusters(a)
    report = orb.score(snap, a, cl, cfg)
    report.metrics["clusters"] = [{"id": c.id, "wallets": len(c.wallets), "pct": round(c.pct_supply, 2), "reasons": c.reasons} for c in cl[:5]]
    if kb is not None:
        report.playbook = kb.playbook_for(report)
    return report


def scan_mint(mint: str, tx_budget: int = 120, kb=None, log=print) -> ScoreReport:
    snap = dexscreener.snapshots([mint]).get(mint)
    if snap is None:
        raise ConnectorError(f"no market data for {mint}")
    return score_token(snap, fetch_chain(mint, tx_budget, log=log), kb=kb)


WATCH_MINUTES = 10.0   # a holder scan older than this is stale: do not enter on it


def sync_positions(account) -> list:
    held = [p["mint"] for p in account.positions()]
    return account.sync(dexscreener.snapshots(held)) if held else []


def cycle(db, account, *, max_scans: int = 2, tx_budget: int = 120, kb=None, allow_provisional: bool = False, stream=None,
          shield_cfg: shield.ShieldConfig = shield.ShieldConfig(), log=print) -> dict:
    """One radar cycle: discover, gate, scan the best new candidates, alert,
    open paper positions on passes, and sync open positions to live prices."""
    stats = {"discovered": 0, "new": 0, "gated_out": 0, "scanned": 0, "passed": 0, "opened": 0, "events": []}
    mints = dexscreener.latest_mints()
    if stream is not None:                      # launches seen at creation, followed up a few minutes later
        fresh_mints = stream.due()
        stats["stream_due"], stats["stream_tracked"] = len(fresh_mints), len(stream.tokens)
        mints = list(dict.fromkeys(fresh_mints + mints))
    stats["discovered"] = len(mints)
    held = [p["mint"] for p in account.positions()]
    snaps = dexscreener.snapshots(list(dict.fromkeys(mints + held)))

    candidates = []
    for m in mints:
        s = snaps.get(m)
        if s is None or store.status_of(db, m) in ("scanned", "busy"):
            if s is not None and stream is not None:
                stream.drop(m)
            continue
        if store.status_of(db, m) is None:
            stats["new"] += 1
        reasons = shield.market_gate(s, shield_cfg)
        if reasons:
            stats["gated_out"] += 1
            store.mark_seen(db, m, s.symbol, s.market_cap_usd, "rejected", reasons)
        else:
            candidates.append(s)
    # scan first what the budget can cover completely (fewest trades), then by volume
    candidates.sort(key=lambda s: (s.trades_h24 > 0.9 * tx_budget, -s.volume_h1_usd))
    events = []
    tick = lambda: events.extend(sync_positions(account))
    db.execute("CREATE TABLE IF NOT EXISTS watch(mint TEXT PRIMARY KEY, symbol TEXT, score REAL, ts REAL)")

    for s in candidates[:max_scans]:
        log(f"[scan] {s.symbol} mcap ${s.market_cap_usd:,.0f} age {s.age_min or 0:.0f}m")
        try:
            report = score_token(s, fetch_chain(s.mint, tx_budget, log=log, require_full=True, tick=tick), kb=kb)
        except TooBusy as e:
            stats["too_busy"] = stats.get("too_busy", 0) + 1
            store.mark_seen(db, s.mint, s.symbol, s.market_cap_usd, "busy", ["too_busy"])
            log(f"[scan] {s.symbol} skipped: {e}")
            continue
        except ConnectorError as e:
            log(f"[scan] {s.symbol} failed: {e}")
            continue
        stats["scanned"] += 1
        store.save_report(db, report)
        store.mark_seen(db, s.mint, s.symbol, s.market_cap_usd, "scanned", report.flags)
        log(f"[orb]  {s.symbol} score {report.score} passed={report.passed} cov={report.coverage:.0%} flags={report.flags}")
        # provisional = good score and no critical/developer flag, but holder data incomplete.
        # Only for exercising the paper account; never treat it as a real pass.
        soft = {"dev_unknown", "first_buyers_unobserved"}
        provisional = (allow_provisional and not report.passed and report.score >= orb.OrbConfig().pass_score
                       and all(f in soft or f.startswith("low_coverage") for f in report.flags))
        if report.passed or provisional:
            stats["passed" if report.passed else "provisional"] = stats.get("passed" if report.passed else "provisional", 0) + 1
            if report.passed:
                telegram.send(telegram.format_alert(report.to_dict()))
            db.execute("INSERT OR REPLACE INTO watch VALUES(?,?,?,?)", (s.mint, s.symbol, report.score, time.time()))
            db.commit()

    # qualified tokens wait on the watchlist until price conditions allow an entry
    db.execute("DELETE FROM watch WHERE ts<?", (time.time() - WATCH_MINUTES * 60,))
    rows = db.execute("SELECT mint, symbol, score FROM watch").fetchall()
    fresh = dexscreener.snapshots([r["mint"] for r in rows]) if rows else {}
    for r in rows:
        s = fresh.get(r["mint"])
        if s is None:
            continue
        why = entry_ok(s) or shield.market_gate(s, shield_cfg)
        if why:
            log(f"[wait] {r['symbol']} {why}")
            continue
        if account.open(s, r["score"]):
            stats["opened"] += 1
            log(f"[open] {r['symbol']} at ${s.price_usd:.3e}")
        db.execute("DELETE FROM watch WHERE mint=?", (r["mint"],))
    db.commit()
    stats["events"] = events + account.sync(snaps)
    stats["equity"] = round(account.equity(), 2)
    stats["ts"] = time.time()
    return stats
