"""Instanotificator - pilnuje nowych ofert na OLX i Allegro Lokalnie i powiadamia na Discordzie."""
import configparser
import json
import random
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import discord_webhook
import http_client
from items import Search, load_all_searches
from scrapers import OLX, fetch_offers

BASE_DIR = Path(__file__).parent
CONFIG_PATH = BASE_DIR / "config.ini"
SEEN_PATH = BASE_DIR / "widziane.json"
MAX_SEEN_PER_SEARCH = 1000
YES = {"tak", "t", "1", "yes", "y", "true"}

_seen_lock = threading.Lock()


def log(msg: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def load_config() -> dict:
    cfg = configparser.ConfigParser()
    cfg.read(CONFIG_PATH, encoding="utf-8")
    return {
        "webhook_url": cfg.get("discord", "webhook_url", fallback="").strip(),
        "user_id": cfg.get("discord", "user_id", fallback="").strip(),
        "categories_dir": cfg.get("sprawdzanie", "folder_kategorii", fallback="kategorie").strip() or "kategorie",
        "interval": cfg.getfloat("sprawdzanie", "interwal_sekund", fallback=60),
        "night_from": cfg.getint("sprawdzanie", "tryb_nocny_od", fallback=1),
        "night_to": cfg.getint("sprawdzanie", "tryb_nocny_do", fallback=7),
        "night_interval": cfg.getfloat("sprawdzanie", "interwal_nocny_sekund", fallback=600),
        "pause_min": cfg.getfloat("sprawdzanie", "przerwa_min_sekund", fallback=2),
        "pause_max": cfg.getfloat("sprawdzanie", "przerwa_max_sekund", fallback=5),
        "block_minutes": cfg.getfloat("sprawdzanie", "przerwa_po_blokadzie_minut", fallback=5),
        "notify_existing": cfg.get("sprawdzanie", "powiadamiaj_o_istniejacych_na_starcie", fallback="nie").strip().lower() in YES,
        "olx_max_age": timedelta(minutes=cfg.getfloat("sprawdzanie", "olx_max_wiek_oferty_minut", fallback=60)),
    }


def apply_http_settings(config: dict) -> None:
    http_client.settings.update(
        pause_min=config["pause_min"],
        pause_max=max(config["pause_min"], config["pause_max"]),
        block_minutes=config["block_minutes"],
    )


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


def group_searches(searches: list[Search]) -> dict[str, list[Search]]:
    """Grupuje przedmioty o tym samym wyszukiwaniu (np. wersje jednej karty od różnych producentów),
    żeby każdą stronę pobierać tylko raz."""
    groups: dict[str, list[Search]] = {}
    for search in searches:
        groups.setdefault(f"{search.site}|{search.url}", []).append(search)
    return groups


def check_group(key: str, searches: list[Search], seen: dict[str, list[str]], config: dict) -> None:
    site, url = searches[0].site, searches[0].url
    offers = fetch_offers(site, url)
    with _seen_lock:
        first_time = key not in seen
        known = set(seen.get(key, []))
    new_offers = [o for o in offers if o.id not in known]

    if first_time:
        names = ", ".join(s.name for s in searches)
        log(f"[{searches[0].category}] {names} ({site}): pierwsze sprawdzenie, zapamiętano {len(offers)} ofert")

    now = datetime.now(timezone.utc)
    failed = set()
    for offer in new_offers:
        if first_time and not config["notify_existing"]:
            continue
        # OLX wypycha odświeżone stare ogłoszenia na górę - pomijamy je po dacie dodania
        if not first_time and offer.site == OLX and offer.created and now - offer.created > config["olx_max_age"]:
            continue
        for search in searches:
            if not search.matches(offer):
                continue
            log(f"  NOWA [{search.category}] {search.name}: {offer.title} | {discord_webhook.format_price(offer.price)} | {offer.url}")
            if config["webhook_url"]:
                try:
                    discord_webhook.send(config["webhook_url"], config["user_id"], search, offer)
                except Exception as e:
                    log(f"  Błąd wysyłania na Discorda (spróbuję ponownie): {e}")
                    failed.add(offer.id)

    # najnowsze na początku, żeby przycinanie usuwało najstarsze
    with _seen_lock:
        seen[key] = ([o.id for o in new_offers if o.id not in failed] + seen.get(key, []))[:MAX_SEEN_PER_SEARCH]


def check_site(groups: list[tuple[str, list[Search]]], seen: dict[str, list[str]], config: dict) -> None:
    """Sprawdza wszystkie wyszukiwania jednego serwisu. Przy blokadzie odpuszcza serwis do końca obiegu."""
    for key, searches in groups:
        try:
            check_group(key, searches, seen, config)
        except http_client.Blocked as e:
            log(f"{e} - pomijam ten serwis w tym obiegu")
            return
        except Exception as e:
            log(f"Błąd przy [{searches[0].category}] „{searches[0].name}” ({searches[0].site}): {e}")
        save_seen(seen)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    config = load_config()
    if not config["webhook_url"]:
        log("UWAGA: brak webhook_url w config.ini - oferty będą tylko wypisywane w konsoli")
    seen = load_seen()
    log("Start. Zatrzymanie: Ctrl+C")

    while True:
        config = load_config()
        apply_http_settings(config)
        categories_dir = BASE_DIR / config["categories_dir"]
        if not categories_dir.is_dir():
            log(f"Brak folderu kategorii: {categories_dir}")

        # każdy serwis we własnym wątku (ma osobny limit tempa), kolejność wyszukiwań losowa
        by_site: dict[str, list] = {}
        for key, searches in group_searches(load_all_searches(categories_dir)).items():
            by_site.setdefault(searches[0].site, []).append((key, searches))
        threads = []
        for groups in by_site.values():
            random.shuffle(groups)
            thread = threading.Thread(target=check_site, args=(groups, seen, config), daemon=True)
            thread.start()
            threads.append(thread)
        for thread in threads:
            while thread.is_alive():  # krótkie join, żeby Ctrl+C działało od razu
                thread.join(0.5)

        interval = config["night_interval"] if is_night(config) else config["interval"]
        # lekka losowość, żeby obiegi nie szły równo co do sekundy
        time.sleep(interval * random.uniform(0.85, 1.15))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("Zatrzymano.")
