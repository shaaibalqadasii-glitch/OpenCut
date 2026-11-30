"""SQLite persistence: alerts, score reports, paper account ledger."""
from __future__ import annotations

import json
import os
import sqlite3
import time

DEFAULT_DB = os.environ.get("LAUNCHGUARD_DB", os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "launchguard.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS seen(mint TEXT PRIMARY KEY, symbol TEXT, first_ts REAL, first_mcap REAL, status TEXT, reasons TEXT);
CREATE TABLE IF NOT EXISTS reports(id INTEGER PRIMARY KEY, mint TEXT, symbol TEXT, ts REAL, score REAL, passed INT, body TEXT);
CREATE TABLE IF NOT EXISTS account(id INTEGER PRIMARY KEY CHECK(id=1), start_cash REAL, cash REAL, realized REAL, fees REAL, created REAL);
CREATE TABLE IF NOT EXISTS positions(mint TEXT PRIMARY KEY, symbol TEXT, qty REAL, cost_usd REAL, entry_price REAL, entry_ts REAL,
  stop_price REAL, peak_price REAL, last_price REAL, took_partial INT DEFAULT 0, score REAL);
CREATE TABLE IF NOT EXISTS trades(id INTEGER PRIMARY KEY, ts REAL, mint TEXT, symbol TEXT, side TEXT, qty REAL, price REAL,
  usd REAL, fee REAL, pnl REAL, reason TEXT);
CREATE TABLE IF NOT EXISTS equity(ts REAL, equity REAL, cash REAL, open_positions INT);
"""


def connect(path: str | None = None) -> sqlite3.Connection:
    path = path or DEFAULT_DB
    if path != ":memory:":
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    return db


def mark_seen(db, mint, symbol, mcap, status, reasons=()):
    db.execute("INSERT INTO seen VALUES(?,?,?,?,?,?) ON CONFLICT(mint) DO UPDATE SET status=excluded.status, reasons=excluded.reasons",
               (mint, symbol, time.time(), mcap, status, ",".join(reasons)))
    db.commit()


def status_of(db, mint):
    r = db.execute("SELECT status FROM seen WHERE mint=?", (mint,)).fetchone()
    return r["status"] if r else None


def save_report(db, report) -> None:
    db.execute("INSERT INTO reports(mint,symbol,ts,score,passed,body) VALUES(?,?,?,?,?,?)",
               (report.mint, report.symbol, report.ts, report.score, int(report.passed), json.dumps(report.to_dict())))
    db.commit()


def latest_reports(db, limit=20):
    return [json.loads(r["body"]) for r in db.execute("SELECT body FROM reports ORDER BY id DESC LIMIT ?", (limit,))]
