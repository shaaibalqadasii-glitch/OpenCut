"""Knowledge web: concept cards from the trading books as a searchable graph.

Nodes are cards. Edges: explicit `related` references, shared weighted tags, and
same-chapter adjacency. Search = BM25 full text (SQLite FTS5) + one-hop graph
expansion, so a query lands on a card and pulls in its neighbourhood.
"""
from __future__ import annotations

import glob
import json
import math
import os
import re
import sqlite3
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CARDS_DIR = os.path.join(ROOT, "knowledge", "cards")
DEFAULT_DB = os.environ.get("LAUNCHGUARD_KB", os.path.join(ROOT, "data", "kb.db"))

# Arabic trading vocabulary -> index terms, so Arabic questions hit English cards.
AR = {
    "وقف الخسارة": "stop loss", "وقف": "stop", "اختراق": "breakout", "كسر": "breakout", "ارتداد": "pullback reversal",
    "انعكاس": "reversal", "اتجاه": "trend", "نطاق": "trading range", "تذبذب": "trading range volatility",
    "سيولة": "liquidity", "حجم التداول": "volume", "حجم": "volume", "مخاطر": "risk", "مخاطرة": "risk",
    "إدارة المخاطر": "risk management position sizing", "حجم الصفقة": "position sizing", "هدف": "target profit",
    "جني الأرباح": "profit taking target", "دعم": "support", "مقاومة": "resistance", "متوسط متحرك": "moving average",
    "زخم": "momentum", "بيع على المكشوف": "short selling", "البيع المكشوف": "short selling", "ضغط": "squeeze",
    "نفسية": "psychology discipline", "انضباط": "discipline psychology", "شموع": "candlestick bar", "شمعة": "bar candlestick",
    "دخول": "entry", "خروج": "exit", "احتمال": "probability", "عائد": "reward", "قمة مزدوجة": "double top",
    "قاع مزدوج": "double bottom", "قناة": "channel", "فجوة": "gap", "تركز": "concentration", "تلاعب": "manipulation",
}

SCHEMA = """
CREATE TABLE books(id TEXT PRIMARY KEY, title TEXT, author TEXT, cards INT);
CREATE TABLE cards(id TEXT PRIMARY KEY, book TEXT, title TEXT, type TEXT, summary TEXT, rules TEXT, tags TEXT,
  related TEXT, chapter TEXT, pages TEXT, launch_relevance TEXT);
CREATE VIRTUAL TABLE cards_fts USING fts5(id UNINDEXED, title, tags, summary, rules, chapter, launch_relevance,
  tokenize='porter unicode61');
CREATE TABLE tags(tag TEXT, card TEXT);
CREATE INDEX tags_tag ON tags(tag);
CREATE INDEX tags_card ON tags(card);
CREATE TABLE edges(src TEXT, dst TEXT, kind TEXT, weight REAL);
CREATE INDEX edges_src ON edges(src);
CREATE TABLE pages(book TEXT, page INT, text TEXT);
CREATE VIRTUAL TABLE pages_fts USING fts5(book UNINDEXED, page UNINDEXED, text, tokenize='porter unicode61');
"""


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def _tag(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(s).lower()).strip("-")


def build(cards_dir: str = CARDS_DIR, db_path: str = DEFAULT_DB) -> dict:
    """(Re)build the index from the card files. Returns counts."""
    if db_path != ":memory:":
        os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
        if os.path.exists(db_path):
            os.remove(db_path)
    db = sqlite3.connect(db_path)
    db.executescript(SCHEMA)
    cards, books = [], {}
    for path in sorted(glob.glob(os.path.join(cards_dir, "*.json"))):
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
        b = doc["book"]
        books.setdefault(b["id"], {"title": b["title"], "author": b.get("author", ""), "n": 0})
        for c in doc["cards"]:
            if not c.get("id") or not c.get("title"):
                continue
            c["book"] = b["id"]
            c["tags"] = sorted({_tag(t) for t in c.get("tags", []) if _tag(t)})
            c["rules"] = [str(r) for r in c.get("rules", [])]
            c["related"] = [str(r) for r in c.get("related", [])]
            cards.append(c)
            books[b["id"]]["n"] += 1
    seen = set()
    cards = [c for c in cards if not (c["id"] in seen or seen.add(c["id"]))]
    for bid, b in books.items():
        db.execute("INSERT INTO books VALUES(?,?,?,?)", (bid, b["title"], b["author"], b["n"]))
    for c in cards:
        db.execute("INSERT INTO cards VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (c["id"], c["book"], c["title"], c.get("type", "concept"), c.get("summary", ""), json.dumps(c["rules"]),
                    json.dumps(c["tags"]), json.dumps(c["related"]), c.get("chapter", ""), str(c.get("pages", "")),
                    c.get("launch_relevance", "")))
        db.execute("INSERT INTO cards_fts VALUES(?,?,?,?,?,?,?)",
                   (c["id"], c["title"], " ".join(t.replace("-", " ") for t in c["tags"]), c.get("summary", ""),
                    " ".join(c["rules"]), c.get("chapter", ""), c.get("launch_relevance", "")))
        db.executemany("INSERT INTO tags VALUES(?,?)", [(t, c["id"]) for t in c["tags"]])

    # --- edges
    edges = defaultdict(float)
    kinds = {}

    def add(a, b, kind, w):
        if a == b:
            return
        for k in ((a, b), (b, a)):
            if w > edges[k]:
                edges[k] = w
                kinds[k] = kind

    by_title = defaultdict(list)
    for c in cards:
        by_title[_norm(c["title"])].append(c["id"])
    titles = list(by_title)
    for c in cards:                                   # explicit references
        for r in c["related"]:
            n = _norm(r)
            hits = by_title.get(n) or [i for t in titles if n and len(n) > 4 and (n in t or t in n) for i in by_title[t]]
            for h in hits[:6]:
                add(c["id"], h, "related", 1.0)
    n_cards = max(len(cards), 1)
    tag_cards = defaultdict(list)
    for c in cards:
        for t in c["tags"]:
            tag_cards[t].append(c["id"])
    idf = {t: math.log(1 + n_cards / len(ids)) for t, ids in tag_cards.items()}
    tagset = {c["id"]: set(c["tags"]) for c in cards}
    for c in cards:                                   # weighted shared tags, top neighbours only
        score = Counter()
        for t in c["tags"]:
            if len(tag_cards[t]) > 0.25 * n_cards:
                continue
            for other in tag_cards[t]:
                if other != c["id"]:
                    score[other] += idf[t]
        denom = sum(idf[t] for t in c["tags"]) or 1.0
        for other, s in score.most_common(8):
            union = sum(idf[t] for t in tagset[c["id"]] | tagset[other]) or denom
            w = s / union
            if w >= 0.2:
                add(c["id"], other, "tags", round(0.9 * w, 3))
    by_ch = defaultdict(list)
    for c in cards:
        by_ch[(c["book"], c.get("chapter", ""))].append(c["id"])
    for ids in by_ch.values():                        # chapter chain
        for a, b in zip(ids, ids[1:]):
            add(a, b, "chapter", 0.3)
    db.executemany("INSERT INTO edges VALUES(?,?,?,?)", [(a, b, kinds[(a, b)], w) for (a, b), w in edges.items()])
    db.commit()
    db.close()
    return {"books": len(books), "cards": len(cards), "tags": len(tag_cards), "edges": len(edges) // 2}


def ingest_pages(book_id: str, text_path: str, db_path: str = DEFAULT_DB) -> int:
    """Optional local full-text layer: pages of a book you own (form-feed separated
    text from `pdftotext -layout`). Stays in data/, which is not committed."""
    db = sqlite3.connect(db_path)
    db.execute("DELETE FROM pages WHERE book=?", (book_id,))
    db.execute("DELETE FROM pages_fts WHERE book=?", (book_id,))
    with open(text_path, encoding="utf-8", errors="replace") as fh:
        pages = fh.read().split("\f")
    for i, t in enumerate(pages, 1):
        if t.strip():
            db.execute("INSERT INTO pages VALUES(?,?,?)", (book_id, i, t))
            db.execute("INSERT INTO pages_fts VALUES(?,?,?)", (book_id, i, t))
    db.commit()
    db.close()
    return len(pages)


class KnowledgeBase:
    def __init__(self, db_path: str = DEFAULT_DB):
        if db_path != ":memory:" and not os.path.exists(db_path):
            build(db_path=db_path)
        self.db = sqlite3.connect(db_path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row

    # ---- helpers
    @staticmethod
    def _query(q: str) -> str:
        for ar, en in sorted(AR.items(), key=lambda kv: -len(kv[0])):
            if ar in q:
                q = q.replace(ar, f" {en} ")
        terms = [t for t in re.findall(r"[A-Za-z0-9]+", q.lower()) if len(t) > 1]
        stop = {"the", "of", "and", "to", "in", "is", "for", "on", "how", "what", "when", "with", "do", "an", "at", "it"}
        terms = [t for t in terms if t not in stop] or terms
        return " OR ".join(f'"{t}"' for t in dict.fromkeys(terms))

    def _card(self, row) -> dict:
        d = dict(row)
        for k in ("rules", "tags", "related"):
            d[k] = json.loads(d[k])
        return d

    # ---- API
    def stats(self) -> dict:
        one = lambda q: self.db.execute(q).fetchone()[0]
        return {"books": [dict(r) for r in self.db.execute("SELECT * FROM books")],
                "cards": one("SELECT count(*) FROM cards"), "edges": one("SELECT count(*) FROM edges") // 2,
                "tags": one("SELECT count(DISTINCT tag) FROM tags"), "pages": one("SELECT count(*) FROM pages")}

    def card(self, card_id: str) -> dict | None:
        r = self.db.execute("SELECT * FROM cards WHERE id=?", (card_id,)).fetchone()
        return self._card(r) if r else None

    def search(self, query: str, k: int = 8, book: str | None = None, type: str | None = None,
               tag: str | None = None, expand: bool = True) -> list:
        """Ranked cards. With expand=True, graph neighbours of the best hits are
        blended in so related ideas from other books surface too."""
        fq = self._query(query)
        scores = {}
        if fq:
            rows = self.db.execute(
                "SELECT id, bm25(cards_fts, 0, 8.0, 5.0, 2.0, 2.0, 1.0, 1.5) AS s FROM cards_fts WHERE cards_fts MATCH ? ORDER BY s LIMIT 40",
                (fq,)).fetchall()
            if rows:
                best = -rows[0]["s"] or 1.0
                scores = {r["id"]: (-r["s"]) / best for r in rows}
        if expand and scores:
            for cid, s in sorted(scores.items(), key=lambda kv: -kv[1])[:5]:
                for e in self.db.execute("SELECT dst, weight FROM edges WHERE src=?", (cid,)):
                    scores[e["dst"]] = max(scores.get(e["dst"], 0.0), 0.0) + 0.25 * s * e["weight"]
        out = []
        for cid, s in sorted(scores.items(), key=lambda kv: -kv[1]):
            c = self.card(cid)
            if not c or (book and c["book"] != book) or (type and c["type"] != type) or (tag and _tag(tag) not in c["tags"]):
                continue
            c["score"] = round(s, 3)
            out.append(c)
            if len(out) >= k:
                break
        return out

    def related(self, card_id: str, k: int = 8) -> list:
        rows = self.db.execute("SELECT dst, kind, weight FROM edges WHERE src=? ORDER BY weight DESC LIMIT ?", (card_id, k))
        out = []
        for r in rows:
            c = self.card(r["dst"])
            if c:
                out.append({"id": c["id"], "title": c["title"], "book": c["book"], "link": r["kind"], "weight": r["weight"],
                            "summary": c["summary"]})
        return out

    def by_tag(self, tag: str, k: int = 30) -> list:
        rows = self.db.execute("SELECT c.* FROM cards c JOIN tags t ON t.card=c.id WHERE t.tag=? LIMIT ?", (_tag(tag), k))
        return [self._card(r) for r in rows]

    def topics(self, k: int = 60) -> list:
        return [(r[0], r[1]) for r in self.db.execute("SELECT tag, count(*) n FROM tags GROUP BY tag ORDER BY n DESC LIMIT ?", (k,))]

    def path(self, a: str, b: str, max_depth: int = 4) -> list:
        """Shortest chain of cards linking two cards (how two ideas connect)."""
        prev, frontier = {a: None}, [a]
        for _ in range(max_depth):
            nxt = []
            for n in frontier:
                for e in self.db.execute("SELECT dst FROM edges WHERE src=? ORDER BY weight DESC", (n,)):
                    if e["dst"] not in prev:
                        prev[e["dst"]] = n
                        nxt.append(e["dst"])
                        if e["dst"] == b:
                            chain, cur = [], b
                            while cur:
                                chain.append(cur)
                                cur = prev[cur]
                            return [{"id": i, "title": self.card(i)["title"]} for i in reversed(chain)]
            frontier = nxt
        return []

    def search_pages(self, query: str, k: int = 5) -> list:
        fq = self._query(query)
        if not fq:
            return []
        rows = self.db.execute("SELECT book, page, snippet(pages_fts, 2, '[', ']', ' … ', 40) AS snip FROM pages_fts "
                               "WHERE pages_fts MATCH ? ORDER BY bm25(pages_fts) LIMIT ?", (fq, k))
        return [dict(r) for r in rows]

    def playbook_for(self, report, k: int = 4) -> list:
        """Cards relevant to a score report: what the books say about the
        situation this token is in (used to annotate alerts)."""
        queries = []
        flags = " ".join(report.flags)
        dims = report.dimensions
        if report.passed:
            queries += ["breakout entry stop measured move target", "position sizing risk per trade stop loss"]
        if dims.get("sell_impact", 100) < 60 or "dump" in flags:
            queries.append("liquidity minimum exit slippage planned exit executable")
        if "cluster" in flags or dims.get("concentration", 100) < 60 or dims.get("clusters", 100) < 60:
            queries.append("float supply concentrated holders optimistic minority sets price")
        if "dev" in flags or "bundled" in flags or "launch_slot" in flags:
            queries.append("insider selling supply overhang lock-up new issue")
        if any(f.startswith("low_coverage") for f in report.flags):
            queries.append("uncertain probability wait do not trade unclear")
        if not queries:
            queries.append("low probability trade wait avoid trading")
        seen, out = set(), []
        for q in queries:
            for c in self.search(q, k=3, expand=False):
                if c["id"] not in seen and len(out) < k:
                    seen.add(c["id"])
                    out.append({"id": c["id"], "title": c["title"], "book": c["book"], "rules": c["rules"][:2]})
        return out
