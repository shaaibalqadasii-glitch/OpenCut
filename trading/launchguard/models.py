from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Optional

WSOL_MINT = "So11111111111111111111111111111111111111112"


@dataclass
class TokenSnapshot:
    """Market state of a token at one moment (from a market-data connector)."""
    mint: str
    symbol: str = "?"
    name: str = ""
    dex: str = ""
    pair: str = ""
    price_usd: float = 0.0
    price_sol: float = 0.0
    market_cap_usd: float = 0.0
    liquidity_usd: Optional[float] = None  # None = not reported (e.g. bonding curve)
    volume_m5_usd: float = 0.0
    volume_h1_usd: float = 0.0
    buys_m5: int = 0
    sells_m5: int = 0
    buys_h1: int = 0
    sells_h1: int = 0
    trades_h24: int = 0
    change_m5_pct: float = 0.0
    change_h1_pct: float = 0.0
    created_at: Optional[float] = None  # unix seconds
    ts: float = 0.0
    url: str = ""

    @property
    def age_min(self) -> Optional[float]:
        if not self.created_at:
            return None
        return max(0.0, (self.ts - self.created_at) / 60.0)


@dataclass
class Movement:
    """Net effect of one transaction on one wallet (balance reconstruction)."""
    sig: str
    slot: int
    ts: Optional[float]
    wallet: str
    d_token: float  # tokens, UI units
    d_sol: float    # SOL (native + wrapped)
    post_token: float  # wallet's token balance after the tx
    kind: str = ""  # buy | sell | transfer_in | transfer_out | other

    @property
    def price_sol(self) -> Optional[float]:
        if self.kind in ("buy", "sell") and self.d_token:
            return abs(self.d_sol / self.d_token)
        return None


@dataclass
class HolderProfile:
    wallet: str
    balance: float = 0.0
    pct_supply: float = 0.0
    bought: float = 0.0
    sold: float = 0.0
    received: float = 0.0   # via direct transfer, not a market buy
    sent: float = 0.0
    sol_spent: float = 0.0
    sol_received: float = 0.0
    first_slot: Optional[int] = None
    buy_rank: Optional[int] = None  # 1 = first buyer
    cluster: Optional[int] = None

    @property
    def avg_entry_sol(self) -> Optional[float]:
        return self.sol_spent / self.bought if self.bought > 0 else None

    @property
    def remaining_frac(self) -> Optional[float]:
        acquired = self.bought + self.received
        return max(0.0, min(1.0, self.balance / acquired)) if acquired > 0 else None


@dataclass
class DevProfile:
    wallet: Optional[str] = None
    launch_buy_pct: Optional[float] = None    # % of supply bought by dev in launch slot
    current_pct: Optional[float] = None
    prior_launches: Optional[int] = None
    prior_graduated: Optional[int] = None

    @property
    def graduation_rate(self) -> Optional[float]:
        if not self.prior_launches:
            return None
        return (self.prior_graduated or 0) / self.prior_launches


@dataclass
class Cluster:
    id: int
    wallets: list
    pct_supply: float
    reasons: list


@dataclass
class ScoreReport:
    mint: str
    symbol: str
    score: float
    passed: bool
    dimensions: dict
    flags: list
    coverage: float
    metrics: dict = field(default_factory=dict)
    playbook: list = field(default_factory=list)  # knowledge-base cards attached
    ts: float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)
