from __future__ import annotations

import json
import time
import urllib.error
import urllib.request


class ConnectorError(Exception):
    pass


class RateLimiter:
    """Minimum spacing between calls to one host."""

    def __init__(self, min_interval: float):
        self.min_interval = min_interval
        self._last = 0.0

    def wait(self) -> None:
        gap = self.min_interval - (time.monotonic() - self._last)
        if gap > 0:
            time.sleep(gap)
        self._last = time.monotonic()


def request_json(url: str, *, data=None, headers=None, timeout: float = 20.0,
                 retries: int = 3, backoff: float = 1.5, limiter: RateLimiter | None = None):
    """GET/POST JSON with retry on 429/5xx and transient network errors."""
    body = json.dumps(data).encode() if data is not None else None
    hdrs = {"accept": "application/json", "user-agent": "launchguard/0.1"}
    if body:
        hdrs["content-type"] = "application/json"
    hdrs.update(headers or {})
    last = None
    for attempt in range(retries + 1):
        if limiter:
            limiter.wait()
        try:
            req = urllib.request.Request(url, data=body, headers=hdrs)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}"
            if e.code not in (429, 500, 502, 503, 504):
                raise ConnectorError(f"{url}: {last}") from e
            delay = float(e.headers.get("Retry-After") or backoff * (2 ** attempt))
        except (urllib.error.URLError, TimeoutError, ConnectionError, json.JSONDecodeError) as e:
            last = repr(e)
            delay = backoff * (2 ** attempt)
        if attempt < retries:
            time.sleep(min(delay, 20.0))
    raise ConnectorError(f"{url}: {last} after {retries + 1} attempts")
