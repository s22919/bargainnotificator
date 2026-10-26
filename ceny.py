"""Typowa cena używanego, która uczy się z ofert, i progi powiadomień.

Bot zapisuje w historia_cen.csv cenę każdej świeżej oferty dopasowanej do wiersza (bez uszkodzonych, zestawów,
komputerów i powtórek tej samej oferty). Typowa cena używanego to mediana z ostatnich 90 dni, w której nowsze
oferty ważą więcej (oferta sprzed 30 dni waży połowę świeżej). Gdy ofert jest mało, wynik ciągnie w stronę
ceny z pliku kategorii, a dla RAM i dysków także w stronę ofert tego samego typu i pojemności (np. wszystkie
DDR4 16GB) - cena z pliku i grupa liczą się jak 5 ofert."""
import csv
import io
import re
import threading
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pliki
from items import Search, normalize
from scrapers import DAMAGED, NEW, Offer

BASE_DIR = Path(__file__).parent
HISTORY_PATH = BASE_DIR / "historia_cen.csv"
EXPORT_PATH = BASE_DIR / "ceny_z_ofert.csv"
FIELDS = ["data", "kategoria", "wiersz", "grupa", "serwis", "id", "sprzedawca", "cena", "stan", "tytul"]
HALF_LIFE_DAYS = 30
MAX_AGE_DAYS = 90
PRIOR_WEIGHT = 5
# cena „nowego” kilka razy wyższa niż używanego to zwykle resztki po absurdalnej cenie albo zły produkt
MAX_NEW_TO_USED = 3
# a niższa niż typowy używany - nieaktualna cena, błąd ceny albo inny (tańszy) produkt w sklepie. Żeby tak
# uznać, typowa cena używanego musi wynikać z co najmniej 5 ogłoszeń, a przy cenie niższej o ponad 40% - z 3
SUSPICIOUS_NEW, MIN_SUPPORT = 0.9, 5
VERY_SUSPICIOUS_NEW, MIN_SUPPORT_VERY = 0.6, 3
RECOMPUTE_SECONDS = 300
EXPORT_SECONDS = 3600

settings = {
    "min_share": 0.25,  # cena_min = typowa używana × tyle (odcina pudełka i fałszywe ceny)
    "margin": 0.30,  # model bez wiarygodnej ceny nowego: cena_max = typowa używana × (1 - tyle)
}

_lock = threading.Lock()
_rows: dict[str, list[tuple[datetime, float, str]]] = {}  # wiersz -> (kiedy, cena, stan)
_groups: dict[str, list[tuple[datetime, float, str]]] = {}
_known: set[tuple] = set()  # (serwis, id) i (serwis, sprzedawca, tytuł, cena) zapisanych ofert
_state = {"loaded": False, "version": 0, "dirty": False, "computed": 0.0, "exported": 0.0, "applied": []}


def round_price(price: float) -> int:
    step = 10 if price >= 200 else 5
    return int(round(price / step) * step)


def group_key(search: Search) -> str:
    """Grupa podobnych przedmiotów: RAM tego samego typu i pojemności, dyski tego samego rodzaju i pojemności."""
    name = normalize(search.name)
    size = re.search(r"(?<![\d.])(\d+)\s*(gb|tb)", name)
    if search.category == "ram" and size and (ddr := re.search(r"ddr[45]", name)):
        return f"ram {ddr.group()} {size.group(1)}gb"
    if search.category == "dyski" and size:
        return f"{'hdd' if 'hdd' in name else 'ssd'} {size.group(1)}{size.group(2)}"
    return ""


def _remember(entry: dict, when: datetime, price: float) -> None:
    item = (when, price, entry.get("stan", ""))
    _rows.setdefault(f"{entry['kategoria']}|{entry['wiersz']}", []).append(item)
    if entry.get("grupa"):
        _groups.setdefault(entry["grupa"], []).append(item)
    _known.add((entry["serwis"], entry["id"]))
    _known.add((entry["serwis"], entry.get("sprzedawca", ""), entry.get("tytul", ""), price))


def load(now: datetime | None = None) -> None:
    """Wczytuje historię (raz, przy starcie bota); oferty starsze niż 90 dni usuwa z pliku."""
    now = now or datetime.now()
    with _lock:
        if _state["loaded"]:
            return
        _state["loaded"] = True
        if not HISTORY_PATH.exists():
            return
        entries = list(csv.DictReader(io.StringIO(HISTORY_PATH.read_text(encoding="utf-8-sig")), delimiter=";"))
        kept = []
        for entry in entries:
            try:
                when, price = datetime.fromisoformat(entry["data"]), float(entry["cena"])
            except (KeyError, TypeError, ValueError):
                continue
            if now - when <= timedelta(days=MAX_AGE_DAYS):
                kept.append(entry)
                _remember(entry, when, price)
        if len(kept) < len(entries):
            buf = io.StringIO()
            writer = csv.DictWriter(buf, fieldnames=FIELDS, delimiter=";", lineterminator="\n", extrasaction="ignore")
            writer.writeheader()
            writer.writerows(kept)
            pliki.write_atomic(HISTORY_PATH, buf.getvalue(), encoding="utf-8-sig")
        _state["dirty"] = bool(kept)


def record(search: Search, offer: Offer, now: datetime | None = None) -> bool:
    """Zapisuje cenę świeżej oferty dopasowanej do wiersza. False = pominięta (powtórka, uszkodzona,
    cena dużo niższa lub wyższa od typowej - pudełko, kilka sztuk, pomyłka)."""
    if offer.price is None or offer.condition == DAMAGED:
        return False
    if search.estimated_price and not 0.3 * search.estimated_price <= offer.price <= 3 * search.estimated_price:
        return False
    now = now or datetime.now()
    entry = {
        "data": now.isoformat(timespec="seconds"), "kategoria": search.category, "wiersz": search.name,
        "grupa": group_key(search), "serwis": offer.site, "id": offer.id, "sprzedawca": offer.seller or offer.location,
        "cena": offer.price, "stan": offer.condition, "tytul": normalize(offer.title),
    }
    with _lock:
        if (offer.site, offer.id) in _known or (offer.site, entry["sprzedawca"], entry["tytul"], offer.price) in _known:
            return False
        new_file = not HISTORY_PATH.exists()
        try:
            # Excel zapisuje CSV ze średnikiem i rozpoznaje polskie znaki po BOM na początku pliku
            with HISTORY_PATH.open("a", encoding="utf-8-sig" if new_file else "utf-8", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=FIELDS, delimiter=";", lineterminator="\n")
                if new_file:
                    writer.writeheader()
                writer.writerow(entry)
        except OSError:  # np. plik otwarty w Excelu - ta oferta po prostu nie trafi do historii
            return False
        _remember(entry, now, offer.price)
        _state["dirty"] = True
    return True


def refresh(now: float) -> None:
    """Co 5 minut (jeśli przybyły oferty) zmienia wersję cen - main.py liczy wtedy progi od nowa."""
    with _lock:
        if _state["dirty"] and now - _state["computed"] >= RECOMPUTE_SECONDS:
            _state.update(version=_state["version"] + 1, dirty=False, computed=now)


def version() -> int:
    return _state["version"]


def _weighted_median(pairs: list[tuple[float, float]]) -> float:
    pairs = sorted(pairs)
    half, total = sum(w for _, w in pairs) / 2, 0.0
    for value, weight in pairs:
        total += weight
        if total >= half:
            return value
    return pairs[-1][0]


def _summary(entries: list[tuple[datetime, float, str]], now: datetime) -> tuple[float, float, int, float] | None:
    """(mediana, suma wag, liczba ofert, wiek najstarszej w dniach) używanych ofert bez skrajnych cen."""
    weighted = []
    for when, price, condition in entries:
        age = (now - when).total_seconds() / 86400
        if condition != NEW and age <= MAX_AGE_DAYS:
            weighted.append((price, 0.5 ** (max(age, 0) / HALF_LIFE_DAYS), age))
    if not weighted:
        return None
    first = _weighted_median([(p, w) for p, w, _ in weighted])
    kept = [(p, w, a) for p, w, a in weighted if first / 2 <= p <= first * 2]
    return _weighted_median([(p, w) for p, w, _ in kept]), sum(w for _, w, _ in kept), len(kept), max(a for *_, a in kept)


def _offers_word(n: int) -> str:
    return "oferty" if n == 1 else "ofert"


def estimate(search: Search, now: datetime | None = None) -> tuple[float | None, str, int]:
    """(typowa cena używanego, skąd jest, z ilu własnych ofert). Cena z pliku i grupa ważą jak 5 ofert."""
    now = now or datetime.now()
    prior = search.estimated_price
    with _lock:
        own = _summary(_rows.get(search.key, []), now)
        key = group_key(search)
        group = _summary(_groups.get(key, []), now) if key else None
    base = prior
    if group:
        median, weight, _, _ = group
        base = (weight * median + PRIOR_WEIGHT * prior) / (weight + PRIOR_WEIGHT) if prior else median
    if own:
        median, weight, count, age = own
        value = (weight * median + PRIOR_WEIGHT * base) / (weight + PRIOR_WEIGHT) if base else median
        days = max(1, round(age))
        return value, f"z {count} {_offers_word(count)} z ostatnich {days} dni" if days > 1 else \
            f"z {count} {_offers_word(count)} z ostatniego dnia", count
    if base:
        return base, "z pliku kategorii i podobnych ofert" if group else "z pliku kategorii", 0
    return None, "", 0


def price_rules(used: float, store: float | None, support: int) -> tuple[int, float, float | None, str]:
    """(cena_min, cena_max, cena nowego będąca progiem albo None, uwaga o cenie nowego).

    Przedmiot w sklepie: powiadomienie o każdej ofercie tańszej od nowej sztuki. Cena sklepu nie jest progiem,
    gdy jest ponad 3× wyższa od typowej używanej albo niższa od niej (przy co najmniej 5 ogłoszeniach) - wtedy,
    jak przy modelach wycofanych, próg to typowa cena używanego minus docelowa marża (przy cenie niższej o ponad
    40% wystarczą 3 ogłoszenia - np. RTX 5080 „nowa” za 2899 zł przy używanych po 6500 zł)."""
    new, note = store, ""
    if store and store > MAX_NEW_TO_USED * used:
        new, note = None, f"ponad {MAX_NEW_TO_USED}× typowej używanej - pewnie resztki po zawyżonej cenie albo inny produkt"
    elif store and (store < SUSPICIOUS_NEW * used and support >= MIN_SUPPORT
                    or store < VERY_SUSPICIOUS_NEW * used and support >= MIN_SUPPORT_VERY):
        new, note = None, "niższa niż typowy używany - może być nieaktualna albo dotyczyć innego produktu"
    price_max = new if new else round_price(used * (1 - settings["margin"]))
    return round_price(used * settings["min_share"]), price_max, new, note


def apply(searches: list[Search], now: datetime | None = None) -> list[Search]:
    """Wiersze z aktualną typową ceną używanego, progami i uwagą o cenie nowego (wersja z pliku zostaje
    nietknięta - zawsze liczymy od niej, więc ceny nie „odpływają” same od siebie)."""
    result, changed = [], []
    for search in searches:
        used, info, count = estimate(search, now)
        if not used:
            result.append(search)
            continue
        price_min, price_max, new, note = price_rules(used, search.store_price, count + search.estimate_count)
        # wiersz bez żadnej ceny w pliku zaczyna powiadamiać, gdy bot zbierze 3 oferty
        applied = replace(search, estimated_price=round_price(used), price_min=price_min, price_max=price_max,
                          new_price=new, new_price_note=note, estimate_info=info,
                          learning_only=search.learning_only and count < 3)
        result.append(applied)
        if count:
            changed.append((search, applied))
    _state["applied"] = changed
    return result


def _number(value: float | None) -> str:
    return "" if value is None else f"{value:g}"


def maybe_export(now: float) -> None:
    """Raz na godzinę zapisuje ceny_z_ofert.csv: czego bot się nauczył (do podejrzenia w Excelu)."""
    if now - _state["exported"] < EXPORT_SECONDS or not _state["applied"]:
        return
    _state["exported"] = now
    rows, seen = [], set()
    for before, after in _state["applied"]:
        if after.key in seen:  # wiersz jest raz na każdy serwis
            continue
        seen.add(after.key)
        rows.append({
            "kategoria": after.category, "nazwa": after.name,
            "typowa_z_pliku": _number(before.estimated_price), "typowa_teraz": _number(after.estimated_price),
            "skad": after.estimate_info, "cena_min": _number(after.price_min), "cena_max": _number(after.price_max),
            "cena_nowego": _number(after.store_price), "uwaga": after.new_price_note,
        })
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(rows[0]), delimiter=";", lineterminator="\n")
    writer.writeheader()
    writer.writerows(sorted(rows, key=lambda r: (r["kategoria"], r["nazwa"])))
    try:
        pliki.write_atomic(EXPORT_PATH, buf.getvalue(), encoding="utf-8-sig")
    except OSError:  # otwarty w Excelu - spróbujemy za godzinę
        pass
