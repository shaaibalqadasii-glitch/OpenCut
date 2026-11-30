"""SCANNER + GUARD: rebuild holder positions, first buyers, launch-slot
distribution and the developer profile from raw transactions."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from . import mathx
from .models import DevProfile, HolderProfile


@dataclass
class ChainData:
    """Raw inputs for one token (from RPC, or from a recorded fixture)."""
    mint: str
    supply: float
    txs: list                      # parsed transactions, any order
    total_tx_count: int = 0        # how many txs exist on chain for the mint
    history_complete: bool = True  # False if the oldest txs could not be reached
    funders: dict = field(default_factory=dict)   # wallet -> wallet that first funded it
    dev_prior_launches: Optional[int] = None
    dev_prior_graduated: Optional[int] = None
    top_balances: Optional[dict] = None   # wallet -> current balance (exact, from largest-accounts)


@dataclass
class Analysis:
    mint: str
    supply: float
    holders: dict
    moves: list
    pools: set
    first_buyers: list            # wallets in order of first market buy
    launch_slot: Optional[int]
    launch_slot_pct: float        # % of supply bought in the launch slot (all wallets)
    bundle_pct: float             # same, excluding the developer
    dev: DevProfile
    coverage: float
    funders: dict
    holders_known: float = 1.0   # how much of the current holder picture was observed
    launch_seen: float = 1.0     # 1 if the launch window (first txs) was observed

    def ranked(self, n: int = 20) -> list:
        return sorted(self.holders.values(), key=lambda h: -h.balance)[:n]


def analyze(data: ChainData) -> Analysis:
    txs = sorted(data.txs, key=lambda t: (t.get("slot", 0), t.get("_index", 0)))
    moves = []
    for tx in txs:
        moves.extend(mathx.reconstruct_movements(tx, data.mint))
    pools = mathx.detect_pools(moves)
    mathx.classify(moves, pools)

    holders, first_buyers = {}, []
    for m in moves:
        if m.kind == "pool":
            continue
        h = holders.setdefault(m.wallet, HolderProfile(wallet=m.wallet, first_slot=m.slot))
        h.balance = m.post_token  # moves are chronological: last one wins
        if m.kind == "buy":
            h.bought += m.d_token
            h.sol_spent += -m.d_sol
            if h.buy_rank is None:
                first_buyers.append(m.wallet)
                h.buy_rank = len(first_buyers)
        elif m.kind == "sell":
            h.sold += -m.d_token
            h.sol_received += m.d_sol
        elif m.kind == "transfer_in":
            h.received += m.d_token
        elif m.kind == "transfer_out":
            h.sent += -m.d_token
    supply = data.supply or 1.0
    if data.top_balances:  # exact current balances beat balances inferred from sampled txs
        for w, bal in data.top_balances.items():
            if w not in pools:
                holders.setdefault(w, HolderProfile(wallet=w)).balance = bal
    for h in holders.values():
        h.pct_supply = 100.0 * h.balance / supply

    # developer = fee payer of the earliest transaction, valid only with full history
    dev = DevProfile(prior_launches=data.dev_prior_launches, prior_graduated=data.dev_prior_graduated)
    launch_slot = None
    buys = [m for m in moves if m.kind == "buy"]
    if data.history_complete and txs:
        keys = txs[0]["transaction"]["message"]["accountKeys"]
        k0 = keys[0]
        dev.wallet = k0["pubkey"] if isinstance(k0, dict) else k0
        launch_slot = txs[0].get("slot")
    elif buys:
        launch_slot = None  # launch window not observed
    in_slot = [m for m in buys if launch_slot is not None and m.slot == launch_slot]
    launch_pct = 100.0 * sum(m.d_token for m in in_slot) / supply
    dev_launch = 100.0 * sum(m.d_token for m in in_slot if m.wallet == dev.wallet) / supply
    if dev.wallet:
        dev.launch_buy_pct = dev_launch
        dev.current_pct = holders[dev.wallet].pct_supply if dev.wallet in holders else 0.0

    # coverage: half for seeing the launch window, half for knowing current holders
    total = max(data.total_tx_count, len(txs), 1)
    tx_frac = min(1.0, len(txs) / total)
    launch_seen = 1.0 if (data.history_complete and txs) else 0.0
    holders_known = 1.0 if data.top_balances else tx_frac
    coverage = 0.5 * launch_seen + 0.5 * holders_known
    return Analysis(mint=data.mint, supply=supply, holders=holders, moves=moves, pools=pools,
                    first_buyers=first_buyers, launch_slot=launch_slot, launch_slot_pct=launch_pct,
                    bundle_pct=launch_pct - dev_launch, dev=dev, coverage=coverage,
                    funders=dict(data.funders), holders_known=holders_known, launch_seen=launch_seen)
