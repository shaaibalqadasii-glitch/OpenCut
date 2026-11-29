"""On-chain math: balance reconstruction, critical liquidity, concentration.

Formulas follow the constant-product (x*y=k) model.
"""
from __future__ import annotations

import math
from collections import defaultdict

from .models import WSOL_MINT, Movement

LAMPORTS = 1e9
# pump.fun bonding curve starting virtual reserves (approximation used only when
# a venue reports no liquidity figure).
PUMP_VIRTUAL_SOL = 30.0
PUMP_VIRTUAL_TOKENS = 1_073_000_000.0
DUST_SOL = 0.00021  # fee/rent-sized SOL changes are not treated as a trade leg


def reconstruct_movements(tx: dict, mint: str) -> list:
    """Per-wallet token and SOL deltas of one parsed Solana transaction.

    dT_i   = sum_j (T_post_ij - T_pre_ij) / 10^d       over token accounts j of wallet i
    dSOL_i = (d_lamports_i + d_wrapped_SOL_i) / 10^9
    """
    meta = tx.get("meta") or {}
    if meta.get("err"):
        return []
    keys = [k["pubkey"] if isinstance(k, dict) else k
            for k in tx["transaction"]["message"]["accountKeys"]]
    sig = (tx["transaction"].get("signatures") or ["?"])[0]

    tok_pre, tok_post = defaultdict(float), defaultdict(float)
    wsol = defaultdict(float)
    for src, sign in ((meta.get("preTokenBalances") or [], -1), (meta.get("postTokenBalances") or [], 1)):
        for b in src:
            owner = b.get("owner")
            if not owner:
                continue
            ui = b["uiTokenAmount"]
            amt = int(ui["amount"]) / (10 ** ui["decimals"])
            if b["mint"] == mint:
                (tok_post if sign > 0 else tok_pre)[owner] += amt
            elif b["mint"] == WSOL_MINT:
                wsol[owner] += sign * amt

    lam = defaultdict(float)
    for i, k in enumerate(keys):
        try:
            lam[k] = (meta["postBalances"][i] - meta["preBalances"][i]) / LAMPORTS
        except (KeyError, IndexError):
            pass

    out = []
    for w in set(tok_pre) | set(tok_post):
        d_tok = tok_post[w] - tok_pre[w]
        if d_tok == 0:
            continue
        out.append(Movement(sig=sig, slot=tx.get("slot", 0), ts=tx.get("blockTime"), wallet=w,
                            d_token=d_tok, d_sol=lam[w] + wsol[w], post_token=tok_post[w]))
    return out


def detect_pools(moves: list, min_share: float = 0.5) -> set:
    """The pool / bonding curve is the wallet on the other side of most trades:
    it appears in at least `min_share` of all transactions that carry a SOL leg."""
    by_sig = defaultdict(set)
    for m in moves:
        if abs(m.d_sol) > DUST_SOL:
            by_sig[m.sig].add(m.wallet)
    if len(by_sig) < 3:
        return set()
    count = defaultdict(int)
    for ws in by_sig.values():
        for w in ws:
            count[w] += 1
    return {w for w, c in count.items() if c / len(by_sig) >= min_share}


def classify(moves: list, pools=()) -> None:
    """Label movements. A token change with no meaningful SOL leg is a direct
    transfer, not a market trade (this is what separates purchases from
    wallet-to-wallet distribution)."""
    for m in moves:
        if m.wallet in pools:
            m.kind = "pool"
        elif abs(m.d_sol) <= DUST_SOL:
            m.kind = "transfer_in" if m.d_token > 0 else "transfer_out"
        elif m.d_token > 0 and m.d_sol < 0:
            m.kind = "buy"
        elif m.d_token < 0 and m.d_sol > 0:
            m.kind = "sell"
        else:
            m.kind = "other"


def token_reserves(liquidity_usd: float, price_usd: float) -> float:
    """R_est = L_usd / (2 * P_usd): token-side reserves of a balanced CPMM pool."""
    if liquidity_usd <= 0 or price_usd <= 0:
        return 0.0
    return liquidity_usd / (2.0 * price_usd)


def bonding_curve_reserves(price_sol: float) -> float:
    """Virtual token reserves of a pump.fun-style curve at a given SOL price."""
    if price_sol <= 0:
        return 0.0
    k = PUMP_VIRTUAL_SOL * PUMP_VIRTUAL_TOKENS
    return math.sqrt(k / price_sol)


def q_critical(reserves: float, decline: float) -> float:
    """Tokens that must be sold to push price down by `decline` (0..1):
    Q_critical(D) = R_est * [(1 - D)^(-1/2) - 1]."""
    if not 0 <= decline < 1:
        raise ValueError("decline must be in [0, 1)")
    return reserves * ((1.0 - decline) ** -0.5 - 1.0)


def decline_from_sale(reserves: float, qty: float) -> float:
    """Inverse of q_critical: price decline if `qty` tokens are sold into the pool."""
    if reserves <= 0:
        return 1.0 if qty > 0 else 0.0
    return 1.0 - (reserves / (reserves + max(qty, 0.0))) ** 2


def sale_proceeds_frac(reserves: float, qty: float) -> float:
    """Average execution price of selling `qty`, as a fraction of spot (before fees)."""
    if qty <= 0:
        return 1.0
    return reserves / (reserves + qty)


def hhi(shares: list) -> float:
    """Herfindahl index of fractional shares (0..1)."""
    return sum(s * s for s in shares)


def gini(values: list) -> float:
    v = sorted(x for x in values if x > 0)
    n = len(v)
    if n < 2:
        return 0.0
    cum = sum((i + 1) * x for i, x in enumerate(v))
    return (2 * cum) / (n * sum(v)) - (n + 1) / n


def lerp_score(x: float, good: float, bad: float) -> float:
    """Map x to 100 (at `good`) .. 0 (at `bad`), clamped."""
    if good == bad:
        return 100.0 if x <= good else 0.0
    t = (x - good) / (bad - good)
    return 100.0 * max(0.0, min(1.0, 1.0 - t))
