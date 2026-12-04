"""HTTP requests with block protection: a separate rate limit and back-off for each site."""
import random
import threading
import time
from urllib.parse import urlparse

from curl_cffi import requests

# status codes sites use to say "too many requests" / "you look like a bot"
BLOCK_STATUSES = {403, 429, 503}
MAX_BLOCK_SECONDS = 2 * 60 * 60

settings = {
    "pause_min": 2.0,      # random pause between requests to the same site
    "pause_max": 5.0,
    "block_minutes": 5.0,  # first pause after a block, then 2x, 4x...
}


class Blocked(Exception):
    """The site has temporarily blocked us - don't query it until `until`."""

    def __init__(self, host: str, until: float):
        self.host, self.until = host, until
        super().__init__(f"{host} blokuje zapytania, przerwa do {time.strftime('%H:%M:%S', time.localtime(until))}")


class _Host:
    def __init__(self):
        # browser-like TLS session (curl_cffi); OLX rejects plain HTTP clients with 403
        self.session = requests.Session(impersonate="chrome")
        self.lock = threading.Lock()
        self.next_allowed = 0.0
        self.blocked_until = 0.0
        self.strikes = 0


_hosts: dict[str, _Host] = {}
_hosts_lock = threading.Lock()


def _host(name: str) -> _Host:
    with _hosts_lock:
        return _hosts.setdefault(name, _Host())


def _retry_after(resp) -> float:
    try:
        return float(resp.headers.get("retry-after", 0))
    except ValueError:
        return 0.0


def get(url: str, params: dict | None = None, wait_if_blocked: bool = False, headers: dict | None = None):
    """Rate-limited GET. When blocked, raises Blocked (or waits, if wait_if_blocked)."""
    name = urlparse(url).netloc
    host = _host(name)
    with host.lock:  # one site = one request at a time
        while True:
            now = time.time()
            if host.blocked_until > now:
                if not wait_if_blocked:
                    raise Blocked(name, host.blocked_until)
                print(f"    {name}: blokada, czekam do {time.strftime('%H:%M:%S', time.localtime(host.blocked_until))}")
                time.sleep(host.blocked_until - now)
                continue
            if host.next_allowed > now:
                time.sleep(host.next_allowed - now)

            resp = host.session.get(url, params=params, headers=headers, timeout=30)
            host.next_allowed = time.time() + random.uniform(settings["pause_min"], settings["pause_max"])

            if resp.status_code in BLOCK_STATUSES:
                # back-off: a longer pause after each consecutive block
                host.strikes += 1
                pause = settings["block_minutes"] * 60 * 2 ** (host.strikes - 1)
                host.blocked_until = time.time() + min(max(pause, _retry_after(resp)), MAX_BLOCK_SECONDS)
                if not wait_if_blocked:
                    raise Blocked(name, host.blocked_until)
                continue

            host.strikes = 0
            resp.raise_for_status()
            return resp
