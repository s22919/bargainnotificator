"""Bargainnotificator - pilnuje nowych ofert na OLX, Allegro Lokalnie i eBay i powiadamia na Discordzie."""
import configparser
import itertools
import logging
import random
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

import ceny
import discord_webhook
import ebay
import http_client
import pliki
import raport
from bundles import Bundle, bundle_parts, find_bundle, find_pc, pc_parts
from items import Search, load_all_searches, normalize, offer_text, starts_word
from scrapers import ALLEGRO, EBAY, OLX, PCS, category_feed_url, fetch_offers

BASE_DIR = Path(__file__).parent
CONFIG_PATH = BASE_DIR / "config.ini"
SEEN_PATH = BASE_DIR / "widziane.json"
LOG_PATH = BASE_DIR / "bot.log"
MAX_SEEN_PER_SEARCH = 1000
MAX_SEEN_EBAY = 5000  # jedna lista na wszystkie rynki eBay (po 200 ofert z każdego)
YES = {"tak", "t", "1", "yes", "y", "true"}
# kolejność kategorii w obiegu; pozostałe pliki CSV idą na końcu, alfabetycznie
CATEGORY_ORDER = ["gpu", "procesor", "ram", "plytaglowna", "dyski", "zasilacze", "obudowa", "chlodzenie"]
# wysłane oferty po (serwis, sprzedawca, tytuł, cena) - firma potrafi wystawić 8 identycznych ogłoszeń
SERIES_KEY = "serie"
# po tylu minutach samych błędów serwisu idzie ostrzeżenie na Discorda
ALERT_AFTER = timedelta(minutes=15)

_seen_lock = threading.Lock()
logger = logging.getLogger("bargainnotificator")


def setup_logging() -> None:
    """Komunikaty w oknie i w pliku bot.log (do 4 plików po 5 MB - najstarsze są usuwane)."""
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
    else:  # moduł użyty bez setup_logging (np. w testach)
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
        "categories_dir": cfg.get("sprawdzanie", "folder_kategorii", fallback="kategorie").strip() or "kategorie",
        "interval": cfg.getfloat("sprawdzanie", "co_ile_sekund_kolejna_kategoria", fallback=30),
        "night_from": cfg.getint("sprawdzanie", "tryb_nocny_od", fallback=1),
        "night_to": cfg.getint("sprawdzanie", "tryb_nocny_do", fallback=7),
        "night_interval": cfg.getfloat("sprawdzanie", "co_ile_sekund_kolejna_kategoria_w_nocy", fallback=120),
        "priority": [c.strip().lower() for c in cfg.get("sprawdzanie", "czesciej_sprawdzane",
                                                        fallback="komputery, gpu, procesor, ram").split(",") if c.strip()],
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
    ceny.settings.update(min_share=config["min_share"], margin=config["margin"])
    discord_webhook.settings.update(deal_share=config["deal_share"])


def is_night(config: dict) -> bool:
    hour, start, end = datetime.now().hour, config["night_from"], config["night_to"]
    if start == end:
        return False
    return start <= hour < end if start < end else hour >= start or hour < end


def load_seen() -> dict[str, list[str]]:
    return pliki.read_json(SEEN_PATH, {})


def save_seen(seen: dict[str, list[str]]) -> None:
    with _seen_lock:
        try:
            pliki.write_json(SEEN_PATH, seen)
        except OSError as e:
            log(f"Nie udało się zapisać {SEEN_PATH.name}: {e}")


def message(config: dict, text: str, embed: dict | None = None) -> None:
    """Wiadomość bez @everyone (ostrzeżenia, raport)."""
    log(text)
    if not config["webhook_url"]:
        return
    try:
        discord_webhook.post(config["webhook_url"], text, embed)
    except Exception as e:
        log(f"  Błąd wysyłania na Discorda: {e}")


class Health:
    """Pilnuje, czy serwisy odpowiadają. Po 15 minutach samych błędów jednego serwisu wysyła ostrzeżenie
    (bez @everyone), a gdy serwis wróci - wiadomość, że znowu działa."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.failing: dict[str, tuple[datetime, str]] = {}
        self.alerted: set[str] = set()

    def ok(self, site: str, config: dict) -> None:
        with self.lock:
            failure = self.failing.pop(site, None)
            alerted = site in self.alerted
            self.alerted.discard(site)
        if failure and alerted and config["alerts"]:
            minutes = round((datetime.now() - failure[0]).total_seconds() / 60)
            message(config, f"✅ {discord_webhook.SITE_NAMES.get(site, site)} znowu działa (przerwa {minutes} min).")

    def fail(self, site: str, error: str, config: dict) -> None:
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
    """Grupuje przedmioty według strony do pobrania: najnowsze ogłoszenia z całej kategorii serwisu,
    dopasowywane potem do każdego przedmiotu. Własny link w `szukaj` jest pobierany osobno.
    eBay: kategoria na jednym rynku (np. EBAY_DE) - rynki zmieniają się z kroku na krok."""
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
    """eBay: wspólna pamięć dla wszystkich rynków (ta sama oferta bywa widoczna na kilku), więc bez rynku po #."""
    return key.partition("#")[0]


def bundle_sent(site: str, offer_id: str, seen: dict[str, list[str]], mark: bool = False) -> bool:
    """Zestaw może wisieć w kilku pobieranych kategoriach naraz (np. Allegro: „wszystkie podzespoły”),
    więc pamiętamy osobno, o których już powiadomiliśmy. mark=True zapisuje ofertę jako wysłaną."""
    key = f"zestawy|{site}"
    with _seen_lock:
        if mark:
            seen[key] = ([offer_id] + seen.get(key, []))[:MAX_SEEN_PER_SEARCH]
        return offer_id in seen.get(key, [])


def series_sent(offer, seen: dict[str, list[str]], mark: bool = False) -> bool:
    """Ta sama oferta wystawiona kilka razy przez jednego sprzedawcę - powiadamiamy tylko o pierwszej."""
    key = "|".join([offer.site, offer.seller or offer.location, normalize(offer.title), str(offer.price)])
    with _seen_lock:
        if mark:
            seen[SERIES_KEY] = ([key] + seen.get(SERIES_KEY, []))[:3 * MAX_SEEN_PER_SEARCH]
        return key in seen.get(SERIES_KEY, [])


def notify(config: dict, log_line: str, send) -> bool:
    """Wypisuje ofertę i wysyła powiadomienie. False = nie udało się wysłać (spróbujemy w następnym obiegu)."""
    log(log_line)
    if not config["webhook_url"]:
        return True
    try:
        send()
        return True
    except Exception as e:
        log(f"  Błąd wysyłania na Discorda (spróbuję ponownie): {e}")
        return False


def notify_bundle(bundle: Bundle, offer, site: str, seen: dict[str, list[str]], config: dict) -> bool:
    """Powiadomienie o zestawie albo komputerze. False = nie udało się wysłać."""
    if not bundle.matches(offer) or bundle_sent(site, offer.id, seen) or series_sent(offer, seen):
        return True
    names = " + ".join(p.name for p in bundle.parts)
    line = (f"  {bundle.kind.upper()} {names}: {offer.title} | {discord_webhook.format_price(offer.price)}"
            f" ({discord_webhook.bundle_headline(bundle, offer)}) | {offer.url}")
    if not notify(config, line, lambda: discord_webhook.send_bundle(config["webhook_url"], bundle, offer)):
        return False
    bundle_sent(site, offer.id, seen, mark=True)
    series_sent(offer, seen, mark=True)
    return True


def missing_model(site: str, searches: list[Search], text: str) -> bool:
    """Czy oferta wygląda na model, którego nie ma w pliku kategorii (do raportu brakujących modeli).
    Nie: oferty z eBay (obce języki, numery katalogowe), Allegro Lokalnie przy dyskach (tam lista to wszystkie
    podzespoły) i oferty znanego modelu odrzucone przez wykluczenia (np. „uszkodzona”)."""
    if site == EBAY or site == ALLEGRO and searches[0].category == "dyski":
        return False
    return not any(all(starts_word(word, text) for word in s.required) for s in searches)


def handle_offer(offer, site: str, searches: list[Search], seen: dict[str, list[str]], config: dict, parts: list,
                 pcs: list | None) -> bool:
    """Wycena jednej nowej oferty i ewentualne powiadomienie. False = nie udało się wysłać (spróbujemy ponownie)."""
    if pcs is not None:
        pc = find_pc(offer, pcs)
        return notify_bundle(pc, offer, site, seen, config) if pc else True
    # zestaw kilku rzeczy (np. procesor + RAM): porównujemy z sumą części, a nie z pojedynczym przedmiotem
    bundle = find_bundle(offer, parts)
    if bundle:
        return notify_bundle(bundle, offer, site, seen, config)
    text = offer_text(offer)
    matching = [s for s in searches if s.describes(offer, text)]
    if not matching:
        if searches and config["report"] and missing_model(site, searches, text):
            raport.note_unmatched(searches[0].category, offer)
        return True
    # oferta pasuje do kilku wierszy (np. ogólny „RAM DDR5 32GB” i konkretny model) - liczy się najdokładniejszy
    search = max(matching, key=lambda s: len(s.required))
    if site != EBAY:  # ceny z polskich serwisów uczą bota typowej ceny używanego
        ceny.record(search, offer)
    if not search.matches(offer, text) or series_sent(offer, seen):
        return True
    line = (f"  NOWA [{search.category}] {search.name}: {offer.title} | {discord_webhook.format_price(offer.price)}"
            f" ({discord_webhook.headline(search, offer)}) | {offer.url}")
    if not notify(config, line, lambda: discord_webhook.send(config["webhook_url"], search, offer)):
        return False
    series_sent(offer, seen, mark=True)
    return True


def check_group(key: str, searches: list[Search], seen: dict[str, list[str]], config: dict, parts: list,
                pcs: list | None = None, stats: dict | None = None) -> None:
    """Pobiera jedną stronę ofert i powiadamia o nowych pasujących. pcs = części do wyceny gotowych komputerów
    (strona z kategorii „komputery stacjonarne”) - wtedy każda oferta jest wyceniana z sumy części."""
    site, url = key.split("|", 1)
    offers = fetch_offers(site, url)
    # pusta strona całej kategorii to awaria (np. zmiana budowy strony); własny link może mieć 0 wyników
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
        # pierwsze sprawdzenie: OLX i eBay podają datę dodania, więc powiadamiamy o ofertach z ostatnich 2 h
        # (filtr niżej); Allegro Lokalnie daty nie podaje - tam tylko zapamiętujemy obecne oferty
        if first_time and not config["notify_existing"] and offer.created is None:
            continue
        # OLX wypycha odświeżone i promowane stare ogłoszenia na górę - pomijamy je po dacie dodania (eBay tak samo)
        if offer.site in (OLX, EBAY) and offer.created and now - offer.created > config["olx_max_age"]:
            continue
        fresh += 1
        if not handle_offer(offer, site, searches, seen, config, parts, pcs):
            failed.add(offer.id)

    # najnowsze na początku, żeby przycinanie usuwało najstarsze
    with _seen_lock:
        limit = MAX_SEEN_EBAY if site == EBAY else MAX_SEEN_PER_SEARCH
        seen[key] = ([o.id for o in new_offers if o.id not in failed] + seen.get(key, []))[:limit]
        if stats is not None:
            stats["fresh"] = stats.get("fresh", 0) + fresh


def check_site(groups: list[tuple[str, list[Search]]], seen: dict[str, list[str]], config: dict, parts: list,
               pcs: list | None = None, stats: dict | None = None) -> None:
    """Sprawdza wszystkie wyszukiwania jednego serwisu. Przy blokadzie odpuszcza serwis do końca kroku."""
    for key, searches in groups:
        site = key.split("|", 1)[0]
        try:
            check_group(key, searches, seen, config, parts, pcs, stats)
            health.ok(site, config)
        except http_client.Blocked as e:
            log(f"{e} - pomijam ten serwis w tym kroku")
            health.fail(site, str(e), config)
            return
        except Exception as e:
            label = searches[0].category if searches else PCS
            log(f"Błąd przy [{label}] ({site}): {e}")
            health.fail(site, str(e), config)
        save_seen(seen)


def category_paths(categories_dir: Path) -> list[Path]:
    paths = sorted(categories_dir.glob("*.csv"))
    rank = {name: i for i, name in enumerate(CATEGORY_ORDER)}
    return sorted(paths, key=lambda p: (rank.get(p.stem, len(rank)), p.stem))


@dataclass
class Prepared:
    """Wiersze ze wszystkich kategorii z aktualnymi cenami i części do wyceny zestawów i komputerów."""
    by_category: dict[str, list[Search]]
    parts: list
    pcs: list


_prepared: dict = {"stamp": None, "value": None}


def prepare(categories_dir: Path) -> Prepared:
    """Liczone od nowa tylko po zmianie pliku CSV albo nowych cenach z ofert (co najwyżej co 5 minut)."""
    paths = category_paths(categories_dir)
    stamp = (tuple((p.name, p.stat().st_mtime_ns, p.stat().st_size) for p in paths), ceny.version())
    if _prepared["stamp"] != stamp:
        searches = ceny.apply(load_all_searches(categories_dir))
        by_category: dict[str, list[Search]] = {}
        for search in searches:
            by_category.setdefault(search.category, []).append(search)
        _prepared.update(stamp=stamp, value=Prepared(by_category, bundle_parts(searches), pc_parts(searches)))
    return _prepared["value"]


def check_category(category: str, prepared: Prepared, seen: dict[str, list[str]], config: dict, ebay_market: str = "",
                   stats: dict | None = None) -> None:
    """Sprawdza wszystkie przedmioty jednej kategorii - każdy serwis we własnym wątku (ma osobny limit tempa)."""
    by_site: dict[str, list] = {}
    for key, group in group_searches(prepared.by_category.get(category, []), ebay_market).items():
        by_site.setdefault(group[0].site, []).append((key, group))
    run_sites(by_site, seen, config, prepared.parts, None, stats)


def check_pcs(prepared: Prepared, seen: dict[str, list[str]], config: dict, ebay_market: str = "",
              stats: dict | None = None) -> None:
    """Gotowe komputery: najnowsze z kategorii „komputery stacjonarne”, wycenione z sumy rozpoznanych części."""
    by_site: dict[str, list] = {site: [(f"{site}|{category_feed_url(site, PCS)}", [])] for site in (OLX, ALLEGRO)}
    if ebay.configured():
        by_site[EBAY] = [(f"{EBAY}|{url}", []) for url in ebay.feed_urls(PCS, ebay_market)]
    run_sites(by_site, seen, config, [], prepared.pcs, stats)


def run_sites(by_site: dict[str, list], seen: dict[str, list[str]], config: dict, parts: list,
              pcs: list | None = None, stats: dict | None = None) -> None:
    """Każdy serwis we własnym wątku (ma osobny limit tempa)."""
    threads = []
    for groups in by_site.values():
        random.shuffle(groups)
        thread = threading.Thread(target=check_site, args=(groups, seen, config, parts, pcs, stats), daemon=True)
        thread.start()
        threads.append(thread)
    for thread in threads:
        while thread.is_alive():  # krótkie join, żeby Ctrl+C działało od razu
            thread.join(0.5)


OTHERS = "*pozostałe*"


class Queue:
    """Kolejność sprawdzania kategorii. Ważne (domyślnie komputery, gpu, procesor, ram) idą `ratio` razy
    częściej niż każda z pozostałych. Spośród pozostałych najpierw te, w których przybywa najwięcej nowych
    ofert - ale żadna nie czeka dłużej niż max_gap."""
    FLOOR = 2 / 60  # nawet w cichej kategorii zakładamy ok. 2 nowe oferty na godzinę

    def __init__(self) -> None:
        self.credit: dict[str, float] = {}
        self.last: dict[str, float] = {}
        self.rate: dict[str, float] = {}  # nowe oferty na minutę (średnia z ostatnich sprawdzeń)

    def next(self, categories: list[str], priority: list[str], ratio: float, max_gap: float, now: float) -> str:
        important = [c for c in categories if c in priority]
        others = [c for c in categories if c not in priority]
        if not self.last and important:  # na start zawsze pierwsza ważna kategoria (komputery)
            return important[0]
        weights = {c: ratio for c in important}
        if others:
            weights[OTHERS] = len(others)
        # „płynny round-robin z wagami”: każda pozycja zbiera swoją wagę, wybieramy tę z największym zapasem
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


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    setup_logging()
    config = load_config()
    if not config["webhook_url"]:
        log("UWAGA: brak webhook_url w config.ini - oferty będą tylko wypisywane w konsoli")
    seen = load_seen()
    apply_settings(config)
    ceny.load()
    raport.load()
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
        ceny.refresh(started)
        prepared = prepare(categories_dir)
        markets = ebay.settings["markets"]
        market = markets[step % len(markets)]
        # gotowe komputery nie mają własnego pliku CSV - wyceniane z części ze wszystkich kategorii
        category = queue.next([PCS, *(p.stem for p in paths)], config["priority"], config["priority_ratio"],
                              config["max_gap"].total_seconds(), started)
        stats: dict = {}
        if category == PCS:
            check_pcs(prepared, seen, config, market, stats)
        else:
            check_category(category, prepared, seen, config, market, stats)
        queue.done(category, stats.get("fresh", 0), time.time())

        if config["report"]:
            raport.maybe_report(lambda text, embed: message(config, text, embed))
        raport.save()
        ceny.maybe_export(time.time())
        interval = config["night_interval"] if is_night(config) else config["interval"]
        # lekka losowość, żeby zapytania nie szły równo co do sekundy
        time.sleep(max(0.0, interval * random.uniform(0.85, 1.15) - (time.time() - started)))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("Zatrzymano.")
    finally:
        raport.save(force=True)
