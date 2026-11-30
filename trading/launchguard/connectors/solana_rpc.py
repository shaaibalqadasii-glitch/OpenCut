"""Solana JSON-RPC connector (read-only). Set SOLANA_RPC_URL to use a private
endpoint; the public one is heavily rate limited."""
from __future__ import annotations

import os

from .http import ConnectorError, RateLimiter, request_json

URL = os.environ.get("SOLANA_RPC_URL", "https://api.mainnet-beta.solana.com")
_limiter = RateLimiter(float(os.environ.get("SOLANA_RPC_MIN_INTERVAL", "0.45")))


def rpc(method: str, params: list, retries: int = 3):
    r = request_json(URL, data={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
                     limiter=_limiter, timeout=30, retries=retries)
    if "error" in r:
        raise ConnectorError(f"{method}: {r['error'].get('message')}")
    return r.get("result")


def token_supply(mint: str) -> float:
    v = rpc("getTokenSupply", [mint])["value"]
    return int(v["amount"]) / (10 ** v["decimals"])


def signatures(address: str, limit: int = 1000, before: str | None = None) -> list:
    opts = {"limit": limit}
    if before:
        opts["before"] = before
    return rpc("getSignaturesForAddress", [address, opts]) or []


def all_signatures(address: str, max_pages: int = 5) -> tuple:
    """Newest-first signatures, up to max_pages*1000. Returns (sigs, complete)."""
    out, before = [], None
    for _ in range(max_pages):
        page = signatures(address, 1000, before)
        out.extend(page)
        if len(page) < 1000:
            return out, True
        before = page[-1]["signature"]
    return out, False


def transaction(sig: str):
    return rpc("getTransaction", [sig, {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 1,
                                        "commitment": "confirmed"}])


_largest_blocked = False


def top_holder_balances(mint: str) -> dict | None:
    """Exact balances of the top-20 holders as {owner wallet: tokens}.
    Returns None where the endpoint refuses the call (the public RPC does)."""
    global _largest_blocked
    if _largest_blocked:
        return None
    try:
        accts = rpc("getTokenLargestAccounts", [mint], retries=0)["value"]
        info = rpc("getMultipleAccounts", [[a["address"] for a in accts], {"encoding": "jsonParsed"}])["value"]
    except ConnectorError:
        _largest_blocked = True
        return None
    out = {}
    for a, i in zip(accts, info):
        try:
            owner = i["data"]["parsed"]["info"]["owner"]
        except (TypeError, KeyError):
            continue
        out[owner] = out.get(owner, 0.0) + int(a["amount"]) / (10 ** a["decimals"])
    return out
