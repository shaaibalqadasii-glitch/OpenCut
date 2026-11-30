"""From tape to verdict: features at fixed decision points, simulated trades
with exact curve execution, and an out-of-sample test.

Protocol (fixed before outcomes were read; revised once after an independent
audit, at a point where two outcome rows had been seen):
  * One token, at most one trade. Decision points are token ages
    DECISION_AGES (chosen from how long tokens stay active - 95% are
    silent by two minutes); a point exists only if the token traded in the
    last ALIVE_S seconds and no stream hole touches the period up to the
    latest possible exit.
  * Execution: buy STAKE lamports at the curve state LATENCY_S after the
    decision time, pay the event's fee and TX_COST per side. A stop or
    target seen at one trade is filled at the state LATENCY_S later, never
    in the trigger's own instant. Our tokens are valued against reserves
    that include our own buy.
  * Tokens are ordered by birth; first 60% train, next 20% validation, last
    20% test. The model is fitted on train, its threshold chosen on
    validation, and test is evaluated once; the fitted model is then frozen.
  * Intervals come from a block bootstrap over BLOCK_S buckets of birth
    time, because trades close in time share one market mood.
  * "edge_supported" needs MIN_TEST_TRADES trades over MIN_BLOCKS blocks
    with the 95% interval above zero. A frozen model is confirmed only by
    `forward_test`: its first FORWARD_TRADES trades on later tape, read once.
What the tape cannot show: failed or late transactions, other traders
reacting to our order, anything after the curve completes, tokens on
non-classic curves (about half of launches, excluded)."""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, asdict

from .tape import INITIAL_VSOL, INITIAL_VTOK, TOTAL_SUPPLY, first_buys, gaps, load_tokens

DECISION_AGES = (15, 45, 120)
ALIVE_S = 20
GAP_MARGIN_S = 3
BLOCK_S = 1800
MIN_TEST_TRADES = 100
MIN_BLOCKS = 6
FORWARD_TRADES = 100
FEATURES = (
    # holder structure and flow
    "age", "vsol", "n_trades", "n_buyers", "uniq_ratio", "sell_ratio", "flow30", "trades30", "ret30",
    "drawdown", "dev_pct", "dev_sold", "top1_pct", "top5_pct", "hhi", "slot0_pct", "dump_impact",
    "avg_buy", "creator_prior",
    # price action, from the books (see knowledge/hypotheses.md)
    "vwap_dev", "vwap_cross", "rel_vol", "pole", "pullback_frac", "secs_since_peak", "above_flag_high",
    "up_bar_frac", "nodip_run", "big_bar_retrace", "big_bar_late", "tightness",
)


@dataclass
class SimConfig:
    stake: int = 250_000_000        # 0.25 SOL
    latency_s: int = 2
    tx_cost: int = 300_000          # lamports per side (base + priority fee)
    stop: float = -0.25
    target: float = 0.50
    time_stop_s: int = 900
    silence_s: int = 180

    @property
    def horizon(self) -> int:
        return 2 * self.latency_s + self.time_stop_s + self.silence_s


def buy_tokens(vsol: float, vtok: float, sol_in: float) -> float:
    return vtok - vsol * vtok / (vsol + sol_in)


def sell_sol(vsol: float, vtok: float, tok_in: float) -> float:
    return vsol - vsol * vtok / (vtok + tok_in)


def bars(trades, i: int) -> list:
    """One bar per second that traded, from trades[0..i]: [sec, open, high, low, close, sol]."""
    out, close = [], INITIAL_VSOL / INITIAL_VTOK
    born = trades[0]["ts"]
    for r in trades[: i + 1]:
        price, sec = r["vsol"] / r["vtok"], r["ts"] - born
        if out and out[-1][0] == sec:
            b = out[-1]
            b[2], b[3], b[4], b[5] = max(b[2], price), min(b[3], price), price, b[5] + r["sol"]
        else:
            out.append([sec, close, max(close, price), min(close, price), price, r["sol"]])
        close = price
    return out


def price_action(trades, i: int, age: int) -> dict:
    """Book-derived features. `start` is the price after the launch block, so the creator's own buy is not the pole."""
    bs = bars(trades, i)
    price = bs[-1][4]
    slot0 = trades[0]["slot"]
    start = next((r["vsol"] / r["vtok"] for r in reversed(trades[: i + 1]) if r["slot"] == slot0), price)
    # VWAP over all trades, SOL-weighted (Aziz: above = buyers in control, far above = chasing)
    notional = sum(r["sol"] for r in trades[: i + 1])
    tokens = sum(r["tok"] for r in trades[: i + 1])
    vwap = notional / tokens if tokens else price
    cross, side = 0, 0
    for b in bs:
        s = 1 if b[4] > vwap else -1
        if side and s != side:
            cross += 1
        side = s
    # relative volume: last 10 s against the token's own rate after the launch block (degenerate at 15 s)
    later = [b for b in bs if b[0] > 0]
    span = max(1, age)
    recent = sum(b[5] for b in later if b[0] > age - 10)
    rel_vol = (recent / 10) / (sum(b[5] for b in later) / span) if later and age >= 45 else 1.0
    # pole and flag (Aziz bull flag; Brooks breakout pullback)
    k_peak = max(range(len(bs)), key=lambda k: bs[k][2])
    peak, peak_sec = bs[k_peak][2], bs[k_peak][0]
    pole = peak / start - 1
    pullback = (peak - price) / (peak - start) if peak > start else 0.0
    after = bs[k_peak + 1:]
    above_flag = 0
    if after:
        k_low = min(range(len(after)), key=lambda k: after[k][3])
        bounce_high = max((b[2] for b in after[k_low + 1: -1]), default=None)
        above_flag = 1 if bounce_high is not None and price > bounce_high else 0
    # pressure and urgency on bars (Brooks)
    up = sum(1 for b in bs if b[4] > b[1])
    run = 0
    for k in range(len(bs) - 1, 0, -1):
        if bs[k][3] >= bs[k - 1][4]:
            run += 1
        else:
            break
    # biggest up bar: follow-through or exhaustion (Brooks climax)
    k_big = max(range(len(bs)), key=lambda k: bs[k][4] - bs[k][1])
    big = bs[k_big][4] - bs[k_big][1]
    low_after = min((b[3] for b in bs[k_big + 1:]), default=bs[k_big][4])
    retrace = (bs[k_big][4] - low_after) / big if big > 0 else 0.0
    window = [b for b in bs if b[0] > age - (10 if age <= 45 else 30)]
    rng = (max(b[2] for b in window) - min(b[3] for b in window)) if window else 0.0
    return {
        "vwap_dev": price / vwap - 1, "vwap_cross": cross, "rel_vol": rel_vol, "pole": pole,
        "pullback_frac": max(0.0, min(3.0, pullback)), "secs_since_peak": age - peak_sec, "above_flag_high": above_flag,
        "up_bar_frac": up / len(bs), "nodip_run": run, "big_bar_retrace": max(0.0, min(3.0, retrace)),
        "big_bar_late": 1 if bs[k_big][0] > age * 2 / 3 else 0,
        "tightness": rng / (peak - start) if peak > start else 0.0,
    }


def features_at(trades, i: int, creator_prior: int, age: int | None = None) -> dict:
    """Features from trades[0..i] (inclusive); nothing after i is touched."""
    t = trades[i]
    now, born = t["ts"], trades[0]["ts"]
    age = (now - born) if age is None else age
    bal, buy_sol, sell_s, n_buys, slot0 = {}, 0, 0, 0, 0
    creator = trades[0]["creator"]
    dev_sold, peak, flow30, trades30, p30 = 0, 0.0, 0, 0, None
    for r in trades[: i + 1]:
        price = r["vsol"] / r["vtok"]
        peak = max(peak, price)
        if r["is_buy"]:
            bal[r["user"]] = bal.get(r["user"], 0) + r["tok"]
            buy_sol += r["sol"]
            n_buys += 1
            if r["slot"] == trades[0]["slot"]:
                slot0 += r["tok"]
        else:
            bal[r["user"]] = bal.get(r["user"], 0) - r["tok"]
            sell_s += r["sol"]
            if r["user"] == creator:
                dev_sold = 1
        if r["ts"] >= now - 30:
            flow30 += r["sol"] if r["is_buy"] else -r["sol"]
            trades30 += 1
        else:
            p30 = price
    held = sorted((v for v in bal.values() if v > 0), reverse=True)
    circ = max(1, INITIAL_VTOK - t["vtok"])
    price = t["vsol"] / t["vtok"]
    top1 = held[0] if held else 0
    f = {
        "age": age, "vsol": t["vsol"] / 1e9, "n_trades": i + 1, "n_buyers": len(bal),
        "uniq_ratio": len(bal) / max(1, n_buys), "sell_ratio": sell_s / max(1, buy_sol),
        "flow30": flow30 / 1e9, "trades30": trades30, "ret30": (price / p30 - 1) if p30 else 0.0,
        "drawdown": 1 - price / peak, "dev_pct": max(0, bal.get(creator, 0)) / TOTAL_SUPPLY, "dev_sold": dev_sold,
        "top1_pct": top1 / TOTAL_SUPPLY, "top5_pct": sum(held[:5]) / TOTAL_SUPPLY,
        "hhi": sum((v / circ) ** 2 for v in held), "slot0_pct": slot0 / TOTAL_SUPPLY,
        "dump_impact": 1 - (t["vtok"] / (t["vtok"] + top1)) ** 2, "avg_buy": buy_sol / max(1, n_buys) / 1e9,
        "creator_prior": min(creator_prior, 5),
    }
    f.update(price_action(trades, i, age))
    return f


def simulate(trades, i: int, cfg: SimConfig, decision_ts: int | None = None):
    """Paper trade decided at `decision_ts` (default: the time of trades[i]).

    Returns dict(ret, reason, hold_s); ret is net on money put in."""
    t0 = (trades[i]["ts"] if decision_ts is None else decision_ts) + cfg.latency_s

    def state_at(k: int, ts: int) -> int:
        """Index of the last trade at or before `ts`, not earlier than k."""
        while k + 1 < len(trades) and trades[k + 1]["ts"] <= ts:
            k += 1
        return k

    j = state_at(i, t0)
    e = trades[j]
    if e["rtok"] == 0:
        return None                                     # curve already complete
    s_in = cfg.stake / (1 + e["fee_bps"] / 1e4)
    tokens = buy_tokens(e["vsol"], e["vtok"], s_in)
    cost = cfg.stake + cfg.tx_cost

    def ret_at(r) -> float:
        vsol = r["vsol"] + s_in                         # the pool as it would be with our buy in it
        vtok = r["vsol"] * r["vtok"] / vsol
        return (sell_sol(vsol, vtok, tokens) * (1 - r["fee_bps"] / 1e4) - cfg.tx_cost) / cost - 1

    def done(k: int, reason: str, at: float) -> dict:
        return {"ret": ret_at(trades[k]), "reason": reason, "hold_s": max(0.0, at - t0)}

    k = j
    while True:
        r = trades[k]
        if k > j:
            if r["rtok"] == 0:
                return done(k, "graduated", r["ts"])
            ret = ret_at(r)
            if ret <= cfg.stop or ret >= cfg.target:
                fill_ts = r["ts"] + cfg.latency_s
                return done(state_at(k, fill_ts), "stop" if ret <= cfg.stop else "target", fill_ts)
        nxt = trades[k + 1]["ts"] if k + 1 < len(trades) else None
        clock = max(r["ts"], t0)
        if nxt is None or nxt - clock > cfg.silence_s:
            return done(k, "silence", clock + cfg.silence_s)
        if nxt - t0 > cfg.time_stop_s:
            return done(k, "time", t0 + cfg.time_stop_s)
        k += 1


def build_dataset(db, cfg: SimConfig | None = None, counts: dict | None = None) -> list:
    """One row per (token, decision age): features, simulated outcome, birth time."""
    cfg = cfg or SimConfig()
    counts = counts if counts is not None else {}
    holes = gaps(db, min_gap=1.0)
    tape_end = holes[-1][0] if holes else 0.0
    life = max(DECISION_AGES) + cfg.horizon
    launches = {}
    for ts, _mint, creator in first_buys(db):          # every launch seen, usable or not
        launches.setdefault(creator, []).append(ts)
    rows = []

    def bump(k):
        counts[k] = counts.get(k, 0) + 1

    for mint, trades in sorted(load_tokens(db, 3, life, counts), key=lambda x: x[1][0]["ts"]):
        born = trades[0]["ts"]
        prior = sum(1 for ts in launches.get(trades[0]["creator"], ()) if ts < born)
        for age in DECISION_AGES:
            i = None
            for k, r in enumerate(trades):
                if r["ts"] - born <= age:
                    i = k
                else:
                    break
            if i is None or i < 2 or (born + age) - trades[i]["ts"] > ALIVE_S or trades[i]["rtok"] == 0:
                bump("point_not_alive")
                continue
            start, end = born - GAP_MARGIN_S, born + age + cfg.horizon + GAP_MARGIN_S
            if end > tape_end:
                bump("point_not_finished")
                continue
            if any(a < end and b > start for a, b in holes[1:-1]):
                bump("point_in_stream_hole")
                continue
            sim = simulate(trades, i, cfg, born + age)
            if sim is None:
                continue
            bump("points")
            rows.append({"mint": mint.hex(), "born": born, "age": age, "x": features_at(trades, i, prior, age), **sim})
    return rows


# ---------------------------------------------------------------- model

def _transform(v: float) -> float:
    return math.log1p(v) if v >= 0 else -math.log1p(-v)


class Logit:
    """L2-regularised logistic regression on log-scaled, standardised features."""

    def __init__(self, names=FEATURES, l2: float = 1.0):
        self.names, self.l2 = tuple(names), l2
        self.mu, self.sd, self.w, self.b = [], [], [], 0.0

    def _z(self, x: dict) -> list:
        return [max(-4.0, min(4.0, (_transform(x[n]) - m) / s)) for n, m, s in zip(self.names, self.mu, self.sd)]

    def fit(self, xs, ys, iters: int = 400, lr: float = 0.3):
        n = len(xs)
        cols = [[_transform(x[k]) for x in xs] for k in self.names]
        self.mu = [sum(c) / n for c in cols]
        self.sd = [max(1e-9, math.sqrt(sum((v - m) ** 2 for v in c) / n)) for c, m in zip(cols, self.mu)]
        zs = [self._z(x) for x in xs]
        self.w, self.b = [0.0] * len(self.names), 0.0
        for _ in range(iters):
            gw, gb = [0.0] * len(self.w), 0.0
            for z, y in zip(zs, ys):
                d = _sigmoid(self.b + sum(w * v for w, v in zip(self.w, z))) - y
                gb += d
                for q, v in enumerate(z):
                    gw[q] += d * v
            self.b -= lr * gb / n
            self.w = [w - lr * (g / n + self.l2 * w / n) for w, g in zip(self.w, gw)]
        return self

    def prob(self, x: dict) -> float:
        return _sigmoid(self.b + sum(w * v for w, v in zip(self.w, self._z(x))))

    def to_dict(self) -> dict:
        return {"names": self.names, "mu": self.mu, "sd": self.sd, "w": self.w, "b": self.b, "l2": self.l2}

    @classmethod
    def from_dict(cls, d: dict) -> "Logit":
        m = cls(d["names"], d.get("l2", 1.0))
        m.mu, m.sd, m.w, m.b = d["mu"], d["sd"], d["w"], d["b"]
        return m


def _sigmoid(v: float) -> float:
    return 1 / (1 + math.exp(-max(-30.0, min(30.0, v))))


# ---------------------------------------------------------------- evaluation

def policy(rows, score, threshold: float) -> list:
    """First decision point per token whose score clears the threshold -> that row's outcome."""
    taken, done = [], set()
    for r in sorted(rows, key=lambda r: (r["born"], r["age"])):
        if r["mint"] not in done and score(r) >= threshold:
            done.add(r["mint"])
            taken.append(r)
    return taken


def summarize(trades, seed: int = 7, n_boot: int = 2000) -> dict:
    """Mean net return with a block-bootstrap interval (blocks = BLOCK_S of birth time)."""
    rets = [t["ret"] for t in trades]
    n = len(rets)
    if n == 0:
        return {"n": 0, "blocks": 0}
    mean = sum(rets) / n
    blocks = {}
    for t in trades:
        blocks.setdefault(int(t["born"] // BLOCK_S), []).append(t["ret"])
    groups = list(blocks.values())
    rng = random.Random(seed)
    boots = []
    for _ in range(n_boot):
        pick = [x for _ in groups for x in rng.choice(groups)]
        boots.append(sum(pick) / len(pick))
    boots.sort()
    wins = [r for r in rets if r > 0]
    losses = [-r for r in rets if r <= 0]
    reasons = {}
    for t in trades:
        reasons[t["reason"]] = reasons.get(t["reason"], 0) + 1
    return {"n": n, "blocks": len(groups), "mean_ret": round(mean, 4), "ci95": [round(boots[int(0.025 * n_boot)], 4), round(boots[int(0.975 * n_boot)], 4)],
            "win_rate": round(len(wins) / n, 3), "profit_factor": round(sum(wins) / sum(losses), 2) if sum(losses) else None,
            "median_ret": round(sorted(rets)[n // 2], 4), "exits": reasons}


def split(rows, train: float = 0.6, valid: float = 0.2):
    """Chronological split by token birth; a token never straddles two parts."""
    mints = []
    for r in sorted(rows, key=lambda r: r["born"]):
        if r["mint"] not in mints:
            mints.append(r["mint"])
    a, b = int(len(mints) * train), int(len(mints) * (train + valid))
    part = {m: (0 if k < a else 1 if k < b else 2) for k, m in enumerate(mints)}
    return tuple([r for r in rows if part[r["mint"]] == p] for p in range(3))


def buckets(rows, name: str, k: int = 4) -> list:
    """Mean outcome by quantile of one feature (read on train only)."""
    vals = sorted(rows, key=lambda r: r["x"][name])
    out = []
    for q in range(k):
        part = vals[len(vals) * q // k: len(vals) * (q + 1) // k]
        if part:
            out.append({"lo": round(part[0]["x"][name], 4), "hi": round(part[-1]["x"][name], 4), "n": len(part),
                        "mean_ret": round(sum(r["ret"] for r in part) / len(part), 4)})
    return out


def verdict_of(s: dict, need_trades: int = MIN_TEST_TRADES) -> str:
    if s.get("n", 0) == 0:
        return "insufficient_data"
    enough = s["n"] >= need_trades and s["blocks"] >= MIN_BLOCKS
    if s["ci95"][0] > 0:
        return "edge_supported" if enough else "positive_but_unconfirmed"
    return "no_edge_shown" if enough or s["ci95"][1] < 0 else "insufficient_data"


def run_study(db, cfg: SimConfig | None = None) -> dict:
    cfg = cfg or SimConfig()
    counts = {}
    rows = build_dataset(db, cfg, counts)
    report = {"config": asdict(cfg), "decision_ages": DECISION_AGES, "filters": counts, "rows": len(rows),
              "tokens": len({r["mint"] for r in rows})}
    if report["tokens"] < 150:
        report["verdict"] = "insufficient_data"
        report["note"] = "fewer than 150 fully observed tokens; keep collecting"
        return report
    tr, va, te = split(rows)
    everything = lambda r: 1.0
    report["baseline"] = {"train": summarize(policy(tr, everything, 0)), "valid": summarize(policy(va, everything, 0)),
                          "test": summarize(policy(te, everything, 0))}
    model = Logit().fit([r["x"] for r in tr], [1.0 if r["ret"] > 0 else 0.0 for r in tr])
    score = lambda r: model.prob(r["x"])
    va_scores = sorted(score(r) for r in va)
    best = None
    for q in (0.5, 0.7, 0.8, 0.9):
        thr = va_scores[min(len(va_scores) - 1, int(q * len(va_scores)))]
        s = summarize(policy(va, score, thr))
        if s["n"] >= 15 and (best is None or s["mean_ret"] > best[2]["mean_ret"]):
            best = (q, thr, s)
    report["weights"] = dict(sorted(((n, round(w, 3)) for n, w in zip(model.names, model.w)), key=lambda kv: -abs(kv[1])))
    report["train_buckets"] = {n: buckets(tr, n) for n in ("vsol", "n_buyers", "top1_pct", "dev_pct", "slot0_pct",
                                                           "flow30", "pole", "pullback_frac", "vwap_dev", "up_bar_frac")}
    if best is None:
        report["verdict"] = "insufficient_data"
        report["note"] = "validation set too small to choose a threshold"
        return report
    q, thr, s_va = best
    s_te = summarize(policy(te, score, thr))
    report["selected"] = {"quantile": q, "threshold": round(thr, 4), "thresholds_tried": 4, "valid": s_va, "test": s_te}
    report["verdict"] = verdict_of(s_te)
    report["model"] = model.to_dict()
    report["model"]["threshold"] = thr
    report["model"]["trained_until"] = max(r["born"] for r in rows)
    return report


def forward_test(db, model_dict: dict, cfg: SimConfig | None = None) -> dict:
    """Frozen model on tokens born after everything the study saw.

    Pre-registered: the verdict is read on the model's first FORWARD_TRADES
    trades only. Before that many exist nothing but the count is returned,
    so the result cannot be watched until it looks good."""
    model = Logit.from_dict(model_dict)
    rows = [r for r in build_dataset(db, cfg) if r["born"] > model_dict["trained_until"]]
    taken = policy(rows, lambda r: model.prob(r["x"]), model_dict["threshold"])
    if len(taken) < FORWARD_TRADES:
        return {"verdict": "pending", "model_trades_so_far": len(taken), "needed": FORWARD_TRADES,
                "tokens_seen": len({r["mint"] for r in rows})}
    taken = taken[:FORWARD_TRADES]
    cutoff = taken[-1]["born"]
    seen = [r for r in rows if r["born"] <= cutoff]
    m = summarize(taken)
    return {"tokens_seen": len({r["mint"] for r in seen}), "baseline": summarize(policy(seen, lambda r: 1.0, 0)),
            "model": m, "verdict": verdict_of(m, FORWARD_TRADES)}
