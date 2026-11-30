"""SHIELD: cheap gates that must pass before a token earns on-chain analysis."""
from __future__ import annotations

from dataclasses import dataclass

from .models import DevProfile, TokenSnapshot


@dataclass
class ShieldConfig:
    max_age_min: float = 240.0
    min_mcap_usd: float = 8_000.0
    max_mcap_usd: float = 750_000.0
    min_volume_h1_usd: float = 5_000.0
    min_buys_h1: int = 40
    max_sell_buy_ratio_m5: float = 2.5
    # developer gates (applied after the scan)
    max_dev_launch_buy_pct: float = 10.0
    min_dev_graduation_rate: float = 0.05
    serial_creator_launches: int = 10
    max_launch_slot_pct: float = 30.0


def market_gate(s: TokenSnapshot, cfg: ShieldConfig = ShieldConfig()) -> list:
    """Reasons to reject on market data alone (empty list = qualified)."""
    r = []
    if s.price_usd <= 0:
        r.append("no_price")
    if s.age_min is not None and s.age_min > cfg.max_age_min:
        r.append(f"too_old:{s.age_min:.0f}m")
    if s.market_cap_usd < cfg.min_mcap_usd:
        r.append(f"mcap_low:{s.market_cap_usd:.0f}")
    if s.market_cap_usd > cfg.max_mcap_usd:
        r.append(f"mcap_high:{s.market_cap_usd:.0f}")
    if s.volume_h1_usd < cfg.min_volume_h1_usd:
        r.append(f"volume_low:{s.volume_h1_usd:.0f}")
    if s.buys_h1 < cfg.min_buys_h1:
        r.append(f"few_buys:{s.buys_h1}")
    if s.buys_m5 + s.sells_m5 >= 10 and s.sells_m5 > cfg.max_sell_buy_ratio_m5 * max(s.buys_m5, 1):
        r.append("sell_pressure")
    return r


def dev_gate(dev: DevProfile, launch_slot_pct: float, cfg: ShieldConfig = ShieldConfig()) -> list:
    """Developer / launch-slot trigger flags."""
    f = []
    if dev.launch_buy_pct is not None and dev.launch_buy_pct > cfg.max_dev_launch_buy_pct:
        f.append(f"dev_launch_buy:{dev.launch_buy_pct:.1f}%")
    if dev.prior_launches is not None and dev.prior_launches >= cfg.serial_creator_launches:
        rate = dev.graduation_rate or 0.0
        if rate < cfg.min_dev_graduation_rate:
            f.append(f"serial_creator:{dev.prior_launches}_launches_{rate:.0%}_graduated")
    if launch_slot_pct > cfg.max_launch_slot_pct:
        f.append(f"launch_slot_accumulation:{launch_slot_pct:.1f}%")
    return f
