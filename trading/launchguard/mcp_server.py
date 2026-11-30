"""MCP connector (stdio, JSON-RPC 2.0): exposes the knowledge web, the scanner
and the paper account as tools for Claude.  Run: python -m launchguard.mcp_server"""
from __future__ import annotations

import json
import sys

from . import __version__, store
from .kb import KnowledgeBase
from .paper import PaperAccount

_kb = None


def kb() -> KnowledgeBase:
    global _kb
    if _kb is None:
        _kb = KnowledgeBase()
    return _kb


def _brief(c: dict) -> dict:
    return {k: c[k] for k in ("id", "title", "book", "type", "summary", "rules", "tags", "chapter", "pages", "launch_relevance") if k in c}


def t_kb_search(a):
    return [_brief(c) for c in kb().search(a["query"], k=int(a.get("k", 6)), book=a.get("book"), type=a.get("type"), tag=a.get("tag"))]


def t_kb_card(a):
    c = kb().card(a["id"])
    return {"card": c, "related": kb().related(a["id"], 8)} if c else {"error": "unknown card id"}


def t_kb_topics(a):
    if a.get("tag"):
        return [_brief(c) for c in kb().by_tag(a["tag"], int(a.get("k", 20)))]
    return {"stats": kb().stats(), "top_tags": kb().topics(int(a.get("k", 60)))}


def t_kb_path(a):
    return kb().path(a["from_id"], a["to_id"])


def t_kb_pages(a):
    return kb().search_pages(a["query"], int(a.get("k", 5)))


def t_scan_token(a):
    from . import pipeline
    r = pipeline.scan_mint(a["mint"], tx_budget=int(a.get("tx_budget", 80)), kb=kb(), log=lambda *_: None)
    db = store.connect()
    store.save_report(db, r)
    return r.to_dict()


def t_radar(a):
    from . import shield
    from .connectors import dexscreener
    mints = dexscreener.latest_mints()
    snaps = dexscreener.snapshots(mints)
    rows = []
    for m in mints:
        s = snaps.get(m)
        if s:
            rows.append({"mint": m, "symbol": s.symbol, "dex": s.dex, "mcap_usd": round(s.market_cap_usd),
                         "age_min": round(s.age_min) if s.age_min is not None else None,
                         "vol_h1_usd": round(s.volume_h1_usd), "gate": shield.market_gate(s) or "qualified"})
    return rows


def t_paper(a):
    db = store.connect()
    out = PaperAccount(db).summary()
    out["recent_trades"] = [dict(r) for r in db.execute("SELECT ts,symbol,side,usd,pnl,reason FROM trades ORDER BY id DESC LIMIT 15")]
    return out


def t_reports(a):
    return store.latest_reports(store.connect(), int(a.get("k", 10)))


S = lambda **p: {"type": "object", "properties": p, "required": [k for k, v in p.items() if v.pop("req", False)]}
STR = lambda d, req=False: {"type": "string", "description": d, "req": req}
INT = lambda d: {"type": "integer", "description": d, "req": False}

def t_tape_stats(a):
    from .research import tape
    return tape.stats(tape.connect())


def t_study_report(a):
    import os
    from .research import tape
    path = os.path.join(os.path.dirname(tape.default_path()), "study_report.json")
    if not os.path.exists(path):
        return {"error": "no study yet; run `python3 -m launchguard study`"}
    with open(path) as fh:
        rep = json.load(fh)
    rep.pop("model", None)
    return rep


TOOLS = {
    "kb_search": (t_kb_search, "Search the trading-books knowledge web (concept cards with rules). Accepts English or Arabic. Returns cards plus graph neighbours.",
                  S(query=STR("question or keywords", True), k=INT("max results"), book=STR("limit to a book id"), type=STR("concept|setup|rule|risk|psychology|metric|definition"), tag=STR("require a tag"))),
    "kb_card": (t_kb_card, "Full card by id, with its linked neighbour cards.", S(id=STR("card id", True))),
    "kb_topics": (t_kb_topics, "Knowledge base stats and top tags; with `tag`, list the cards under that tag.", S(tag=STR("tag to list"), k=INT("max rows"))),
    "kb_path": (t_kb_path, "Shortest chain of cards connecting two ideas.", S(from_id=STR("card id", True), to_id=STR("card id", True))),
    "kb_pages": (t_kb_pages, "Full-text page search in locally ingested books (only if `kb-ingest` was run).", S(query=STR("keywords", True), k=INT("max results"))),
    "scan_token": (t_scan_token, "Run the full on-chain analysis and ORB risk score for a Solana token mint (live RPC; slow).", S(mint=STR("token mint address", True), tx_budget=INT("max transactions to fetch"))),
    "radar_latest": (t_radar, "Fresh Solana tokens from the radar with market data and SHIELD gate results.", S()),
    "paper_status": (t_paper, "Paper (demo) account: equity, open positions, recent simulated trades.", S()),
    "recent_reports": (t_reports, "Most recent ORB score reports.", S(k=INT("how many"))),
    "tape_stats": (t_tape_stats, "Trade tape size: trades, tokens, hours recorded, stream gaps.", S()),
    "study_report": (t_study_report, "Last saved tape study: sample, baseline, selected model, out-of-sample test with interval, verdict.", S()),
}


def handle(msg: dict):
    method, mid = msg.get("method"), msg.get("id")
    if method == "initialize":
        result = {"protocolVersion": msg.get("params", {}).get("protocolVersion", "2024-11-05"),
                  "capabilities": {"tools": {}}, "serverInfo": {"name": "launchguard", "version": __version__}}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [{"name": n, "description": d, "inputSchema": s} for n, (_, d, s) in TOOLS.items()]}
    elif method == "tools/call":
        p = msg.get("params", {})
        fn = TOOLS.get(p.get("name"))
        if not fn:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": "unknown tool"}}
        try:
            text, err = json.dumps(fn[0](p.get("arguments") or {}), ensure_ascii=False, default=str), False
        except Exception as e:  # tool errors are reported to the model, not raised
            text, err = f"{type(e).__name__}: {e}", True
        result = {"content": [{"type": "text", "text": text}], "isError": err}
    elif mid is None:
        return None  # notification
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            resp = handle(json.loads(line))
        except json.JSONDecodeError:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
