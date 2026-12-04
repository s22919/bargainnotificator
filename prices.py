"""Typical used price learned from offers, and alert thresholds.

The bot records in historia_cen.csv the price of every fresh offer matched to a row (excluding damaged items,
bundles, PCs and repeats of the same offer). The typical used price is the median of the last 90 days, where
newer offers weigh more (a 30-day-old offer weighs half as much as a fresh one). With few offers, the result
is pulled towards the price from the category file and, for RAM and drives, also towards offers of the same
type and capacity (e.g. all DDR4 16GB) - the file price and the group each count as 5 offers."""
import csv
import io
import re
import threading
from dataclasses import replace
from datetime import datetime, timedelta

import storage
from categories import canonical
from items import Search, normalize
from scrapers import DAMAGED, NEW, Offer

HISTORY_PATH = storage.DATA_DIR / "historia_cen.csv"
EXPORT_PATH = storage.DATA_DIR / "ceny_z_ofert.csv"
FIELDS = ["data", "kategoria", "wiersz", "grupa", "serwis", "id", "sprzedawca", "cena", "stan", "tytul"]
HALF_LIFE_DAYS = 30
MAX_AGE_DAYS = 90
PRIOR_WEIGHT = 5
# a "new" price several times higher than the used one is usually leftover stock at an absurd price or the wrong product
MAX_NEW_TO_USED = 3
# and one lower than the typical used price - an outdated price, a pricing error or a different (cheaper) product.
# To conclude that, the typical used price must come from at least 5 listings, or 3 when the price is over 40% lower
SUSPICIOUS_NEW, MIN_SUPPORT = 0.9, 5
VERY_SUSPICIOUS_NEW, MIN_SUPPORT_VERY = 0.6, 3
RECOMPUTE_SECONDS = 300
EXPORT_SECONDS = 3600

settings = {
    "min_share": 0.25,  # cena_min = typical used × this (filters out empty boxes and fake prices)
    "margin": 0.30,  # model without a reliable new price: cena_max = typical used × (1 - this)
}

_lock = threading.Lock()
_rows: dict[str, list[tuple[datetime, float, str]]] = {}  # row -> (when, price, condition)
_groups: dict[str, list[tuple[datetime, float, str]]] = {}
_known: set[tuple] = set()  # (site, id) and (site, seller, title, price) of recorded offers
_state = {"loaded": False, "version": 0, "dirty": False, "computed": 0.0, "exported": 0.0, "applied": []}


def round_price(price: float) -> int:
    step = 10 if price >= 200 else 5
    return int(round(price / step) * step)


def group_key(search: Search) -> str:
    """Group of similar items: RAM of the same type and capacity, drives of the same kind and capacity."""
    name = normalize(search.name)
    size = re.search(r"(?<![\d.])(\d+)\s*(gb|tb)", name)
    if search.category == "ram" and size and (ddr := re.search(r"ddr[45]", name)):
        return f"ram {ddr.group()} {size.group(1)}gb"
    if search.category == "drives" and size:
        return f"{'hdd' if 'hdd' in name else 'ssd'} {size.group(1)}{size.group(2)}"
    return ""


def _remember(entry: dict, when: datetime, price: float) -> None:
    item = (when, price, entry.get("stan", ""))
    # canonical(): the history may still contain old Polish category names ("procesor")
    _rows.setdefault(f"{canonical(entry['kategoria'])}|{entry['wiersz']}", []).append(item)
    if entry.get("grupa"):
        _groups.setdefault(entry["grupa"], []).append(item)
    _known.add((entry["serwis"], entry["id"]))
    _known.add((entry["serwis"], entry.get("sprzedawca", ""), entry.get("tytul", ""), price))


def load(now: datetime | None = None) -> None:
    """Loads the history (once, at bot startup); removes offers older than 90 days from the file."""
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
            storage.write_atomic(HISTORY_PATH, buf.getvalue(), encoding="utf-8-sig")
        _state["dirty"] = bool(kept)


def record(search: Search, offer: Offer, now: datetime | None = None) -> bool:
    """Records the price of a fresh offer matched to a row. False = skipped (repeat, damaged, price far below
    or above typical - an empty box, several units, a typo)."""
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
            # Excel reads CSV with a semicolon and recognises Polish characters by the BOM at the start of the file
            with HISTORY_PATH.open("a", encoding="utf-8-sig" if new_file else "utf-8", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=FIELDS, delimiter=";", lineterminator="\n")
                if new_file:
                    writer.writeheader()
                writer.writerow(entry)
        except OSError:  # e.g. the file is open in Excel - this offer simply won't make it into the history
            return False
        _remember(entry, now, offer.price)
        _state["dirty"] = True
    return True


def refresh(now: float) -> None:
    """Every 5 minutes (if new offers arrived) bumps the price version - main.py then recomputes thresholds."""
    with _lock:
        if _state["dirty"] and now - _state["computed"] >= RECOMPUTE_SECONDS:
            _state.update(version=_state["version"] + 1, dirty=False, computed=now)


def version() -> int:
    return _state["version"]


def history_size() -> int:
    """Number of offers in the price history (for metrics)."""
    with _lock:
        return sum(len(entries) for entries in _rows.values())


def _weighted_median(pairs: list[tuple[float, float]]) -> float:
    pairs = sorted(pairs)
    half, total = sum(w for _, w in pairs) / 2, 0.0
    for value, weight in pairs:
        total += weight
        if total >= half:
            return value
    return pairs[-1][0]


def _summary(entries: list[tuple[datetime, float, str]], now: datetime) -> tuple[float, float, int, float] | None:
    """(median, sum of weights, number of offers, age of the oldest in days) of used offers without outliers."""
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
    """(typical used price, where it comes from, how many own offers). The file price and the group each
    weigh as much as 5 offers."""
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
    """(cena_min, cena_max, new price used as the threshold or None, note about the new price).

    Item sold in shops: alert on every offer cheaper than a new one. The shop price is not a threshold when
    it is over 3× the typical used price, or lower than it (with at least 5 listings) - then, as for
    discontinued models, the threshold is the typical used price minus the target margin (when the price is
    over 40% lower, 3 listings are enough - e.g. an RTX 5080 "new" for 2899 PLN with used ones at 6500 PLN)."""
    new, note = store, ""
    if store and store > MAX_NEW_TO_USED * used:
        new, note = None, f"ponad {MAX_NEW_TO_USED}× typowej używanej - pewnie resztki po zawyżonej cenie albo inny produkt"
    elif store and (store < SUSPICIOUS_NEW * used and support >= MIN_SUPPORT
                    or store < VERY_SUSPICIOUS_NEW * used and support >= MIN_SUPPORT_VERY):
        new, note = None, "niższa niż typowy używany - może być nieaktualna albo dotyczyć innego produktu"
    price_max = new if new else round_price(used * (1 - settings["margin"]))
    return round_price(used * settings["min_share"]), price_max, new, note


def apply(searches: list[Search], now: datetime | None = None) -> list[Search]:
    """Rows with the current typical used price, thresholds and a note about the new price (the version from
    the file stays untouched - we always start from it, so prices can't drift on their own)."""
    result, changed = [], []
    for search in searches:
        used, info, count = estimate(search, now)
        if not used:
            result.append(search)
            continue
        price_min, price_max, new, note = price_rules(used, search.store_price, count + search.estimate_count)
        # a row without any price in the file starts alerting once the bot has collected 3 offers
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
    """Once an hour writes ceny_z_ofert.csv: what the bot has learned (to inspect in Excel)."""
    if now - _state["exported"] < EXPORT_SECONDS or not _state["applied"]:
        return
    _state["exported"] = now
    rows, seen = [], set()
    for before, after in _state["applied"]:
        if after.key in seen:  # each row appears once per site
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
        storage.write_atomic(EXPORT_PATH, buf.getvalue(), encoding="utf-8-sig")
    except OSError:  # open in Excel - we'll try again in an hour
        pass
