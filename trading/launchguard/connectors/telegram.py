"""Telegram alert connector. Disabled unless TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are set."""
from __future__ import annotations

import os

from .http import request_json


def enabled() -> bool:
    return bool(os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID"))


def format_alert(report: dict) -> str:
    m = report["metrics"]
    dims = "  ".join(f"{k[:4]}:{v:.0f}" for k, v in report["dimensions"].items())
    return (f"{'PASS' if report['passed'] else 'WATCH'} ${report['symbol']}  ORB {report['score']:.0f}/100\n"
            f"{dims}\n"
            f"top10 {m['top10_pct']}% | cluster {m['largest_cluster_pct']}% | dump impact -{m['block_dump_decline']:.0%}\n"
            f"flags: {', '.join(report['flags']) or 'none'}\n{report['mint']}")


def send(text: str) -> bool:
    if not enabled():
        return False
    token, chat = os.environ["TELEGRAM_BOT_TOKEN"], os.environ["TELEGRAM_CHAT_ID"]
    request_json(f"https://api.telegram.org/bot{token}/sendMessage", data={"chat_id": chat, "text": text})
    return True
