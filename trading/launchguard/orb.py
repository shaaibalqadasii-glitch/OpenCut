"""ORB: five dimensions of holder risk -> one 0..100 score (higher = safer)."""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from . import mathx, shield
from .mathx import lerp_score
from .models import ScoreReport, TokenSnapshot
from .scanner import Analysis

WEIGHTS = {"concentration": 0.20, "clusters": 0.20, "sell_impact": 0.25,
           "developer": 0.20, "early_buyers": 0.15}


@dataclass
class OrbConfig:
    pass_score: float = 85.0
    min_dimension: float = 60.0     # every dimension must clear this to pass
    min_coverage: float = 0.6
    critical_cap: float = 49.0      # a critical flag caps the total score
    shield: shield.ShieldConfig = field(default_factory=shield.ShieldConfig)


def reserves_for(s: TokenSnapshot) -> tuple:
    """Token-side pool reserves and how they were obtained."""
    if s.liquidity_usd and s.price_usd > 0:
        return mathx.token_reserves(s.liquidity_usd, s.price_usd), "reported_liquidity"
    if s.price_sol > 0:
        return mathx.bonding_curve_reserves(s.price_sol), "bonding_curve_model"
    return 0.0, "unknown"


def score(s: TokenSnapshot, a: Analysis, clusters: list, cfg: OrbConfig = OrbConfig()) -> ScoreReport:
    flags, crit = [], []
    top = a.ranked(20)
    top10 = sum(h.pct_supply for h in top[:10])
    max_holder = top[0].pct_supply if top else 0.0
    shares = [h.pct_supply / 100 for h in a.holders.values() if h.balance > 0]

    # 1. concentration
    d1 = 0.6 * lerp_score(top10, 15, 50) + 0.4 * lerp_score(max_holder, 3, 15)

    # 2. clusters
    big = clusters[0].pct_supply if clusters else 0.0
    clustered = sum(c.pct_supply for c in clusters)
    d2 = 0.65 * lerp_score(big, 5, 25) + 0.35 * lerp_score(clustered, 10, 40)
    if big > 30:
        crit.append(f"cluster_controls:{big:.1f}%")

    # 3. sell impact of the largest operator (cluster or single wallet)
    reserves, r_src = reserves_for(s)
    block_pct = max(big, max_holder)
    block_tokens = a.supply * block_pct / 100
    decline = mathx.decline_from_sale(reserves, block_tokens) if reserves else 1.0
    q50 = mathx.q_critical(reserves, 0.5) if reserves else 0.0
    d3 = lerp_score(decline, 0.10, 0.50)
    if decline > 0.60:
        crit.append(f"one_operator_can_dump:-{decline:.0%}")

    # 4. developer
    dev = a.dev
    dev_flags = shield.dev_gate(dev, a.launch_slot_pct, cfg.shield)
    if dev.wallet is None:
        d4 = 40.0
        flags.append("dev_unknown")
    else:
        d4 = 0.5 * lerp_score(dev.current_pct or 0, 2, 10) + 0.5 * lerp_score(dev.launch_buy_pct or 0, 3, 15)
        h = a.holders.get(dev.wallet)
        if h and h.sent > 0.2 * max(h.bought + h.received, 1e-9):
            d4 -= 25
            flags.append("dev_moved_tokens_to_other_wallets")
        if (dev.current_pct or 0) > 15:
            crit.append(f"dev_holds:{dev.current_pct:.1f}%")
    d4 = max(0.0, d4 - 20 * len(dev_flags))
    flags.extend(dev_flags)

    # 5. early buyers: overhang still held by the first 20, and launch bundling
    first20 = [a.holders[w] for w in a.first_buyers[:20]]
    overhang = sum(h.pct_supply for h in first20)
    d5 = 0.6 * lerp_score(overhang, 10, 35) + 0.4 * lerp_score(a.bundle_pct, 5, 25)
    if a.bundle_pct > 35:
        crit.append(f"bundled_launch:{a.bundle_pct:.1f}%")
    if not a.first_buyers:
        d5 = 40.0
        flags.append("first_buyers_unobserved")

    # Unobserved is not the same as safe: pull each dimension toward a neutral 50
    # in proportion to how much of its evidence was actually seen.
    def known(v, conf):
        return conf * v + (1.0 - conf) * 50.0
    d1, d2, d3 = known(d1, a.holders_known), known(d2, a.holders_known), known(d3, a.holders_known)
    d4, d5 = known(d4, a.launch_seen), known(d5, a.launch_seen)
    dims = {"concentration": d1, "clusters": d2, "sell_impact": d3, "developer": d4, "early_buyers": d5}
    dims = {k: round(max(0.0, min(100.0, v)), 1) for k, v in dims.items()}
    total = sum(dims[k] * w for k, w in WEIGHTS.items())
    if crit:
        total = min(total, cfg.critical_cap)
    if a.coverage < cfg.min_coverage:
        flags.append(f"low_coverage:{a.coverage:.0%}")
    passed = (total >= cfg.pass_score and not crit and a.coverage >= cfg.min_coverage
              and min(dims.values()) >= cfg.min_dimension and not dev_flags)
    metrics = {
        "top10_pct": round(top10, 2), "max_holder_pct": round(max_holder, 2),
        "hhi": round(mathx.hhi(shares), 4), "gini": round(mathx.gini([h.balance for h in a.holders.values()]), 3),
        "largest_cluster_pct": round(big, 2), "clustered_pct": round(clustered, 2), "n_clusters": len(clusters),
        "reserves_tokens": round(reserves), "reserves_source": r_src,
        "q_critical_50_tokens": round(q50), "q_critical_50_pct_supply": round(100 * q50 / a.supply, 2),
        "block_dump_decline": round(decline, 4),
        "dev_wallet": dev.wallet, "dev_current_pct": dev.current_pct, "dev_launch_buy_pct": dev.launch_buy_pct,
        "launch_slot_pct": round(a.launch_slot_pct, 2), "bundle_pct": round(a.bundle_pct, 2),
        "first20_overhang_pct": round(overhang, 2), "holders_seen": len(shares),
        "txs_analyzed": len({m.sig for m in a.moves}),
    }
    return ScoreReport(mint=s.mint, symbol=s.symbol, score=round(total, 1), passed=passed, dimensions=dims,
                       flags=crit + flags, coverage=round(a.coverage, 3), metrics=metrics, ts=time.time())
