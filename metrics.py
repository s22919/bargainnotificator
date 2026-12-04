"""Prometheus metrics and a health endpoint.

The HTTP server starts only when BARGAIN_METRICS_PORT is set (it is in the container image), so running the
bot locally on Windows doesn't open any port. Endpoints:
  /metrics  - Prometheus metrics
  /healthz  - 200 while the main loop keeps making steps, 503 when it has been stuck for too long
              (used by the Kubernetes liveness probe)"""
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

PREFIX = "bargain"

OFFERS_FETCHED = Counter(f"{PREFIX}_offers_fetched_total", "Offers downloaded from listing pages", ["site", "category"])
OFFERS_FRESH = Counter(f"{PREFIX}_offers_fresh_total", "New, recent offers that were evaluated", ["site", "category"])
ALERTS = Counter(f"{PREFIX}_alerts_total", "Discord alerts sent", ["site", "category", "tier"])
ALERT_FAILURES = Counter(f"{PREFIX}_alert_failures_total", "Discord alerts that failed to send")
FETCH_ERRORS = Counter(f"{PREFIX}_fetch_errors_total", "Failed page fetches", ["site", "kind"])
SITE_UP = Gauge(f"{PREFIX}_site_up", "1 when the last fetch from the site succeeded", ["site"])
STEP_DURATION = Histogram(f"{PREFIX}_step_duration_seconds", "Time to check one category", ["category"],
                          buckets=(1, 2, 5, 10, 20, 30, 60, 120, 300))
LAST_STEP = Gauge(f"{PREFIX}_last_step_timestamp_seconds", "Unix time of the last finished step")
EBAY_REQUESTS_TODAY = Gauge(f"{PREFIX}_ebay_requests_today", "eBay API calls made today (daily quota 5000)")
PRICE_HISTORY = Gauge(f"{PREFIX}_price_history_offers", "Offers in the learned price history (last 90 days)")
TRACKED_ITEMS = Gauge(f"{PREFIX}_tracked_items", "Active item rows per category", ["category"])

# the liveness probe fails when no step has finished for this long (steps are 30 s, 2 min at night)
STUCK_AFTER_SECONDS = 15 * 60
_last_step = {"time": time.time()}  # counted from startup until the first step finishes


def step_done(category: str, seconds: float) -> None:
    now = time.time()
    _last_step["time"] = now
    LAST_STEP.set(now)
    STEP_DURATION.labels(category).observe(seconds)


def healthy() -> bool:
    return time.time() - _last_step["time"] < STUCK_AFTER_SECONDS


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path.startswith("/metrics"):
            body, status, kind = generate_latest(), 200, CONTENT_TYPE_LATEST
        elif self.path.startswith("/healthz"):
            ok = healthy()
            body, status, kind = (b"ok" if ok else b"stuck"), (200 if ok else 503), "text/plain"
        else:
            body, status, kind = b"not found", 404, "text/plain"
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args) -> None:  # scrapes every 30 s would flood the log
        pass


def start_server() -> int | None:
    """Starts the metrics server in a background thread if BARGAIN_METRICS_PORT is set. Returns the port."""
    port = os.environ.get("BARGAIN_METRICS_PORT")
    if not port:
        return None
    server = ThreadingHTTPServer(("0.0.0.0", int(port)), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return int(port)
