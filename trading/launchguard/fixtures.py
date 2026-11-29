"""Synthetic launches in real Solana transaction shape, for tests and the offline demo."""
from __future__ import annotations

import random

from .mathx import PUMP_VIRTUAL_SOL, PUMP_VIRTUAL_TOKENS
from .models import TokenSnapshot, WSOL_MINT
from .scanner import ChainData

DEC = 6
SUPPLY = 1_000_000_000.0
CURVE = "CurvePool1111111111111111111111111111111111"


class LaunchBuilder:
    def __init__(self, mint: str, dev: str = "DevWallet", seed: int = 1):
        self.mint, self.dev = mint, dev
        self.rng = random.Random(seed)
        self.vsol, self.vtok = PUMP_VIRTUAL_SOL, PUMP_VIRTUAL_TOKENS
        self.bal = {CURVE: SUPPLY}
        self.txs, self.slot, self.n = [], 1000, 0
        self.funders = {}
        self._tx(dev, [], [], fee_only=True)  # create transaction, paid by the dev

    def _tx(self, payer, tok_changes, sol_changes, fee_only=False):
        """tok_changes / sol_changes: [(wallet, delta)]"""
        self.n += 1
        wallets = list(dict.fromkeys([payer] + [w for w, _ in tok_changes] + [w for w, _ in sol_changes]))
        pre_t, post_t = [], []
        for i, (w, d) in enumerate(tok_changes):
            before = self.bal.get(w, 0.0)
            self.bal[w] = before + d
            for lst, v in ((pre_t, before), (post_t, before + d)):
                lst.append({"accountIndex": 10 + i, "mint": self.mint, "owner": w,
                            "uiTokenAmount": {"amount": str(int(round(v * 10 ** DEC))), "decimals": DEC}})
        pre_b = [10_000_000_000] * len(wallets)
        post_b = list(pre_b)
        for w, d in sol_changes:
            post_b[wallets.index(w)] += int(d * 1e9)
        post_b[0] -= 5000
        self.txs.append({"slot": self.slot, "blockTime": 1_800_000_000 + self.slot, "_index": self.n,
                         "transaction": {"signatures": [f"sig{self.n}"], "message": {"accountKeys": [{"pubkey": w} for w in wallets]}},
                         "meta": {"err": None, "preBalances": pre_b, "postBalances": post_b,
                                  "preTokenBalances": pre_t, "postTokenBalances": post_t}})

    def buy(self, wallet: str, sol: float, same_slot: bool = False):
        if not same_slot:
            self.slot += self.rng.randint(1, 4)
        k = self.vsol * self.vtok
        out = self.vtok - k / (self.vsol + sol)
        self.vsol += sol
        self.vtok -= out
        self._tx(wallet, [(wallet, out), (CURVE, -out)], [(wallet, -sol), (CURVE, sol)])
        return out

    def sell(self, wallet: str, frac: float = 1.0):
        self.slot += self.rng.randint(1, 4)
        qty = self.bal.get(wallet, 0.0) * frac
        k = self.vsol * self.vtok
        sol = self.vsol - k / (self.vtok + qty)
        self.vsol -= sol
        self.vtok += qty
        self._tx(wallet, [(wallet, -qty), (CURVE, qty)], [(wallet, sol), (CURVE, -sol)])

    def transfer(self, src: str, dst: str, frac: float):
        self.slot += 1
        qty = self.bal[src] * frac
        self._tx(src, [(src, -qty), (dst, qty)], [])

    @property
    def price_sol(self) -> float:
        return self.vsol / self.vtok

    def data(self) -> ChainData:
        return ChainData(mint=self.mint, supply=SUPPLY, txs=list(self.txs), total_tx_count=len(self.txs),
                         history_complete=True, funders=dict(self.funders))

    def snapshot(self, sol_usd: float = 150.0, symbol: str = "TEST") -> TokenSnapshot:
        p = self.price_sol
        return TokenSnapshot(mint=self.mint, symbol=symbol, dex="pumpfun", price_usd=p * sol_usd, price_sol=p,
                             market_cap_usd=p * sol_usd * SUPPLY, liquidity_usd=None, volume_h1_usd=40_000,
                             buys_h1=200, sells_h1=90, buys_m5=20, sells_m5=10,
                             created_at=1_800_000_000.0, ts=1_800_000_000.0 + 1200)


def organic_launch(seed: int = 1) -> LaunchBuilder:
    """Small dev buy, many independent buyers, modest sizes, some profit taking."""
    b = LaunchBuilder("OrganicMint", seed=seed)
    b.buy(b.dev, 0.25, same_slot=True)
    for i in range(150):
        b.buy(f"buyer{i}", round(b.rng.uniform(0.02, 0.18), 3))
        if i % 7 == 3:
            b.sell(f"buyer{i - 2}", 0.6)
    return b


def bundled_rug(seed: int = 2) -> LaunchBuilder:
    """Dev buys big, sybil wallets funded from one source buy in the launch slot,
    dev spreads tokens to side wallets."""
    b = LaunchBuilder("RugMint", seed=seed)
    b.buy(b.dev, 4.0, same_slot=True)
    for i in range(6):
        b.buy(f"sybil{i}", 1.5, same_slot=True)
        b.funders[f"sybil{i}"] = "FunderX"
    b.transfer(b.dev, "side0", 0.5)
    for i in range(40):
        b.buy(f"retail{i}", round(b.rng.uniform(0.05, 0.4), 3))
    return b
