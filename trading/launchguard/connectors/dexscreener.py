"""DexScreener public API: discovery of fresh Solana tokens and live market state."""
from __future__ import annotations

import time

from ..models import TokenSnapshot
from .http import RateLimiter, request_json

BASE = "https://api.dexscreener.com"
_limiter = RateLimiter(0.35)


def _snap(p: dict) -> TokenSnapshot:
    tx, vol, chg = p.get("txns") or {}, p.get("volume") or {}, p.get("priceChange") or {}
    liq = (p.get("liquidity") or {}).get("usd")
    created = p.get("pairCreatedAt")
    return TokenSnapshot(
        mint=p["baseToken"]["address"], symbol=p["baseToken"].get("symbol", "?"),
        name=p["baseToken"].get("name", ""), dex=p.get("dexId", ""), pair=p.get("pairAddress", ""),
        price_usd=float(p.get("priceUsd") or 0), price_sol=float(p.get("priceNative") or 0),
        market_cap_usd=float(p.get("marketCap") or p.get("fdv") or 0),
        liquidity_usd=float(liq) if liq is not None else None,
        volume_m5_usd=float(vol.get("m5") or 0), volume_h1_usd=float(vol.get("h1") or 0),
        buys_m5=(tx.get("m5") or {}).get("buys", 0), sells_m5=(tx.get("m5") or {}).get("sells", 0),
        buys_h1=(tx.get("h1") or {}).get("buys", 0), sells_h1=(tx.get("h1") or {}).get("sells", 0),
        trades_h24=(tx.get("h24") or {}).get("buys", 0) + (tx.get("h24") or {}).get("sells", 0),
        change_m5_pct=float(chg.get("m5") or 0), change_h1_pct=float(chg.get("h1") or 0),
        created_at=created / 1000 if created else None, ts=time.time(), url=p.get("url", ""))


def snapshots(mints: list) -> dict:
    """Live state for up to 30 mints per call. Returns {mint: TokenSnapshot} using
    the most liquid / most active pair of each token."""
    out = {}
    for i in range(0, len(mints), 30):
        pairs = request_json(f"{BASE}/tokens/v1/solana/{','.join(mints[i:i + 30])}", limiter=_limiter) or []
        for p in pairs:
            if p.get("quoteToken", {}).get("symbol") not in ("SOL", "USDC", "USDT"):
                continue
            s = _snap(p)
            cur = out.get(s.mint)
            if cur is None or (s.liquidity_usd or 0, s.volume_h1_usd) > (cur.liquidity_usd or 0, cur.volume_h1_usd):
                out[s.mint] = s
    return out


def latest_mints() -> list:
    """Recently profiled Solana tokens (newest first, deduplicated)."""
    seen, out = set(), []
    for path in ("/token-profiles/latest/v1", "/token-boosts/latest/v1"):
        try:
            rows = request_json(BASE + path, limiter=_limiter) or []
        except Exception:
            continue
        for r in rows:
            if r.get("chainId") == "solana" and r["tokenAddress"] not in seen:
                seen.add(r["tokenAddress"])
                out.append(r["tokenAddress"])
    return out
