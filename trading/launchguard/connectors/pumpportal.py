"""PumpPortal WebSocket connector: live stream of newly created pump.fun tokens.

Optional: needs the `websockets` package. Runs in a background thread and keeps
a rolling window of recent launches for the radar to follow up on."""
from __future__ import annotations

import asyncio
import json
import threading
import time

URL = "wss://pumpportal.fun/api/data"


class NewTokenStream:
    def __init__(self, max_age_min: float = 40.0, first_check_min: float = 4.0, recheck_min: float = 4.0):
        self.max_age, self.first_check, self.recheck = max_age_min * 60, first_check_min * 60, recheck_min * 60
        self.tokens = {}          # mint -> {"ts", "dev", "symbol", "next_check"}
        self.received = 0
        self.errors = 0
        self._lock = threading.Lock()
        self._thread = None

    def start(self) -> bool:
        try:
            import websockets  # noqa: F401
        except ImportError:
            return False
        self._thread = threading.Thread(target=lambda: asyncio.run(self._run()), daemon=True)
        self._thread.start()
        return True

    async def _run(self):
        import websockets
        while True:
            try:
                async with websockets.connect(URL, ping_interval=20) as ws:
                    await ws.send(json.dumps({"method": "subscribeNewToken"}))
                    async for raw in ws:
                        self._on_message(json.loads(raw))
            except Exception:
                self.errors += 1
                await asyncio.sleep(5)

    def _on_message(self, m: dict) -> None:
        if m.get("txType") != "create" or not m.get("mint"):
            return
        now = time.time()
        with self._lock:
            self.received += 1
            self.tokens[m["mint"]] = {"ts": now, "dev": m.get("traderPublicKey"), "symbol": m.get("symbol", "?"),
                                      "next_check": now + self.first_check}

    def due(self, limit: int = 240) -> list:
        """Mints whose follow-up check is due (newest first); expired ones are dropped."""
        now = time.time()
        with self._lock:
            for k in [k for k, v in self.tokens.items() if now - v["ts"] > self.max_age]:
                del self.tokens[k]
            ready = sorted((k for k, v in self.tokens.items() if v["next_check"] <= now),
                           key=lambda k: -self.tokens[k]["ts"])[:limit]
            for k in ready:
                self.tokens[k]["next_check"] = now + self.recheck
            return ready

    def drop(self, mint: str) -> None:
        with self._lock:
            self.tokens.pop(mint, None)
