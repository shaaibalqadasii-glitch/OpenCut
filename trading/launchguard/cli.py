from __future__ import annotations

import argparse
import json
import sys
import time


def _print(obj):
    print(json.dumps(obj, indent=2, ensure_ascii=False, default=str))


def cmd_kb_build(a):
    from .kb import index
    _print(index.build())


def cmd_kb_ingest(a):
    from .kb import index
    index.KnowledgeBase()  # make sure the index exists
    print(index.ingest_pages(a.book, a.text), "pages ingested (local only)")


def cmd_kb_search(a):
    from .kb import KnowledgeBase
    kb = KnowledgeBase()
    for c in kb.search(" ".join(a.query), k=a.k, book=a.book):
        print(f"\n[{c['score']}] {c['id']}  {c['title']}  ({c['book']}, p.{c['pages']})")
        print("   " + c["summary"])
        for r in c["rules"][:3]:
            print("   - " + r)


def cmd_kb_stats(a):
    from .kb import KnowledgeBase
    kb = KnowledgeBase()
    _print({"stats": kb.stats(), "top_tags": kb.topics(25)})


def cmd_radar(a):
    from .mcp_server import t_radar
    for r in t_radar({}):
        print(f"{r['symbol'][:12]:12} {r['dex'][:9]:9} mcap ${r['mcap_usd']:>10,} age {str(r['age_min']):>5}m vol1h ${r['vol_h1_usd']:>9,}  {r['gate']}")


def cmd_scan(a):
    from . import pipeline
    from .kb import KnowledgeBase
    _print(pipeline.scan_mint(a.mint, tx_budget=a.tx_budget, kb=KnowledgeBase()).to_dict())


def cmd_demo(a):
    """Offline end-to-end run on synthetic launches."""
    from . import fixtures, pipeline
    from .kb import KnowledgeBase
    kb = KnowledgeBase()
    for name, b in (("organic", fixtures.organic_launch()), ("bundled_rug", fixtures.bundled_rug())):
        r = pipeline.score_token(b.snapshot(symbol=name.upper()), b.data(), kb=kb)
        print(f"\n== {name}: ORB {r.score}/100 passed={r.passed}\n   dims={r.dimensions}\n   flags={r.flags}")
        for c in r.playbook:
            print(f"   book: {c['title']} [{c['book']}]")


def cmd_paper_run(a):
    from . import pipeline, store
    from .kb import KnowledgeBase
    from .paper import PaperAccount
    db = store.connect(a.db)
    acct = PaperAccount(db)
    kb = KnowledgeBase()
    stream = None
    if not a.no_stream:
        from .connectors.pumpportal import NewTokenStream
        stream = NewTokenStream()
        if not stream.start():
            print("[radar] websockets not installed: new-token stream off (pip install websockets)", flush=True)
            stream = None
    end = time.time() + a.minutes * 60
    n = 0
    while True:
        n += 1
        try:
            st = pipeline.cycle(db, acct, max_scans=a.max_scans, tx_budget=a.tx_budget, kb=kb, stream=stream,
                                allow_provisional=a.allow_provisional)
            print(f"[cycle {n}] stream={st.get('stream_tracked', '-')} discovered={st['discovered']} new={st['new']} gated_out={st['gated_out']} scanned={st['scanned']} "
                  f"too_busy={st.get('too_busy', 0)} passed={st['passed']} provisional={st.get('provisional', 0)} opened={st['opened']} events={st['events']} equity=${st['equity']:,.2f}", flush=True)
        except Exception as e:
            print(f"[cycle {n}] error: {type(e).__name__}: {e}", flush=True)
        if time.time() + a.interval > end:
            break
        wake = time.time() + a.interval
        while time.time() < wake:           # open positions are checked every few seconds
            time.sleep(min(a.position_interval, max(0.5, wake - time.time())))
            try:
                ev = pipeline.sync_positions(acct)
            except Exception as e:
                ev = [f"sync error: {e}"]
            if ev:
                print(f"[sync] {ev} equity=${acct.equity():,.2f}", flush=True)
    _print(acct.summary())


def cmd_paper_drill(a):
    """Connectivity drill: open small paper positions in the most active gated
    tokens WITHOUT scoring them, then mark them to live prices. It checks that
    the account syncs with the market; it is not a trading signal."""
    from . import shield, store
    from .connectors import dexscreener
    from .paper import PaperAccount
    db = store.connect(a.db)
    acct = PaperAccount(db)
    mints = dexscreener.latest_mints()
    snaps = dexscreener.snapshots(mints)
    picks = sorted((s for s in snaps.values() if not shield.market_gate(s)), key=lambda s: -s.volume_h1_usd)[:a.n]
    for s in picks:
        f = acct.open(s, 0.0)
        if f:
            print(f"[drill] opened {s.symbol}: ${f['usd']:.2f} at {f['price']:.3e} (spot {s.price_usd:.3e})", flush=True)
    end = time.time() + a.minutes * 60
    while time.time() < end:
        time.sleep(a.interval)
        held = [p["mint"] for p in acct.positions()]
        if not held:
            break
        ev = acct.sync(dexscreener.snapshots(held))
        marks = " ".join(f"{p['symbol']}:{100 * (p['last_price'] / p['entry_price'] - 1):+.1f}%" for p in acct.positions())
        print(f"[sync] equity=${acct.equity():,.2f} {marks} events={ev}", flush=True)
    _print(acct.summary())


def cmd_paper_status(a):
    from .mcp_server import t_paper
    _print(t_paper({}))


def cmd_tape_collect(a):
    from .research import tape
    _print(tape.collect(a.minutes, a.db, feeds=a.feeds))


def cmd_tape_stats(a):
    from .research import tape
    _print(tape.stats(tape.connect(a.db)))


def _research_dir(a):
    import os
    from .research import tape
    return os.path.dirname(a.db or tape.default_path())


def _log_look(a, entry: dict):
    """Every look at an out-of-sample number is recorded; the count is part of the evidence."""
    import os
    entry["time"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    with open(os.path.join(_research_dir(a), "study_log.jsonl"), "a") as fh:
        fh.write(json.dumps(entry) + "\n")


def cmd_study(a):
    import os
    from .research import study, tape
    frozen = os.path.join(_research_dir(a), "model_frozen.json")
    if os.path.exists(frozen) and not a.refit:
        sys.exit("a model is already frozen (" + frozen + "). Its test part has been read once; "
                 "the next clean evidence is `forward`. Use --refit only to start a new study design.")
    rep = study.run_study(tape.connect(a.db))
    model = rep.pop("model", None)
    with open(os.path.join(_research_dir(a), "study_report.json"), "w") as fh:
        json.dump(rep, fh, indent=2)
    if model:
        with open(frozen, "w") as fh:
            json.dump(model, fh)
        _log_look(a, {"action": "study", "verdict": rep["verdict"], "test": rep["selected"]["test"], "refit": bool(a.refit)})
    _print(rep)


def cmd_forward(a):
    import os
    from .research import study, tape
    path = os.path.join(_research_dir(a), "model_frozen.json")
    if not os.path.exists(path):
        sys.exit("no frozen model; run `study` first")
    with open(path) as fh:
        model = json.load(fh)
    res = study.forward_test(tape.connect(a.db), model)
    if res["verdict"] != "pending":
        _log_look(a, {"action": "forward", "verdict": res["verdict"], "model": res["model"]})
    _print(res)


def main(argv=None):
    p = argparse.ArgumentParser(prog="launchguard", description="Solana launch radar, holder-risk scoring and paper trading")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("kb-build", help="rebuild the knowledge index from knowledge/cards").set_defaults(f=cmd_kb_build)
    s = sub.add_parser("kb-ingest", help="add full text of a book you own (pdftotext output) to the local index")
    s.add_argument("book"); s.add_argument("text"); s.set_defaults(f=cmd_kb_ingest)
    s = sub.add_parser("kb-search", help="search the knowledge web")
    s.add_argument("query", nargs="+"); s.add_argument("-k", type=int, default=6); s.add_argument("--book"); s.set_defaults(f=cmd_kb_search)
    sub.add_parser("kb-stats").set_defaults(f=cmd_kb_stats)
    sub.add_parser("radar", help="list fresh tokens with gate results (live)").set_defaults(f=cmd_radar)
    s = sub.add_parser("scan", help="full analysis of one mint (live)")
    s.add_argument("mint"); s.add_argument("--tx-budget", type=int, default=120); s.set_defaults(f=cmd_scan)
    sub.add_parser("demo", help="offline end-to-end run on synthetic launches").set_defaults(f=cmd_demo)
    s = sub.add_parser("paper-run", help="run the live loop against the paper account")
    s.add_argument("--minutes", type=float, default=10); s.add_argument("--interval", type=float, default=60)
    s.add_argument("--max-scans", type=int, default=1); s.add_argument("--tx-budget", type=int, default=120)
    s.add_argument("--no-stream", action="store_true", help="do not use the live new-token stream")
    s.add_argument("--position-interval", type=float, default=12, help="seconds between checks of open positions")
    s.add_argument("--allow-provisional", action="store_true",
                   help="paper-only: also open on good scores whose holder coverage is incomplete")
    s.add_argument("--db"); s.set_defaults(f=cmd_paper_run)
    s = sub.add_parser("paper-drill", help="connectivity drill: unscored paper positions marked to live prices")
    s.add_argument("-n", type=int, default=3); s.add_argument("--minutes", type=float, default=5)
    s.add_argument("--interval", type=float, default=30); s.add_argument("--db"); s.set_defaults(f=cmd_paper_drill)
    sub.add_parser("paper-status").set_defaults(f=cmd_paper_status)
    s = sub.add_parser("tape-collect", help="record every pump.fun curve trade (live, public WebSocket)")
    s.add_argument("--minutes", type=float, default=60); s.add_argument("--feeds", type=int, default=2)
    s.add_argument("--db"); s.set_defaults(f=cmd_tape_collect)
    s = sub.add_parser("tape-stats"); s.add_argument("--db"); s.set_defaults(f=cmd_tape_stats)
    s = sub.add_parser("study", help="features + simulated trades + out-of-sample test on the tape")
    s.add_argument("--db"); s.add_argument("--refit", action="store_true", help="discard the frozen model and start a new study")
    s.set_defaults(f=cmd_study)
    s = sub.add_parser("forward", help="frozen model on tape recorded after the study (true out-of-sample)")
    s.add_argument("--db"); s.set_defaults(f=cmd_forward)
    a = p.parse_args(argv)
    a.f(a)


if __name__ == "__main__":
    main(sys.argv[1:])
