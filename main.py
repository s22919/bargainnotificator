"""Instanotificator - pilnuje nowych ofert na OLX i Allegro Lokalnie i powiadamia na Discordzie."""
import configparser
import itertools
import json
import random
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import discord_webhook
import ebay
import http_client
from bundles import Bundle, bundle_parts, find_bundle, find_pc, pc_parts
from items import Search, load_all_searches, load_searches
from scrapers import ALLEGRO, EBAY, OLX, PCS, category_feed_url, fetch_offers

BASE_DIR = Path(__file__).parent
CONFIG_PATH = BASE_DIR / "config.ini"
SEEN_PATH = BASE_DIR / "widziane.json"
MAX_SEEN_PER_SEARCH = 1000
MAX_SEEN_EBAY = 5000  # jedna lista na wszystkie rynki eBay (po 200 ofert z każdego)
YES = {"tak", "t", "1", "yes", "y", "true"}
# kolejność sprawdzania kategorii; pozostałe pliki CSV idą na końcu, alfabetycznie
CATEGORY_ORDER = ["gpu", "procesor", "ram", "plytaglowna", "dyski", "zasilacze", "obudowa", "chlodzenie"]

_seen_lock = threading.Lock()


def log(msg: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def load_config() -> dict:
    cfg = configparser.ConfigParser()
    cfg.read(CONFIG_PATH, encoding="utf-8")
    return {
        "webhook_url": cfg.get("discord", "webhook_url", fallback="").strip(),
        "categories_dir": cfg.get("sprawdzanie", "folder_kategorii", fallback="kategorie").strip() or "kategorie",
        "interval": cfg.getfloat("sprawdzanie", "co_ile_sekund_kolejna_kategoria", fallback=30),
        "night_from": cfg.getint("sprawdzanie", "tryb_nocny_od", fallback=1),
        "night_to": cfg.getint("sprawdzanie", "tryb_nocny_do", fallback=7),
        "night_interval": cfg.getfloat("sprawdzanie", "co_ile_sekund_kolejna_kategoria_w_nocy", fallback=120),
        "pause_min": cfg.getfloat("sprawdzanie", "przerwa_min_sekund", fallback=2),
        "pause_max": cfg.getfloat("sprawdzanie", "przerwa_max_sekund", fallback=5),
        "block_minutes": cfg.getfloat("sprawdzanie", "przerwa_po_blokadzie_minut", fallback=5),
        "notify_existing": cfg.get("sprawdzanie", "powiadamiaj_o_istniejacych_na_starcie", fallback="nie").strip().lower() in YES,
        "olx_max_age": timedelta(minutes=cfg.getfloat("sprawdzanie", "olx_max_wiek_oferty_minut", fallback=120)),
        "ebay_client_id": cfg.get("ebay", "client_id", fallback="").strip(),
        "ebay_client_secret": cfg.get("ebay", "client_secret", fallback="").strip(),
        "ebay_markets": [m.strip().upper() for m in cfg.get("ebay", "rynki", fallback="").split(",") if m.strip()],
        "ebay_daily_limit": cfg.getint("ebay", "limit_dzienny", fallback=4500),
    }


def apply_http_settings(config: dict) -> None:
    http_client.settings.update(
        pause_min=config["pause_min"],
        pause_max=max(config["pause_min"], config["pause_max"]),
        block_minutes=config["block_minutes"],
    )
    ebay.settings.update(
        client_id=config["ebay_client_id"],
        client_secret=config["ebay_client_secret"],
        daily_limit=config["ebay_daily_limit"],
    )
    if config["ebay_markets"]:
        ebay.settings["markets"] = config["ebay_markets"]


def is_night(config: dict) -> bool:
    hour, start, end = datetime.now().hour, config["night_from"], config["night_to"]
    if start == end:
        return False
    return start <= hour < end if start < end else hour >= start or hour < end


def load_seen() -> dict[str, list[str]]:
    if SEEN_PATH.exists():
        return json.loads(SEEN_PATH.read_text(encoding="utf-8"))
    return {}


def save_seen(seen: dict[str, list[str]]) -> None:
    with _seen_lock:
        SEEN_PATH.write_text(json.dumps(seen, ensure_ascii=False, indent=1), encoding="utf-8")


def group_searches(searches: list[Search], ebay_market: str = "") -> dict[str, list[Search]]:
    """Grupuje przedmioty według strony do pobrania: najnowsze ogłoszenia z całej kategorii serwisu,
    dopasowywane potem do każdego przedmiotu. Własny link w `szukaj` jest pobierany osobno.
    eBay: kategoria na jednym rynku (np. EBAY_DE) - rynki zmieniają się z obiegu na obieg."""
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
    if not bundle.matches(offer) or bundle_sent(site, offer.id, seen):
        return True
    names = " + ".join(p.name for p in bundle.parts)
    line = (f"  {bundle.kind.upper()} {names}: {offer.title} | {discord_webhook.format_price(offer.price)}"
            f" ({discord_webhook.bundle_headline(bundle, offer)}) | {offer.url}")
    if not notify(config, line, lambda: discord_webhook.send_bundle(config["webhook_url"], bundle, offer)):
        return False
    bundle_sent(site, offer.id, seen, mark=True)
    return True


def check_group(key: str, searches: list[Search], seen: dict[str, list[str]], config: dict, parts: list,
                pcs: list | None = None) -> None:
    """Pobiera jedną stronę ofert i powiadamia o nowych pasujących. pcs = części do wyceny gotowych komputerów
    (strona z kategorii „komputery stacjonarne”) - wtedy każda oferta jest wyceniana z sumy części."""
    site, url = key.split("|", 1)
    offers = fetch_offers(site, url)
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
    for offer in new_offers:
        # pierwsze sprawdzenie: OLX i eBay podają datę dodania, więc powiadamiamy o ofertach z ostatnich 2 h
        # (filtr niżej); Allegro Lokalnie daty nie podaje - tam tylko zapamiętujemy obecne oferty
        if first_time and not config["notify_existing"] and offer.created is None:
            continue
        # OLX wypycha odświeżone i promowane stare ogłoszenia na górę - pomijamy je po dacie dodania (eBay tak samo)
        if offer.site in (OLX, EBAY) and offer.created and now - offer.created > config["olx_max_age"]:
            continue
        if pcs is not None:
            pc = find_pc(offer, pcs)
            if pc and not notify_bundle(pc, offer, site, seen, config):
                failed.add(offer.id)
            continue
        # zestaw kilku rzeczy (np. procesor + RAM): porównujemy z sumą części, a nie z pojedynczym przedmiotem
        bundle = find_bundle(offer, parts)
        if bundle:
            if not notify_bundle(bundle, offer, site, seen, config):
                failed.add(offer.id)
            continue
        for search in searches:
            if not search.matches(offer):
                continue
            line = (f"  NOWA [{search.category}] {search.name}: {offer.title} | {discord_webhook.format_price(offer.price)}"
                    f" ({discord_webhook.headline(search, offer)}) | {offer.url}")
            if not notify(config, line, lambda: discord_webhook.send(config["webhook_url"], search, offer)):
                failed.add(offer.id)

    # najnowsze na początku, żeby przycinanie usuwało najstarsze
    with _seen_lock:
        limit = MAX_SEEN_EBAY if site == EBAY else MAX_SEEN_PER_SEARCH
        seen[key] = ([o.id for o in new_offers if o.id not in failed] + seen.get(key, []))[:limit]


def check_site(groups: list[tuple[str, list[Search]]], seen: dict[str, list[str]], config: dict, parts: list,
               pcs: list | None = None) -> None:
    """Sprawdza wszystkie wyszukiwania jednego serwisu. Przy blokadzie odpuszcza serwis do końca obiegu."""
    for key, searches in groups:
        try:
            check_group(key, searches, seen, config, parts, pcs)
        except http_client.Blocked as e:
            log(f"{e} - pomijam ten serwis w tym obiegu")
            return
        except Exception as e:
            label = searches[0].category if searches else PCS
            log(f"Błąd przy [{label}] ({key.split('|', 1)[0]}): {e}")
        save_seen(seen)


def category_paths(categories_dir: Path) -> list[Path]:
    paths = sorted(categories_dir.glob("*.csv"))
    rank = {name: i for i, name in enumerate(CATEGORY_ORDER)}
    return sorted(paths, key=lambda p: (rank.get(p.stem, len(rank)), p.stem))


def check_category(path: Path, seen: dict[str, list[str]], config: dict, ebay_market: str = "") -> None:
    """Sprawdza wszystkie przedmioty jednej kategorii - każdy serwis we własnym wątku (ma osobny limit tempa)."""
    try:
        searches = load_searches(path)
    except Exception as e:
        log(f"[CSV] błąd wczytywania {path.name}: {e}")
        return
    # części zestawów szukamy we wszystkich kategoriach
    parts = bundle_parts(load_all_searches(path.parent))
    by_site: dict[str, list] = {}
    for key, group in group_searches(searches, ebay_market).items():
        by_site.setdefault(group[0].site, []).append((key, group))
    run_sites(by_site, seen, config, parts)


def check_pcs(categories_dir: Path, seen: dict[str, list[str]], config: dict, ebay_market: str = "") -> None:
    """Gotowe komputery: najnowsze z kategorii „komputery stacjonarne”, wycenione z sumy rozpoznanych części."""
    pcs = pc_parts(load_all_searches(categories_dir))
    by_site: dict[str, list] = {site: [(f"{site}|{category_feed_url(site, PCS)}", [])] for site in (OLX, ALLEGRO)}
    if ebay.configured():
        by_site[EBAY] = [(f"{EBAY}|{url}", []) for url in ebay.feed_urls(PCS, ebay_market)]
    run_sites(by_site, seen, config, [], pcs)


def run_sites(by_site: dict[str, list], seen: dict[str, list[str]], config: dict, parts: list,
              pcs: list | None = None) -> None:
    """Każdy serwis we własnym wątku (ma osobny limit tempa)."""
    threads = []
    for groups in by_site.values():
        random.shuffle(groups)
        thread = threading.Thread(target=check_site, args=(groups, seen, config, parts, pcs), daemon=True)
        thread.start()
        threads.append(thread)
    for thread in threads:
        while thread.is_alive():  # krótkie join, żeby Ctrl+C działało od razu
            thread.join(0.5)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    config = load_config()
    if not config["webhook_url"]:
        log("UWAGA: brak webhook_url w config.ini - oferty będą tylko wypisywane w konsoli")
    seen = load_seen()
    apply_http_settings(config)
    log("eBay: " + ("włączony, rynki " + ", ".join(ebay.settings["markets"]) if ebay.configured()
                    else "wyłączony (brak client_id/client_secret w config.ini [ebay])"))
    log("Start. Zatrzymanie: Ctrl+C")

    # kategorie po kolei (komputery -> gpu -> procesor -> ram -> ...), potem od początku; eBay co obieg na innym rynku
    for cycle in itertools.count():
        config = load_config()
        apply_http_settings(config)
        markets = ebay.settings["markets"]
        ebay_market = markets[cycle % len(markets)]
        categories_dir = BASE_DIR / config["categories_dir"]
        paths = category_paths(categories_dir) if categories_dir.is_dir() else []
        if not paths:
            log(f"Brak plików kategorii w folderze: {categories_dir}")
            time.sleep(config["interval"])
            continue

        # na początku obiegu gotowe komputery (bez własnego pliku CSV - wyceniane z części ze wszystkich kategorii)
        for path in [PCS, *paths]:
            started = time.time()
            if path == PCS:
                check_pcs(categories_dir, seen, config, ebay_market)
            else:
                check_category(path, seen, config, ebay_market)
            interval = config["night_interval"] if is_night(config) else config["interval"]
            # lekka losowość, żeby zapytania nie szły równo co do sekundy
            time.sleep(max(0.0, interval * random.uniform(0.85, 1.15) - (time.time() - started)))
            config = load_config()
            apply_http_settings(config)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("Zatrzymano.")
