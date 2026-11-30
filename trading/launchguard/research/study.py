"""From tape to verdict: features at fixed decision points, simulated trades
with exact curve execution, and an out-of-sample test.

Protocol (fixed before looking at any data):
  * One token, at most one trade. Decision points are token ages
    DECISION_AGES (chosen from how long tokens stay active - 95% are
    silent by two minutes - before any outcome was looked at); a point
    exists only if the token traded in the last ALIVE_S seconds and its
    tape is gap-free until the trade must be over.
  * Execution: buy STAKE lamports LATENCY_S after the decision at the curve
    state then, pay the event's fee and TX_COST per side, sell back into
    the curve with our own price impact. Exits: stop, target, time stop or
    silence, each filled at the state after the *next* trade.
  * Tokens are ordered by birth; first 60% train, next 20% validation, last
    20% test. The model is fitted on train, its threshold chosen on
    validation, and test is evaluated once. An edge is claimed only when the
    95% bootstrap interval of the mean net return on test is above zero
    with at least MIN_TEST_TRADES trades.
Known simplification: our own buy does not alter the later tape."""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, asdict

from .tape import INITIAL_VTOK, TOTAL_SUPPLY, gaps, load_tokens

DECISION_AGES = (15, 45, 120)
ALIVE_S = 20
FEATURES = ("age", "vsol", "n_trades", "n_buyers", "uniq_ratio", "sell_ratio", "flow30", "trades30", "ret30",
            "drawdown", "dev_pct", "dev_sold", "top1_pct", "top5_pct", "hhi", "slot0_pct", "dump_impact",
            "avg_buy", "creator_prior")
MIN_TEST_TRADES = 30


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
        return self.latency_s + self.time_stop_s + self.silence_s


def buy_tokens(vsol: int, vtok: int, sol_in: float) -> float:
    return vtok - vsol * vtok / (vsol + sol_in)


def sell_sol(vsol: int, vtok: int, tok_in: float) -> float:
    return vsol - vsol * vtok / (vtok + tok_in)


def features_at(trades, i: int, creator_prior: int) -> dict:
    """Features from trades[0..i] (inclusive); nothing after i is touched."""
    t = trades[i]
    now, born = t["ts"], trades[0]["ts"]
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
    return {
        "age": now - born, "vsol": t["vsol"] / 1e9, "n_trades": i + 1, "n_buyers": len(bal),
        "uniq_ratio": len(bal) / max(1, n_buys), "sell_ratio": sell_s / max(1, buy_sol),
        "flow30": flow30 / 1e9, "trades30": trades30, "ret30": (price / p30 - 1) if p30 else 0.0,
        "drawdown": 1 - price / peak, "dev_pct": max(0, bal.get(creator, 0)) / TOTAL_SUPPLY, "dev_sold": dev_sold,
        "top1_pct": top1 / TOTAL_SUPPLY, "top5_pct": sum(held[:5]) / TOTAL_SUPPLY,
        "hhi": sum((v / circ) ** 2 for v in held), "slot0_pct": slot0 / TOTAL_SUPPLY,
        "dump_impact": 1 - (t["vtok"] / (t["vtok"] + top1)) ** 2, "avg_buy": buy_sol / max(1, n_buys) / 1e9,
        "creator_prior": min(creator_prior, 5),
    }


def simulate(trades, i: int, cfg: SimConfig):
    """Paper trade decided at trades[i]. Returns dict(ret, reason, hold_s) - ret is net on money put in."""
    t0 = trades[i]["ts"] + cfg.latency_s
    j = i
    while j + 1 < len(trades) and trades[j + 1]["ts"] <= t0:
        j += 1
    e = trades[j]
    if e["rtok"] == 0:
        return None                                     # curve already complete
    fee = e["fee_bps"] / 1e4
    tokens = buy_tokens(e["vsol"], e["vtok"], cfg.stake / (1 + fee))
    cost = cfg.stake + cfg.tx_cost

    def value(r) -> float:
        return sell_sol(r["vsol"], r["vtok"], tokens) * (1 - r["fee_bps"] / 1e4) - cfg.tx_cost

    def done(k: int, reason: str, fill_next: bool):
        r = trades[k + 1] if fill_next and k + 1 < len(trades) and trades[k + 1]["ts"] - trades[k]["ts"] <= cfg.silence_s else trades[k]
        return {"ret": value(r) / cost - 1, "reason": reason, "hold_s": max(0, r["ts"] - t0)}

    k = j
    while True:
        r = trades[k]
        ret = value(r) / cost - 1
        if k > j:
            if r["rtok"] == 0:
                return done(k, "graduated", False)
            if ret <= cfg.stop:
                return done(k, "stop", True)
            if ret >= cfg.target:
                return done(k, "target", True)
        nxt = trades[k + 1]["ts"] if k + 1 < len(trades) else None
        if nxt is None or nxt - max(r["ts"], t0) > cfg.silence_s:
            return done(k, "silence", False)
        if nxt - t0 > cfg.time_stop_s:
            return done(k, "time", False)
        k += 1


def build_dataset(db, cfg: SimConfig | None = None) -> list:
    """One row per (token, decision age): features, simulated outcome, birth time."""
    cfg = cfg or SimConfig()
    holes = gaps(db, min_gap=5.0)    # a shorter hole that swallowed a trade breaks the token's chain anyway
    tape_end = holes[-1][0] if holes else 0.0
    tokens = sorted(load_tokens(db, min_trades=3), key=lambda x: x[1][0]["ts"])
    prior, rows = {}, []
    for mint, trades in tokens:
        creator = trades[0]["creator"]
        seen_before = prior.get(creator, 0)
        prior[creator] = seen_before + 1
        born = trades[0]["ts"]
        for age in DECISION_AGES:
            i = None
            for k, r in enumerate(trades):
                if r["ts"] - born <= age:
                    i = k
                else:
                    break
            if i is None or i < 2 or (born + age) - trades[i]["ts"] > ALIVE_S or trades[i]["rtok"] == 0:
                continue
            start, end = born, born + age + cfg.horizon
            if end > tape_end or any(a < end and b > start for a, b in holes[1:-1]):
                continue                                 # outcome not fully observed
            sim = simulate(trades, i, cfg)
            if sim is None:
                continue
            f = features_at(trades, i, seen_before)
            f["age"] = age
            rows.append({"mint": mint.hex(), "born": born, "age": age, "x": f, **sim})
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
    rets = [t["ret"] for t in trades]
    n = len(rets)
    if n == 0:
        return {"n": 0}
    mean = sum(rets) / n
    rng = random.Random(seed)
    boots = sorted(sum(rng.choice(rets) for _ in range(n)) / n for _ in range(n_boot))
    wins = [r for r in rets if r > 0]
    losses = [-r for r in rets if r <= 0]
    reasons = {}
    for t in trades:
        reasons[t["reason"]] = reasons.get(t["reason"], 0) + 1
    return {"n": n, "mean_ret": round(mean, 4), "ci95": [round(boots[int(0.025 * n_boot)], 4), round(boots[int(0.975 * n_boot)], 4)],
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


def run_study(db, cfg: SimConfig | None = None) -> dict:
    cfg = cfg or SimConfig()
    rows = build_dataset(db, cfg)
    report = {"config": asdict(cfg), "decision_ages": DECISION_AGES, "rows": len(rows),
              "tokens": len({r["mint"] for r in rows})}
    if report["tokens"] < 100:
        report["verdict"] = "insufficient_data"
        report["note"] = "fewer than 100 fully observed tokens; keep collecting"
        return report
    tr, va, te = split(rows)
    everything = lambda r: 1.0
    report["baseline"] = {"train": summarize(policy(tr, everything, 0)), "valid": summarize(policy(va, everything, 0)),
                          "test": summarize(policy(te, everything, 0))}
    model = Logit().fit([r["x"] for r in tr], [1.0 if r["ret"] > 0 else 0.0 for r in tr])
    score = lambda r: model.prob(r["x"])
    va_scores = sorted(score(r) for r in va)
    best = None
    for q in (0.5, 0.7, 0.8, 0.9, 0.95):
        thr = va_scores[min(len(va_scores) - 1, int(q * len(va_scores)))]
        s = summarize(policy(va, score, thr))
        if s["n"] >= 15 and (best is None or s["mean_ret"] > best[2]["mean_ret"]):
            best = (q, thr, s)
    report["weights"] = dict(sorted(((n, round(w, 3)) for n, w in zip(model.names, model.w)), key=lambda kv: -abs(kv[1])))
    report["train_buckets"] = {n: buckets(tr, n) for n in ("vsol", "n_buyers", "top1_pct", "dev_pct", "slot0_pct", "sell_ratio", "flow30")}
    if best is None:
        report["verdict"] = "insufficient_data"
        report["note"] = "validation set too small to choose a threshold"
        return report
    q, thr, s_va = best
    s_te = summarize(policy(te, score, thr))
    report["selected"] = {"quantile": q, "threshold": round(thr, 4), "valid": s_va, "test": s_te}
    edge = s_te["n"] >= MIN_TEST_TRADES and s_te["ci95"][0] > 0
    report["verdict"] = "edge_supported" if edge else "no_edge_shown"
    report["model"] = model.to_dict()
    report["model"]["threshold"] = thr
    report["model"]["trained_until"] = max(r["born"] for r in rows)
    return report


def forward_test(db, model_dict: dict, cfg: SimConfig | None = None) -> dict:
    """Frozen model and threshold on tokens born after everything the study saw."""
    model = Logit.from_dict(model_dict)
    rows = [r for r in build_dataset(db, cfg) if r["born"] > model_dict["trained_until"]]
    taken = policy(rows, lambda r: model.prob(r["x"]), model_dict["threshold"])
    out = {"tokens_seen": len({r["mint"] for r in rows}), "baseline": summarize(policy(rows, lambda r: 1.0, 0)),
           "model": summarize(taken)}
    m = out["model"]
    out["verdict"] = ("edge_supported" if m.get("n", 0) >= MIN_TEST_TRADES and m["ci95"][0] > 0
                      else "insufficient_data" if m.get("n", 0) < MIN_TEST_TRADES else "no_edge_shown")
    return out
