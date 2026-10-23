"""Instanotificator - pilnuje nowych ofert na OLX i Allegro Lokalnie i powiadamia na Discordzie."""
import configparser
import json
import random
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import discord_webhook
from items import Search, load_all_searches
from scrapers import OLX, fetch_offers

BASE_DIR = Path(__file__).parent
CONFIG_PATH = BASE_DIR / "config.ini"
CATEGORIES_DIR = BASE_DIR / "kategorie"
SEEN_PATH = BASE_DIR / "widziane.json"
MAX_SEEN_PER_SEARCH = 1000
YES = {"tak", "t", "1", "yes", "y", "true"}


def log(msg: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def load_config() -> dict:
    cfg = configparser.ConfigParser()
    cfg.read(CONFIG_PATH, encoding="utf-8")
    return {
        "webhook_url": cfg.get("discord", "webhook_url", fallback="").strip(),
        "user_id": cfg.get("discord", "user_id", fallback="").strip(),
        "interval": cfg.getfloat("sprawdzanie", "interwal_sekund", fallback=60),
        "request_pause": cfg.getfloat("sprawdzanie", "przerwa_miedzy_zapytaniami_sekund", fallback=2),
        "notify_existing": cfg.get("sprawdzanie", "powiadamiaj_o_istniejacych_na_starcie", fallback="nie").strip().lower() in YES,
        "olx_max_age": timedelta(minutes=cfg.getfloat("sprawdzanie", "olx_max_wiek_oferty_minut", fallback=60)),
    }


def load_seen() -> dict[str, list[str]]:
    if SEEN_PATH.exists():
        return json.loads(SEEN_PATH.read_text(encoding="utf-8"))
    return {}


def save_seen(seen: dict[str, list[str]]) -> None:
    SEEN_PATH.write_text(json.dumps(seen, ensure_ascii=False, indent=1), encoding="utf-8")


def check_search(search: Search, seen: dict[str, list[str]], config: dict) -> None:
    key = f"{search.site}|{search.url}"
    offers = fetch_offers(search.site, search.url)
    first_time = key not in seen
    known = set(seen.get(key, []))
    new_offers = [o for o in offers if o.id not in known]

    if first_time:
        log(f"[{search.category}] {search.name} ({search.site}): pierwsze sprawdzenie, zapamiętano {len(offers)} ofert")

    now = datetime.now(timezone.utc)
    failed = set()
    for offer in new_offers:
        if first_time and not config["notify_existing"]:
            continue
        # OLX wypycha odświeżone stare ogłoszenia na górę - pomijamy je po dacie dodania
        if not first_time and offer.site == OLX and offer.created and now - offer.created > config["olx_max_age"]:
            continue
        if not search.matches(offer):
            continue
        log(f"  NOWA: {offer.title} | {discord_webhook.format_price(offer.price)} | {offer.url}")
        if config["webhook_url"]:
            try:
                discord_webhook.send(config["webhook_url"], config["user_id"], search, offer)
            except Exception as e:
                log(f"  Błąd wysyłania na Discorda (spróbuję ponownie): {e}")
                failed.add(offer.id)

    # najnowsze na początku, żeby przycinanie usuwało najstarsze
    seen[key] = ([o.id for o in new_offers if o.id not in failed] + seen.get(key, []))[:MAX_SEEN_PER_SEARCH]


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    config = load_config()
    if not config["webhook_url"]:
        log("UWAGA: brak webhook_url w config.ini - oferty będą tylko wypisywane w konsoli")
    seen = load_seen()
    log("Start. Zatrzymanie: Ctrl+C")

    while True:
        config = load_config()
        for search in load_all_searches(CATEGORIES_DIR):
            try:
                check_search(search, seen, config)
            except Exception as e:
                log(f"Błąd przy [{search.category}] „{search.name}” ({search.site}): {e}")
            save_seen(seen)
            time.sleep(config["request_pause"])

        # lekka losowość, żeby zapytania nie szły równo co do sekundy
        time.sleep(config["interval"] * random.uniform(0.9, 1.1))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("Zatrzymano.")
