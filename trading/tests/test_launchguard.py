import json
import math
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from launchguard import cartographer, fixtures, mathx, orb, pipeline, scanner, shield, store  # noqa: E402
from launchguard.kb import index  # noqa: E402
from launchguard.models import TokenSnapshot  # noqa: E402
from launchguard.paper import PaperAccount, PaperConfig  # noqa: E402


class MathTests(unittest.TestCase):
    def test_q_critical_half_price_needs_41_percent_of_reserves(self):
        self.assertAlmostEqual(mathx.q_critical(1_000_000, 0.5) / 1_000_000, math.sqrt(2) - 1, places=9)

    def test_decline_is_inverse_of_q_critical(self):
        for d in (0.1, 0.25, 0.5, 0.9):
            self.assertAlmostEqual(mathx.decline_from_sale(5e8, mathx.q_critical(5e8, d)), d, places=9)

    def test_token_reserves(self):
        self.assertEqual(mathx.token_reserves(20_000, 0.0001), 100_000_000)

    def test_cpmm_matches_simulated_pool(self):
        # sell q into x*y=k and compare the realised price drop
        x, y, q = 1e9, 100.0, 2.5e8
        p0, p1 = y / x, (x * y / (x + q)) / (x + q)
        self.assertAlmostEqual(1 - p1 / p0, mathx.decline_from_sale(x, q), places=12)

    def test_bonding_curve_reserves_at_launch(self):
        p0 = mathx.PUMP_VIRTUAL_SOL / mathx.PUMP_VIRTUAL_TOKENS
        self.assertAlmostEqual(mathx.bonding_curve_reserves(p0), mathx.PUMP_VIRTUAL_TOKENS, delta=1)

    def test_balance_reconstruction_sums_token_accounts_and_wrapped_sol(self):
        def tb(owner, mint, amt, dec=6):
            return {"owner": owner, "mint": mint, "uiTokenAmount": {"amount": str(amt), "decimals": dec}}
        tx = {"slot": 5, "blockTime": 1, "transaction": {"signatures": ["s"], "message": {"accountKeys": ["A", "P"]}},
              "meta": {"err": None, "preBalances": [2_000_000_000, 0], "postBalances": [1_500_000_000, 0],
                       "preTokenBalances": [tb("A", "M", 0), tb("P", "M", 9_000_000), tb("A", "So11111111111111111111111111111111111111112", 1_000_000_000, 9)],
                       "postTokenBalances": [tb("A", "M", 2_000_000), tb("A", "M", 1_000_000), tb("P", "M", 6_000_000),
                                             tb("A", "So11111111111111111111111111111111111111112", 500_000_000, 9)]}}
        mv = {m.wallet: m for m in mathx.reconstruct_movements(tx, "M")}
        self.assertAlmostEqual(mv["A"].d_token, 3.0)      # two token accounts summed
        self.assertAlmostEqual(mv["A"].d_sol, -1.0)       # 0.5 native + 0.5 wrapped
        self.assertAlmostEqual(mv["P"].d_token, -3.0)

    def test_failed_transactions_are_ignored(self):
        tx = {"transaction": {"signatures": ["s"], "message": {"accountKeys": []}}, "meta": {"err": {"x": 1}}}
        self.assertEqual(mathx.reconstruct_movements(tx, "M"), [])

    def test_gini_and_hhi(self):
        self.assertAlmostEqual(mathx.gini([1, 1, 1, 1]), 0.0)
        self.assertGreater(mathx.gini([1, 1, 1, 97]), 0.7)
        self.assertAlmostEqual(mathx.hhi([0.5, 0.5]), 0.5)


class PipelineTests(unittest.TestCase):
    def test_organic_launch_passes(self):
        b = fixtures.organic_launch()
        r = pipeline.score_token(b.snapshot(), b.data())
        self.assertTrue(r.passed, r.to_dict())
        self.assertGreaterEqual(r.score, 85)

    def test_scanner_finds_dev_pool_and_first_buyers(self):
        b = fixtures.organic_launch()
        a = scanner.analyze(b.data())
        self.assertEqual(a.dev.wallet, "DevWallet")
        self.assertEqual(a.pools, {fixtures.CURVE})
        self.assertEqual(a.first_buyers[:2], ["DevWallet", "buyer0"])
        h = a.holders["buyer1"]           # bought, then sold 60%
        self.assertAlmostEqual(h.remaining_frac, 0.4, places=6)
        self.assertGreater(h.avg_entry_sol, 0)
        # reconstructed balances equal the simulated ledger
        for w, hp in a.holders.items():
            self.assertAlmostEqual(hp.balance, b.bal[w], delta=1e-3)

    def test_bundled_rug_fails_with_cluster_and_dev_flags(self):
        b = fixtures.bundled_rug()
        r = pipeline.score_token(b.snapshot(), b.data())
        self.assertFalse(r.passed)
        self.assertLess(r.score, 50)
        flags = " ".join(r.flags)
        self.assertIn("cluster_controls", flags)
        self.assertIn("dev_launch_buy", flags)
        self.assertIn("dev_moved_tokens", flags)

    def test_cartographer_merges_sybils_dev_and_side_wallet(self):
        b = fixtures.bundled_rug()
        a = scanner.analyze(b.data())
        cl = cartographer.clusters(a)
        big = set(cl[0].wallets)
        self.assertTrue({"DevWallet", "side0", "sybil0", "sybil5"} <= big)
        self.assertFalse(any(w.startswith("retail") for w in big))
        self.assertIn("direct_transfer", cl[0].reasons)

    def test_common_funder_links_wallets_without_other_evidence(self):
        b = fixtures.organic_launch()
        d = b.data()
        d.funders = {"buyer10": "F", "buyer20": "F", "buyer30": "G"}
        a = scanner.analyze(d)
        cl = cartographer.clusters(a)
        self.assertEqual([sorted(c.wallets) for c in cl], [["buyer10", "buyer20"]])

    def test_low_coverage_never_passes(self):
        b = fixtures.organic_launch()
        d = b.data()
        d.txs, d.history_complete = d.txs[-20:], False
        r = pipeline.score_token(b.snapshot(), d)
        self.assertFalse(r.passed)
        self.assertTrue(any(f.startswith("low_coverage") for f in r.flags))

    def test_unobserved_holders_do_not_score_as_safe(self):
        b = fixtures.organic_launch()
        d = b.data()
        d.txs, d.history_complete = d.txs[-5:], False      # 5 of ~170 txs, launch not seen
        r = pipeline.score_token(b.snapshot(), d)
        self.assertLess(r.score, 60)
        self.assertTrue(all(v < 60 for v in r.dimensions.values()), r.dimensions)

    def test_entry_filter_blocks_chasing_and_falling(self):
        s = fixtures.organic_launch().snapshot()
        s.change_h1_pct, s.change_m5_pct = 80.0, 4.0
        self.assertEqual(pipeline.entry_ok(s), [])
        s.change_m5_pct = 45.0
        self.assertTrue(pipeline.entry_ok(s)[0].startswith("chasing"))
        s.change_m5_pct = -20.0
        self.assertTrue(pipeline.entry_ok(s)[0].startswith("falling"))
        s.change_m5_pct, s.sells_m5 = 2.0, 99
        self.assertEqual(pipeline.entry_ok(s), ["sellers_dominate_5m"])
        s.buys_m5, s.sells_m5 = 0, 0
        self.assertEqual(pipeline.entry_ok(s), ["no_recent_buying"])

    def test_exact_top_balances_restore_holder_coverage(self):
        b = fixtures.organic_launch()
        d = b.data()
        full = len(d.txs)
        d.txs, d.total_tx_count = d.txs[:40], full
        d.top_balances = {w: v for w, v in b.bal.items() if w != fixtures.CURVE}
        a = scanner.analyze(d)
        self.assertEqual(a.coverage, 1.0)
        self.assertAlmostEqual(a.holders["buyer149"].balance, b.bal["buyer149"])

    def test_shield_market_gate(self):
        s = TokenSnapshot(mint="m", price_usd=1e-5, market_cap_usd=3000, volume_h1_usd=100, buys_h1=3, ts=10, created_at=1)
        r = shield.market_gate(s)
        self.assertTrue(any(x.startswith("mcap_low") for x in r) and any(x.startswith("few_buys") for x in r))
        ok = fixtures.organic_launch().snapshot()
        self.assertEqual(shield.market_gate(ok), [])


class PaperTests(unittest.TestCase):
    def setUp(self):
        self.db = store.connect(":memory:")
        self.acct = PaperAccount(self.db, PaperConfig(start_cash=10_000))
        self.snap = fixtures.organic_launch().snapshot()
        self.snap.liquidity_usd = 2_000_000.0   # deep pool: sizing is set by risk, not by the pool cap

    def test_thin_pool_caps_position_at_two_percent_of_reserves(self):
        thin = fixtures.organic_launch().snapshot()   # bonding curve, small reserves
        f = self.acct.open(thin, 90)
        reserves = mathx.bonding_curve_reserves(thin.price_sol)
        self.assertAlmostEqual(f["usd"], 0.02 * reserves * thin.price_usd, delta=0.01)
        self.assertLess(f["usd"], 10_000 * 0.01 / 0.30)

    def tearDown(self):
        self.db.close()

    def _at(self, mult):
        s = TokenSnapshot(**{**self.snap.__dict__})
        s.price_usd, s.price_sol = self.snap.price_usd * mult, self.snap.price_sol * mult
        return {s.mint: s}

    def test_position_size_risks_one_percent(self):
        f = self.acct.open(self.snap, 90)
        # 1% risk / (30% stop + 2 x 1.25% fees + 3% expected slippage)
        self.assertAlmostEqual(f["usd"], 10_000 * 0.01 / 0.355, delta=0.5)
        self.assertIsNone(self.acct.open(self.snap, 90))  # no doubling up

    def test_stop_loss_costs_about_one_r(self):
        self.acct.open(self.snap, 90)
        ev = self.acct.sync(self._at(0.65))
        self.assertEqual(ev[0]["event"], "stop")
        loss = 10_000 - self.acct.equity()
        self.assertTrue(85 < loss < 115, loss)   # ~1R + slippage/fees + gap through stop
        self.assertEqual(self.acct.positions(), [])

    def test_partial_then_breakeven_then_trail(self):
        self.acct.open(self.snap, 90)
        ev = self.acct.sync(self._at(1.65))                 # +2.17R
        self.assertEqual(ev[0]["event"], "partial")
        p = self.acct.positions()[0]
        self.assertEqual(p["took_partial"], 1)
        self.assertAlmostEqual(p["stop_price"], p["entry_price"])
        self.acct.sync(self._at(3.0))                        # new peak
        ev = self.acct.sync(self._at(1.9))                   # -36.7% from peak
        self.assertEqual(ev[0]["event"], "trailing_stop")
        self.assertGreater(self.acct.equity(), 10_000)
        s = self.acct.summary()
        self.assertEqual(s["open_positions"], 0)
        self.assertEqual((s["closed_trades"], s["win_rate"]), (1, 1.0))   # two sell legs, one trade

    def test_time_stop_closes_trades_stuck_below_the_partial_target(self):
        self.acct.open(self.snap, 90)
        self.db.execute("UPDATE positions SET entry_ts=entry_ts-91*60")
        ev = self.acct.sync(self._at(1.45))      # +1.5R after 91 minutes: still short of +2R
        self.assertEqual(ev[0]["event"], "time_stop")

    def test_ledger_reconciles(self):
        self.acct.open(self.snap, 90)
        self.acct.sync(self._at(1.7))
        self.acct.sync(self._at(0.9))
        a = self.acct.account()
        self.assertAlmostEqual(a["cash"], a["start_cash"] + a["realized"], places=6)


class KnowledgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        cards = {"book": {"id": "b1", "title": "Book One", "author": "A"}, "cards": [
            {"id": "b1-1", "title": "Breakout pullback entry", "type": "setup", "summary": "Enter on the first pullback after a breakout.",
             "rules": ["Stop below the spike"], "tags": ["breakout", "pullback"], "related": ["Measured move target"], "chapter": "1", "pages": "1"},
            {"id": "b1-2", "title": "Measured move target", "type": "metric", "summary": "Project the height of the range.",
             "rules": [], "tags": ["measured-move", "target"], "related": [], "chapter": "1", "pages": "2"},
            {"id": "b1-3", "title": "Position sizing", "type": "risk", "summary": "Risk one percent per trade; size is risk divided by stop distance.",
             "rules": [], "tags": ["position-sizing", "stop-loss"], "related": [], "chapter": "2", "pages": "3"}]}
        json.dump(cards, open(os.path.join(cls.dir, "b1.json"), "w"))
        cls.dbp = os.path.join(cls.dir, "kb.db")
        cls.counts = index.build(cls.dir, cls.dbp)
        cls.kb = index.KnowledgeBase(cls.dbp)

    @classmethod
    def tearDownClass(cls):
        cls.kb.db.close()

    def test_build_counts(self):
        self.assertEqual((self.counts["books"], self.counts["cards"]), (1, 3))

    def test_search_ranks_title_match_first(self):
        self.assertEqual(self.kb.search("breakout pullback", expand=False)[0]["id"], "b1-1")

    def test_arabic_query_maps_to_cards(self):
        self.assertEqual(self.kb.search("حجم الصفقة", expand=False)[0]["id"], "b1-3")

    def test_graph_expansion_pulls_related_card(self):
        ids = [c["id"] for c in self.kb.search("pullback entry after breakout")]
        self.assertIn("b1-2", ids)
        self.assertEqual(self.kb.related("b1-1")[0]["id"], "b1-2")

    def test_path_between_cards(self):
        self.assertEqual([n["id"] for n in self.kb.path("b1-1", "b1-2")], ["b1-1", "b1-2"])

    def test_page_ingest_and_search(self):
        p = os.path.join(self.dir, "t.txt")
        open(p, "w").write("first page about spreads\fsecond page about trailing stops")
        index.ingest_pages("b1", p, self.dbp)
        hit = self.kb.search_pages("trailing")[0]
        self.assertEqual((hit["book"], hit["page"]), ("b1", 2))


class McpTests(unittest.TestCase):
    def test_protocol_roundtrip(self):
        from launchguard import mcp_server as m
        init = m.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}})
        self.assertEqual(init["result"]["serverInfo"]["name"], "launchguard")
        self.assertIsNone(m.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        tools = m.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
        self.assertIn("kb_search", [t["name"] for t in tools])
        for t in tools:
            self.assertEqual(t["inputSchema"]["type"], "object")
            for prop in t["inputSchema"]["properties"].values():
                self.assertEqual(set(prop), {"type", "description"})
        bad = m.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "nope"}})
        self.assertIn("error", bad)


if __name__ == "__main__":
    unittest.main()
