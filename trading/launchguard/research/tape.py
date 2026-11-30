"""Complete pump.fun bonding-curve trade tape from the public Solana WebSocket.

`logsSubscribe` on the pump program delivers every transaction's logs; the
Anchor `TradeEvent` in them carries mint, trader, creator, amounts and the
curve's virtual reserves *after* the trade. That is every trade of every
token from its first buy, with exact reserves, at no cost and with no RPC
rate limit - the data the sampled-transaction scanner could not get.

The public endpoint drops connections often, so several run staggered and
their events are de-duplicated. Every connection's live span is recorded
(`sessions`); `gaps` are the moments none was live. A token is only studied
when it was seen from its first buy, its reserves chain without holes
(see `chain`) and it trades on the classic constant-product curve
(see `classic_curve`). Tokens quoted in something other than SOL carry no
SOL amounts in the event and are skipped at decode time."""
from __future__ import annotations

import asyncio
import base64
import json
import os
import sqlite3
import struct
import time

WS_URL = os.environ.get("SOLANA_WS_URL", "wss://api.mainnet-beta.solana.com")
PUMP_PROGRAM = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
TRADE_DISC = bytes.fromhex("bddb7fd34ee661ee")
INITIAL_VSOL = 30 * 10**9            # lamports
INITIAL_VTOK = 1_073_000_000 * 10**6  # raw token units (6 decimals)
TOTAL_SUPPLY = 1_000_000_000 * 10**6

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions(id INTEGER PRIMARY KEY, start REAL, end REAL);
CREATE TABLE IF NOT EXISTS trades(
  id INTEGER PRIMARY KEY, sid INT, slot INT, ts INT, mint BLOB, user BLOB, creator BLOB,
  is_buy INT, sol INT, tok INT, vsol INT, vtok INT, rtok INT, fee_bps INT);
CREATE INDEX IF NOT EXISTS trades_mint ON trades(mint, id);
"""


def default_path() -> str:
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.environ.get("LAUNCHGUARD_TAPE", os.path.join(here, "data", "tape.db"))


def connect(path: str | None = None) -> sqlite3.Connection:
    path = path or default_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    db = sqlite3.connect(path)
    db.executescript(SCHEMA)
    return db


def decode_trade(raw: bytes):
    """TradeEvent bytes -> dict, or None when it is not a usable trade."""
    if len(raw) < 217 or raw[:8] != TRADE_DISC:
        return None
    sol, tok = struct.unpack_from("<QQ", raw, 40)
    ts, vsol, vtok, _rsol, rtok = struct.unpack_from("<qQQQQ", raw, 89)
    fee_bps = struct.unpack_from("<Q", raw, 161)[0]
    creator_bps = struct.unpack_from("<Q", raw, 209)[0] if len(raw) >= 217 else 0
    if vsol == 0 or vtok == 0 or sol == 0 or tok == 0:
        return None
    if fee_bps > 1000 or creator_bps > 1000:      # layout drift guard
        fee_bps, creator_bps = 95, 30
    return {"mint": raw[8:40], "sol": sol, "tok": tok, "is_buy": int(raw[56] != 0), "user": raw[57:89],
            "ts": ts, "vsol": vsol, "vtok": vtok, "rtok": rtok, "creator": raw[177:209],
            "fee_bps": fee_bps + creator_bps}


def encode_trade(mint, user, creator, is_buy, sol, tok, ts, vsol, vtok, rtok=1, fee_bps=95, creator_bps=30) -> bytes:
    """Inverse of decode_trade (tests and fixtures)."""
    return (TRADE_DISC + mint + struct.pack("<QQ", sol, tok) + bytes([1 if is_buy else 0]) + user
            + struct.pack("<qQQQQ", ts, vsol, vtok, 0, rtok) + bytes(32) + struct.pack("<QQ", fee_bps, 0)
            + creator + struct.pack("<QQ", creator_bps, 0))


def events_from_logs(logs) -> list:
    out = []
    for line in logs:
        if line.startswith("Program data: "):
            try:
                ev = decode_trade(base64.b64decode(line[14:]))
            except Exception:
                ev = None
            if ev:
                out.append(ev)
    return out


def store(db, sid: int, slot: int, events) -> None:
    db.executemany(
        "INSERT INTO trades(sid,slot,ts,mint,user,creator,is_buy,sol,tok,vsol,vtok,rtok,fee_bps) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [(sid, slot, e["ts"], e["mint"], e["user"], e["creator"], e["is_buy"], e["sol"], e["tok"], e["vsol"],
          e["vtok"], e["rtok"], e["fee_bps"]) for e in events])


async def _feed(tag: int, delay: float, db, deadline: float, seen: dict, counts: dict, log) -> None:
    """One WebSocket connection. Several run staggered: the public endpoint
    drops every connection after 15-60 s, and a second one covers the hole."""
    import websockets
    await asyncio.sleep(delay)
    while time.time() < deadline:
        sid, first, last = None, None, None
        try:
            async with websockets.connect(WS_URL, max_size=None, ping_interval=20) as ws:
                await ws.send(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "logsSubscribe",
                                          "params": [{"mentions": [PUMP_PROGRAM]}, {"commitment": "confirmed"}]}))
                while time.time() < deadline:
                    msg = json.loads(await asyncio.wait_for(ws.recv(), 20))
                    res = msg.get("params", {}).get("result")
                    if not res:
                        continue
                    last = time.time()
                    if sid is None:
                        first = last
                        sid = db.execute("INSERT INTO sessions(start,end) VALUES(?,?)", (first, last)).lastrowid
                    if res["value"].get("err"):
                        continue
                    fresh = []
                    for e in events_from_logs(res["value"]["logs"]):
                        key = (e["mint"], e["user"], e["vsol"], e["vtok"], e["sol"])
                        if key not in seen:
                            seen[key] = None
                            fresh.append(e)
                    if fresh:
                        store(db, sid, res["context"]["slot"], fresh)
                        counts["trades"] += len(fresh)
                    if len(seen) > 400_000:
                        for k in list(seen)[:200_000]:
                            del seen[k]
                    if last - counts["commit"] > 2:
                        db.execute("UPDATE sessions SET end=? WHERE id=?", (last, sid))
                        db.commit()
                        counts["commit"] = last
        except Exception:
            counts["drops"] += 1
        finally:
            if sid is not None:
                db.execute("UPDATE sessions SET end=? WHERE id=?", (last, sid))
                db.commit()
        await asyncio.sleep(0.2)


async def _collect(db, deadline: float, feeds: int, log) -> None:
    seen, counts = {}, {"trades": 0, "drops": 0, "commit": time.time()}

    async def report():
        while time.time() < deadline:
            await asyncio.sleep(600)
            log(f"[tape] trades={counts['trades']} drops={counts['drops']}")

    rep = asyncio.ensure_future(report())
    await asyncio.gather(*[_feed(i, i * 7.0, db, deadline, seen, counts, log) for i in range(feeds)])
    rep.cancel()


def collect(minutes: float, path: str | None = None, feeds: int = 2, log=print) -> dict:
    db = connect(path)
    asyncio.run(_collect(db, time.time() + minutes * 60, feeds, log))
    return stats(db)


def gaps(db, min_gap: float = 1.0) -> list:
    """Intervals with no live connection: [(start, end)], including before/after the tape."""
    spans = sorted(db.execute("SELECT start, end FROM sessions WHERE end > start").fetchall())
    out, edge = [], None
    for a, b in spans:
        if edge is not None and a - edge > min_gap:
            out.append((edge, a))
        edge = b if edge is None else max(edge, b)
    if spans:
        out.insert(0, (0.0, spans[0][0]))
        out.append((edge, float("inf")))
    return out


def stats(db) -> dict:
    n, mints, t0, t1 = db.execute("SELECT COUNT(*), COUNT(DISTINCT mint), MIN(ts), MAX(ts) FROM trades").fetchone()
    g = gaps(db)
    inner = g[1:-1]
    span = (g[-1][0] - g[0][1]) if g else 0.0
    return {"trades": n, "tokens": mints, "hours": round(span / 3600, 2), "gaps": len(inner),
            "gap_seconds": round(sum(b - a for a, b in inner), 1), "first_ts": t0, "last_ts": t1}


def chain(rows, orphans: list | None = None):
    """Order one token's trades so the reserves chain; return (ordered, ok).

    A buy must satisfy vsol = prev + sol, a sell vsol = prev - sol.
    Two things are repaired: trades the stream delivered out of order
    within neighbouring slots, and orphans - a trade that the following
    trades ignore (they chain from the state before it). The stream
    delivers some of those; the reserves that later trades report are the
    record of what really happened, so the orphan is dropped (and appended
    to `orphans`). `ok` is False when a trade cannot be linked either way -
    a hole in the tape. An orphan that is a token's very last trade cannot
    be told apart from a real one."""
    if not rows:
        return [], False
    out, ok = [], True
    pending = list(rows)
    while pending:
        window = [r for r in pending if r["slot"] <= pending[0]["slot"] + 1][:12]
        pick = None
        if out:
            for back in range(0, min(3, len(out) - 1) + 1):
                prev = out[-1 - back]["vsol"]
                for r in window:
                    before = r["vsol"] - r["sol"] if r["is_buy"] else r["vsol"] + r["sol"]
                    if abs(before - prev) <= 2:
                        pick = r
                        break
                if pick is not None:
                    for _ in range(back):
                        dropped = out.pop()
                        if orphans is not None:
                            orphans.append(dropped)
                    break
            if pick is None:
                ok = False
        if pick is None:
            pick = pending[0]
        pending.remove(pick)
        out.append(pick)
    return out, ok


def classic_curve(rows) -> bool:
    """True when vsol * vtok stays at the launch constant for every trade.

    About half of new tokens fail this: their virtual SOL reserve is moved
    between trades by something other than trades, so price changes with no
    token flow. Their execution cannot be simulated from the tape; they are
    left out rather than guessed at."""
    k0 = INITIAL_VSOL * INITIAL_VTOK
    return all(abs(r["vsol"] * r["vtok"] - k0) <= k0 * 1e-6 for r in rows)


def born_in_view(first) -> bool:
    """True when the first trade we hold is the token's first buy off the initial curve."""
    return bool(first["is_buy"]) and abs(first["vsol"] - first["sol"] - INITIAL_VSOL) <= 2


def first_buys(db) -> list:
    """(ts, mint, creator) of every token whose first recorded trade is its first buy, oldest first."""
    cur = db.execute("SELECT ts, mint, creator, is_buy, sol, vsol FROM trades WHERE id IN (SELECT MIN(id) FROM trades GROUP BY mint) ORDER BY ts")
    return [(ts, mint, creator) for ts, mint, creator, is_buy, sol, vsol in cur
            if born_in_view({"is_buy": is_buy, "sol": sol, "vsol": vsol})]


def load_tokens(db, min_trades: int = 1, max_life: float | None = None, counts: dict | None = None):
    """Yield (mint, trades) for tokens seen from their first buy with unbroken reserves.

    With `max_life`, only trades in the first `max_life` seconds are read, so
    whether a token is kept cannot depend on what happened after the period
    a study looks at. `counts` collects how many tokens each filter drops."""
    counts = counts if counts is not None else {}
    cur = db.execute("SELECT mint,sid,slot,ts,user,creator,is_buy,sol,tok,vsol,vtok,rtok,fee_bps,id FROM trades ORDER BY mint, id")
    keys = ("mint", "sid", "slot", "ts", "user", "creator", "is_buy", "sol", "tok", "vsol", "vtok", "rtok", "fee_bps", "id")
    batch, mint = [], None

    def bump(k):
        counts[k] = counts.get(k, 0) + 1

    def finish():
        rows = batch
        bump("tokens_seen")
        if not born_in_view(rows[0]):
            return bump("first_buy_not_seen")
        if max_life is not None:
            rows = [r for r in rows if r["ts"] <= rows[0]["ts"] + max_life]
        if len(rows) < min_trades:
            return bump("too_few_trades")
        if not classic_curve(rows):
            return bump("non_classic_curve")
        ordered, ok = chain(rows)
        if not ok:
            return bump("chain_broken")
        bump("usable")
        return ordered[0]["mint"], ordered

    for row in cur:
        r = dict(zip(keys, row))
        if r["mint"] != mint and batch:
            res = finish()
            if res:
                yield res
            batch = []
        mint = r["mint"]
        batch.append(r)
    if batch:
        res = finish()
        if res:
            yield res
