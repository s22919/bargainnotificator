"""Bargainnotificator - watches for new offers on OLX, Allegro Lokalnie and eBay and sends alerts to Discord."""
import configparser
import itertools
import logging
import random
import signal
import sys
import threading
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

import discord_webhook
import ebay
import http_client
import metrics
import prices
import report
import storage
from bundles import Bundle, bundle_parts, find_bundle, find_pc, pc_parts
from categories import PCS, canonical, canonical_folder
from items import Search, load_all_searches, normalize, offer_text, starts_word
from scrapers import ALLEGRO, EBAY, OLX, category_feed_url, fetch_offers

BASE_DIR = storage.BASE_DIR
CONFIG_PATH = storage.CONFIG_PATH
SEEN_PATH = storage.DATA_DIR / "widziane.json"
LOG_PATH = storage.DATA_DIR / "bot.log"
MAX_SEEN_PER_SEARCH = 1000
MAX_SEEN_EBAY = 5000  # one list for all eBay marketplaces (200 offers from each)
YES = {"tak", "t", "1", "yes", "y", "true"}
# category order in the cycle; other CSV files go last, alphabetically
CATEGORY_ORDER = ["gpu", "cpu", "ram", "motherboard", "drives", "psu", "case", "cooling"]
# sent offers by (site, seller, title, price) - a business can post 8 identical listings
SERIES_KEY = "serie"
# after this many minutes of nothing but errors from a site, a warning goes to Discord
ALERT_AFTER = timedelta(minutes=15)

_seen_lock = threading.Lock()
logger = logging.getLogger("bargainnotificator")


def setup_logging() -> None:
    """Messages in the console window and in bot.log (up to 4 files of 5 MB - the oldest are deleted)."""
    logger.setLevel(logging.INFO)
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(logging.Formatter("[%(asctime)s] %(message)s", "%H:%M:%S"))
    logger.addHandler(console)
    try:
        file = RotatingFileHandler(LOG_PATH, maxBytes=5 * 2**20, backupCount=3, encoding="utf-8")
        file.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%Y-%m-%d %H:%M:%S"))
        logger.addHandler(file)
    except OSError as e:
        logger.info(f"UWAGA: nie mogę pisać do {LOG_PATH.name}: {e}")


def log(msg: str) -> None:
    if logger.handlers:
        logger.info(msg)
    else:  # module used without setup_logging (e.g. in tests)
        print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def _yes(cfg: configparser.ConfigParser, section: str, option: str, default: str) -> bool:
    return cfg.get(section, option, fallback=default).strip().lower() in YES


def load_config() -> dict:
    cfg = configparser.ConfigParser()
    cfg.read(CONFIG_PATH, encoding="utf-8")
    return {
        "webhook_url": cfg.get("discord", "webhook_url", fallback="").strip(),
        "alerts": _yes(cfg, "discord", "ostrzezenia_o_awariach", "tak"),
        "report": _yes(cfg, "discord", "raport_brakujacych_modeli", "tak"),
        "categories_dir": canonical_folder(cfg.get("sprawdzanie", "folder_kategorii", fallback="categories")) or "categories",
        "interval": cfg.getfloat("sprawdzanie", "co_ile_sekund_kolejna_kategoria", fallback=30),
        "night_from": cfg.getint("sprawdzanie", "tryb_nocny_od", fallback=1),
        "night_to": cfg.getint("sprawdzanie", "tryb_nocny_do", fallback=7),
        "night_interval": cfg.getfloat("sprawdzanie", "co_ile_sekund_kolejna_kategoria_w_nocy", fallback=120),
        "priority": [canonical(c) for c in cfg.get("sprawdzanie", "czesciej_sprawdzane",
                                                    fallback="pcs, gpu, cpu, ram").split(",") if c.strip()],
        "priority_ratio": cfg.getfloat("sprawdzanie", "ile_razy_czesciej", fallback=3),
        "max_gap": timedelta(minutes=cfg.getfloat("sprawdzanie", "max_przerwa_kategorii_minut", fallback=15)),
        "pause_min": cfg.getfloat("sprawdzanie", "przerwa_min_sekund", fallback=2),
        "pause_max": cfg.getfloat("sprawdzanie", "przerwa_max_sekund", fallback=5),
        "block_minutes": cfg.getfloat("sprawdzanie", "przerwa_po_blokadzie_minut", fallback=5),
        "notify_existing": _yes(cfg, "sprawdzanie", "powiadamiaj_o_istniejacych_na_starcie", "nie"),
        "olx_max_age": timedelta(minutes=cfg.getfloat("sprawdzanie", "olx_max_wiek_oferty_minut", fallback=120)),
        "min_share": cfg.getfloat("ceny", "minimalna_cena_procent", fallback=25) / 100,
        "margin": cfg.getfloat("ceny", "docelowa_marza_procent", fallback=30) / 100,
        "deal_share": cfg.getfloat("ceny", "okazja_procent_uzywanej", fallback=80) / 100,
        "ebay_client_id": cfg.get("ebay", "client_id", fallback="").strip(),
        "ebay_client_secret": cfg.get("ebay", "client_secret", fallback="").strip(),
        "ebay_markets": [m.strip().upper() for m in cfg.get("ebay", "rynki", fallback="").split(",") if m.strip()],
        "ebay_daily_limit": cfg.getint("ebay", "limit_dzienny", fallback=4500),
        "ebay_import_vat": cfg.getfloat("ebay", "vat_importowy_procent", fallback=23) / 100,
        "ebay_customs_fee": cfg.getfloat("ebay", "oplata_za_odprawe_zl", fallback=30),
        "ebay_fx_margin": cfg.getfloat("ebay", "marza_kursowa_procent", fallback=2) / 100,
    }


def apply_settings(config: dict) -> None:
    http_client.settings.update(
        pause_min=config["pause_min"],
        pause_max=max(config["pause_min"], config["pause_max"]),
        block_minutes=config["block_minutes"],
    )
    ebay.settings.update(
        client_id=config["ebay_client_id"],
        client_secret=config["ebay_client_secret"],
        daily_limit=config["ebay_daily_limit"],
        import_vat=config["ebay_import_vat"],
        customs_fee=config["ebay_customs_fee"],
        fx_margin=config["ebay_fx_margin"],
    )
    if config["ebay_markets"]:
        ebay.settings["markets"] = config["ebay_markets"]
    prices.settings.update(min_share=config["min_share"], margin=config["margin"])
    discord_webhook.settings.update(deal_share=config["deal_share"])


def is_night(config: dict) -> bool:
    hour, start, end = datetime.now().hour, config["night_from"], config["night_to"]
    if start == end:
        return False
    return start <= hour < end if start < end else hour >= start or hour < end


def load_seen() -> dict[str, list[str]]:
    return storage.read_json(SEEN_PATH, {})


def save_seen(seen: dict[str, list[str]]) -> None:
    with _seen_lock:
        try:
            storage.write_json(SEEN_PATH, seen)
        except OSError as e:
            log(f"Nie udało się zapisać {SEEN_PATH.name}: {e}")


def message(config: dict, text: str, embed: dict | None = None) -> None:
    """A message without @everyone (warnings, report)."""
    log(text)
    if not config["webhook_url"]:
        return
    try:
        discord_webhook.post(config["webhook_url"], text, embed)
    except Exception as e:
        log(f"  Błąd wysyłania na Discorda: {e}")


class Health:
    """Tracks whether the sites respond. After 15 minutes of nothing but errors from one site it sends a
    warning (without @everyone), and when the site comes back - a message that it works again."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.failing: dict[str, tuple[datetime, str]] = {}
        self.alerted: set[str] = set()

    def ok(self, site: str, config: dict) -> None:
        metrics.SITE_UP.labels(site).set(1)
        with self.lock:
            failure = self.failing.pop(site, None)
            alerted = site in self.alerted
            self.alerted.discard(site)
        if failure and alerted and config["alerts"]:
            minutes = round((datetime.now() - failure[0]).total_seconds() / 60)
            message(config, f"✅ {discord_webhook.SITE_NAMES.get(site, site)} znowu działa (przerwa {minutes} min).")

    def fail(self, site: str, error: str, config: dict) -> None:
        metrics.SITE_UP.labels(site).set(0)
        now = datetime.now()
        with self.lock:
            since = self.failing.get(site, (now, ""))[0]
            self.failing[site] = (since, error)
            alert = now - since >= ALERT_AFTER and site not in self.alerted
            if alert:
                self.alerted.add(site)
        if alert and config["alerts"]:
            message(config, f"⚠️ {discord_webhook.SITE_NAMES.get(site, site)} nie działa od {since:%H:%M} - ostatni błąd: "
                            f"{error[:300]}. Bot próbuje dalej sam.")


health = Health()


def group_searches(searches: list[Search], ebay_market: str = "") -> dict[str, list[Search]]:
    """Groups items by the page to download: the newest listings of the whole marketplace category, then
    matched against every item. A custom URL in `szukaj` is fetched separately.
    eBay: the category on one marketplace (e.g. EBAY_DE) - marketplaces change from step to step."""
    groups: dict[str, list[Search]] = {}
    for search in searches:
        link = search.query.startswith("http")
        if search.site == EBAY:
            if not ebay.configured() or link:
                continue
            urls = ebay.feed_urls(search.category, ebay_market) or [search.url]
        else:
            urls = [None if link else category_feed_url(search.site, search.category)]
        for url in urls:
            groups.setdefault(f"{search.site}|{url or search.url}", []).append(search)
    return groups


def seen_key(key: str) -> str:
    """eBay: one memory for all marketplaces (the same offer may show up on several), so without the market after #."""
    return key.partition("#")[0]


def bundle_sent(site: str, offer_id: str, seen: dict[str, list[str]], mark: bool = False) -> bool:
    """A bundle can appear in several fetched categories at once (e.g. Allegro: "all components"), so we
    remember separately which ones we have already alerted about. mark=True records the offer as sent."""
    key = f"zestawy|{site}"
    with _seen_lock:
        if mark:
            seen[key] = ([offer_id] + seen.get(key, []))[:MAX_SEEN_PER_SEARCH]
        return offer_id in seen.get(key, [])


def series_sent(offer, seen: dict[str, list[str]], mark: bool = False) -> bool:
    """The same offer posted several times by one seller - we only alert about the first one."""
    key = "|".join([offer.site, offer.seller or offer.location, normalize(offer.title), str(offer.price)])
    with _seen_lock:
        if mark:
            seen[SERIES_KEY] = ([key] + seen.get(SERIES_KEY, []))[:3 * MAX_SEEN_PER_SEARCH]
        return key in seen.get(SERIES_KEY, [])


def notify(config: dict, log_line: str, send) -> bool:
    """Logs the offer and sends the alert. False = sending failed (we'll retry in the next cycle)."""
    log(log_line)
    if not config["webhook_url"]:
        return True
    try:
        send()
        return True
    except Exception as e:
        metrics.ALERT_FAILURES.inc()
        log(f"  Błąd wysyłania na Discorda (spróbuję ponownie): {e}")
        return False


def notify_bundle(bundle: Bundle, offer, site: str, seen: dict[str, list[str]], config: dict) -> bool:
    """Alert about a bundle or a PC. False = sending failed."""
    if not bundle.matches(offer) or bundle_sent(site, offer.id, seen) or series_sent(offer, seen):
        return True
    names = " + ".join(p.name for p in bundle.parts)
    line = (f"  {bundle.kind.upper()} {names}: {offer.title} | {discord_webhook.format_price(offer.price)}"
            f" ({discord_webhook.bundle_headline(bundle, offer)}) | {offer.url}")
    if not notify(config, line, lambda: discord_webhook.send_bundle(config["webhook_url"], bundle, offer)):
        return False
    bundle_sent(site, offer.id, seen, mark=True)
    series_sent(offer, seen, mark=True)
    category = PCS if bundle.kind == "komputer" else "bundle"
    metrics.ALERTS.labels(site, category, discord_webhook.tier(offer.price, bundle.used_value)).inc()
    return True


def missing_model(site: str, searches: list[Search], text: str) -> bool:
    """Whether the offer looks like a model that isn't in the category file (for the missing-models report).
    No for: eBay offers (foreign languages, part numbers), Allegro Lokalnie drives (that list is all PC
    components) and offers of a known model rejected by exclusions (e.g. "uszkodzona" = damaged)."""
    if site == EBAY or site == ALLEGRO and searches[0].category == "drives":
        return False
    return not any(all(starts_word(word, text) for word in s.required) for s in searches)


def handle_offer(offer, site: str, searches: list[Search], seen: dict[str, list[str]], config: dict, parts: list,
                 pcs: list | None) -> bool:
    """Values one new offer and possibly sends an alert. False = sending failed (we'll retry)."""
    if pcs is not None:
        pc = find_pc(offer, pcs)
        return notify_bundle(pc, offer, site, seen, config) if pc else True
    # a bundle of several items (e.g. CPU + RAM): compared with the sum of the parts, not with a single item
    bundle = find_bundle(offer, parts)
    if bundle:
        return notify_bundle(bundle, offer, site, seen, config)
    text = offer_text(offer)
    matching = [s for s in searches if s.describes(offer, text)]
    if not matching:
        if searches and config["report"] and missing_model(site, searches, text):
            report.note_unmatched(searches[0].category, offer)
        return True
    # the offer matches several rows (e.g. the generic "RAM DDR5 32GB" and a specific model) - the most specific wins
    search = max(matching, key=lambda s: len(s.required))
    if site != EBAY:  # prices from Polish sites teach the bot the typical used price
        prices.record(search, offer)
    if not search.matches(offer, text) or series_sent(offer, seen):
        return True
    line = (f"  NOWA [{search.category}] {search.name}: {offer.title} | {discord_webhook.format_price(offer.price)}"
            f" ({discord_webhook.headline(search, offer)}) | {offer.url}")
    if not notify(config, line, lambda: discord_webhook.send(config["webhook_url"], search, offer)):
        return False
    series_sent(offer, seen, mark=True)
    metrics.ALERTS.labels(site, search.category, discord_webhook.tier(offer.price, search.estimated_price)).inc()
    return True


def check_group(key: str, searches: list[Search], seen: dict[str, list[str]], config: dict, parts: list,
                pcs: list | None = None, stats: dict | None = None) -> None:
    """Downloads one page of offers and alerts about new matching ones. pcs = parts for valuing complete PCs
    (a page from the "desktop computers" category) - then every offer is valued as the sum of its parts."""
    site, url = key.split("|", 1)
    category = PCS if pcs is not None else searches[0].category if searches else ""
    offers = fetch_offers(site, url)
    metrics.OFFERS_FETCHED.labels(site, category).inc(len(offers))
    # an empty page of a whole category is a failure (e.g. the page layout changed); a custom URL may have 0 results
    feed = pcs is not None or bool(searches) and url == category_feed_url(site, searches[0].category)
    if not offers and feed and site in (OLX, ALLEGRO):
        raise ValueError("strona kategorii bez ofert (zmieniła się budowa strony?)")
    key = seen_key(key)
    with _seen_lock:
        first_time = key not in seen
        known = set(seen.get(key, []))
    new_offers = [o for o in offers if o.id not in known]

    if first_time:
        what = f"[{PCS}] {site}" if pcs is not None else f"[{searches[0].category}] {site} ({len(searches)} przedmiotów)"
        log(f"{what}: pierwsze sprawdzenie, zapamiętano {len(offers)} ofert")

    now = datetime.now(timezone.utc)
    failed = set()
    fresh = 0
    for offer in new_offers:
        # first check: OLX and eBay give the listing date, so we alert about offers from the last 2 h
        # (filter below); Allegro Lokalnie has no date - there we only remember the current offers
        if first_time and not config["notify_existing"] and offer.created is None:
            continue
        # OLX pushes refreshed and promoted old listings to the top - we skip them by listing date (same for eBay)
        if offer.site in (OLX, EBAY) and offer.created and now - offer.created > config["olx_max_age"]:
            continue
        fresh += 1
        if not handle_offer(offer, site, searches, seen, config, parts, pcs):
            failed.add(offer.id)
    metrics.OFFERS_FRESH.labels(site, category).inc(fresh)

    # newest first, so that trimming removes the oldest
    with _seen_lock:
        limit = MAX_SEEN_EBAY if site == EBAY else MAX_SEEN_PER_SEARCH
        seen[key] = ([o.id for o in new_offers if o.id not in failed] + seen.get(key, []))[:limit]
        if stats is not None:
            stats["fresh"] = stats.get("fresh", 0) + fresh


def check_site(groups: list[tuple[str, list[Search]]], seen: dict[str, list[str]], config: dict, parts: list,
               pcs: list | None = None, stats: dict | None = None) -> None:
    """Checks all searches of one site. When blocked, skips the site until the end of the step."""
    for key, searches in groups:
        site = key.split("|", 1)[0]
        try:
            check_group(key, searches, seen, config, parts, pcs, stats)
            health.ok(site, config)
        except http_client.Blocked as e:
            log(f"{e} - pomijam ten serwis w tym kroku")
            metrics.FETCH_ERRORS.labels(site, "blocked").inc()
            health.fail(site, str(e), config)
            return
        except Exception as e:
            label = searches[0].category if searches else PCS
            log(f"Błąd przy [{label}] ({site}): {e}")
            metrics.FETCH_ERRORS.labels(site, "error").inc()
            health.fail(site, str(e), config)
        save_seen(seen)


def category_paths(categories_dir: Path) -> list[Path]:
    paths = sorted(categories_dir.glob("*.csv"))
    rank = {name: i for i, name in enumerate(CATEGORY_ORDER)}
    return sorted(paths, key=lambda p: (rank.get(canonical(p.stem), len(rank)), p.stem))


@dataclass
class Prepared:
    """Rows from all categories with current prices, and parts for valuing bundles and PCs."""
    by_category: dict[str, list[Search]]
    parts: list
    pcs: list


_prepared: dict = {"stamp": None, "value": None}


def prepare(categories_dir: Path) -> Prepared:
    """Recomputed only after a CSV file changes or new prices are learned from offers (at most every 5 minutes)."""
    paths = category_paths(categories_dir)
    stamp = (tuple((p.name, p.stat().st_mtime_ns, p.stat().st_size) for p in paths), prices.version())
    if _prepared["stamp"] != stamp:
        searches = prices.apply(load_all_searches(categories_dir))
        by_category: dict[str, list[Search]] = {}
        for search in searches:
            by_category.setdefault(search.category, []).append(search)
        _prepared.update(stamp=stamp, value=Prepared(by_category, bundle_parts(searches), pc_parts(searches)))
        # one row is one Search per site - count each row once
        rows = Counter(s.category for s in {s.key: s for s in searches}.values())
        for category, count in rows.items():
            metrics.TRACKED_ITEMS.labels(category).set(count)
    return _prepared["value"]


def check_category(category: str, prepared: Prepared, seen: dict[str, list[str]], config: dict, ebay_market: str = "",
                   stats: dict | None = None) -> None:
    """Checks all items of one category - each site in its own thread (it has its own rate limit)."""
    by_site: dict[str, list] = {}
    for key, group in group_searches(prepared.by_category.get(category, []), ebay_market).items():
        by_site.setdefault(group[0].site, []).append((key, group))
    run_sites(by_site, seen, config, prepared.parts, None, stats)


def check_pcs(prepared: Prepared, seen: dict[str, list[str]], config: dict, ebay_market: str = "",
              stats: dict | None = None) -> None:
    """Complete PCs: the newest from the "desktop computers" category, valued as the sum of recognised parts."""
    by_site: dict[str, list] = {site: [(f"{site}|{category_feed_url(site, PCS)}", [])] for site in (OLX, ALLEGRO)}
    if ebay.configured():
        by_site[EBAY] = [(f"{EBAY}|{url}", []) for url in ebay.feed_urls(PCS, ebay_market)]
    run_sites(by_site, seen, config, [], prepared.pcs, stats)


def run_sites(by_site: dict[str, list], seen: dict[str, list[str]], config: dict, parts: list,
              pcs: list | None = None, stats: dict | None = None) -> None:
    """Each site in its own thread (it has its own rate limit)."""
    threads = []
    for groups in by_site.values():
        random.shuffle(groups)
        thread = threading.Thread(target=check_site, args=(groups, seen, config, parts, pcs, stats), daemon=True)
        thread.start()
        threads.append(thread)
    for thread in threads:
        while thread.is_alive():  # short joins, so that Ctrl+C works immediately
            thread.join(0.5)


OTHERS = "*others*"


class Queue:
    """Order of checking categories. Priority ones (by default pcs, gpu, cpu, ram) come up `ratio` times more
    often than each of the others. Among the others, those that get the most new offers go first - but none
    waits longer than max_gap."""
    FLOOR = 2 / 60  # even a quiet category is assumed to get about 2 new offers an hour

    def __init__(self) -> None:
        self.credit: dict[str, float] = {}
        self.last: dict[str, float] = {}
        self.rate: dict[str, float] = {}  # new offers per minute (average of recent checks)

    def next(self, categories: list[str], priority: list[str], ratio: float, max_gap: float, now: float) -> str:
        important = [c for c in categories if c in priority]
        others = [c for c in categories if c not in priority]
        if not self.last and important:  # always start with the first priority category (PCs)
            return important[0]
        weights = {c: ratio for c in important}
        if others:
            weights[OTHERS] = len(others)
        # smooth weighted round-robin: each slot accumulates its weight, the one with the largest credit wins
        for name, weight in weights.items():
            self.credit[name] = self.credit.get(name, 0.0) + weight
        order = [*important, *([OTHERS] if others else [])]
        pick = max(order, key=lambda name: (self.credit[name], -order.index(name)))
        self.credit[pick] -= sum(weights.values())
        if pick != OTHERS:
            return pick

        def urgency(category: str) -> tuple[bool, float]:
            waited = now - self.last.get(category, 0.0)
            return waited > max_gap, (self.rate.get(category, self.FLOOR) + self.FLOOR) * waited

        return max(others, key=urgency)

    def done(self, category: str, fresh: int, now: float) -> None:
        if category in self.last:
            per_minute = fresh / max((now - self.last[category]) / 60, 0.5)
            self.rate[category] = 0.7 * self.rate.get(category, per_minute) + 0.3 * per_minute
        self.last[category] = now


def _stop(signum, frame) -> None:
    """SIGTERM (e.g. Kubernetes stopping the pod) ends the bot like Ctrl+C, so the state is saved."""
    raise KeyboardInterrupt


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    signal.signal(signal.SIGTERM, _stop)
    storage.DATA_DIR.mkdir(parents=True, exist_ok=True)
    setup_logging()
    port = metrics.start_server()
    if port:
        log(f"Metryki Prometheus: http://0.0.0.0:{port}/metrics")
    config = load_config()
    if not config["webhook_url"]:
        log("UWAGA: brak webhook_url w config.ini - oferty będą tylko wypisywane w konsoli")
    seen = load_seen()
    apply_settings(config)
    prices.load()
    report.load()
    log("eBay: " + ("włączony, rynki " + ", ".join(ebay.settings["markets"]) if ebay.configured()
                    else "wyłączony (brak client_id/client_secret w config.ini [ebay])"))
    log(f"Częściej sprawdzane ({config['priority_ratio']:g}×): {', '.join(config['priority'])}. Zatrzymanie: Ctrl+C")

    queue = Queue()
    for step in itertools.count():
        config = load_config()
        apply_settings(config)
        categories_dir = BASE_DIR / config["categories_dir"]
        paths = category_paths(categories_dir) if categories_dir.is_dir() else []
        if not paths:
            log(f"Brak plików kategorii w folderze: {categories_dir}")
            time.sleep(config["interval"])
            continue

        started = time.time()
        prices.refresh(started)
        prepared = prepare(categories_dir)
        markets = ebay.settings["markets"]
        market = markets[step % len(markets)]
        # complete PCs have no CSV file of their own - valued from parts of all categories
        category = queue.next([PCS, *(canonical(p.stem) for p in paths)], config["priority"],
                              config["priority_ratio"], config["max_gap"].total_seconds(), started)
        stats: dict = {}
        if category == PCS:
            check_pcs(prepared, seen, config, market, stats)
        else:
            check_category(category, prepared, seen, config, market, stats)
        queue.done(category, stats.get("fresh", 0), time.time())
        metrics.step_done(category, time.time() - started)
        metrics.PRICE_HISTORY.set(prices.history_size())

        if config["report"]:
            report.maybe_report(lambda text, embed: message(config, text, embed))
        report.save()
        prices.maybe_export(time.time())
        interval = config["night_interval"] if is_night(config) else config["interval"]
        # a little randomness, so that requests don't go out exactly on the second
        time.sleep(max(0.0, interval * random.uniform(0.85, 1.15) - (time.time() - started)))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("Zatrzymano.")
    finally:
        report.save(force=True)
