"""Updates the szacowana_cena, cena_min, cena_max and marza columns in the category files.

Modes:
  python update_prices.py            median of current OLX + Allegro Lokalnie listings (folder categories)
  python update_prices.py --test     formula: new price (morele.net) minus depreciation (folder categories_test)
  python update_prices.py --margin   only recalculates the margin from the current szacowana_cena and cena_max

Options: --category gpu (one category only), --folder NAME (another folder),
--site olx (median from one site only, e.g. when Allegro Lokalnie blocks),
--only-new (only rows without an estimated price, e.g. freshly added models),
--new-prices (after update_prices_test: only copies new-item prices to the categories folder and recomputes thresholds).
The old Polish flags (--kategoria, --serwis, --tylko-nowe, --ceny-nowych, --marza) still work.

While running, the bot learns prices from offers by itself (prices.py) - this script provides the starting prices.
"""
import argparse
import configparser
import re
import statistics
import sys
import threading
from dataclasses import replace
from datetime import date
from pathlib import Path

import http_client
import prices
import storage
from categories import canonical, canonical_folder
from items import (Search, normalize, parse_price, read_rows, row_store_price, searches_for_row, shop_price, words,
                   write_rows)
from prices import round_price
from scrapers import ALLEGRO, DAMAGED, NEW, OLX, Offer, ShopProduct, fetch_morele, fetch_offers, fetch_skapiec, page_url

BASE_DIR = storage.BASE_DIR
MIN_SAMPLES = 3
# morele.net product categories that match our categories (name prefixes)
MORELE_CATEGORIES = {
    "cpu": ["procesor"],
    "motherboard": ["plyty glowne"],
    "ram": ["pamiec"],
    "gpu": ["karty graficzne"],
    "drives": ["dysk"],
    "psu": ["zasilacz"],
    "case": ["obudowy"],
    "cooling": ["chlodzeni"],
}
# category IDs on skapiec.pl (no entry = no filter, e.g. SSDs and HDDs have different IDs)
SKAPIEC_CATEGORIES = {
    "cpu": {"1"},
    "motherboard": {"13"},
    "ram": {"7"},
    "gpu": {"14"},
    "psu": {"37"},
    "case": {"11"},
}


def _morele_category_ok(category: str, product: ShopProduct) -> bool:
    allowed = MORELE_CATEGORIES.get(category)
    return not allowed or normalize(product.category).startswith(tuple(allowed))


def _skapiec_category_ok(category: str, product: ShopProduct) -> bool:
    allowed = SKAPIEC_CATEGORIES.get(category)
    return not allowed or product.category in allowed


# new-price sources: (name, fetch function, category filter)
SHOP_SOURCES = [
    ("morele.net", fetch_morele, _morele_category_ok),
    ("skapiec.pl", fetch_skapiec, _skapiec_category_ok),
]


def load_settings() -> dict:
    cfg = configparser.ConfigParser()
    cfg.read(storage.CONFIG_PATH, encoding="utf-8")
    return {
        "target_margin": cfg.getfloat("ceny", "docelowa_marza_procent", fallback=30) / 100,
        "min_share": cfg.getfloat("ceny", "minimalna_cena_procent", fallback=25) / 100,
        "pages": cfg.getint("ceny", "strony_ogloszen", fallback=2),
        "pause_min": cfg.getfloat("sprawdzanie", "przerwa_min_sekund", fallback=2),
        "pause_max": cfg.getfloat("sprawdzanie", "przerwa_max_sekund", fallback=5),
        "block_minutes": cfg.getfloat("sprawdzanie", "przerwa_po_blokadzie_minut", fallback=5),
    }


def apply_estimate(row: dict, estimate: float, count: int = 0) -> None:
    """Row prices by the same rules the bot uses (prices.price_rules): a model sold in shops - alert on every
    offer cheaper than a new one; a shop price over 3× the typical used price, or lower than it (with at least
    5 listings), is not a threshold - then, as for a discontinued model, cena_max = typical used price minus
    the target margin. cena_min filters out junk: empty boxes, 1 PLN auctions."""
    row["szacowana_cena"] = str(round_price(estimate))
    store = row_store_price(row)
    price_min, price_max, new, note = prices.price_rules(estimate, store[0] if store else None, count)
    row["cena_min"] = str(price_min)
    row["cena_max"] = str(int(price_max))
    if store and new:
        row["zrodlo_ceny_nowego"] = store[1]
    elif store and store[0] > estimate:
        row["zrodlo_ceny_nowego"] = f"odrzucona: {store[1]} (ponad {prices.MAX_NEW_TO_USED}x używanej)"
    elif store:
        row["zrodlo_ceny_nowego"] = f"podejrzana: {store[1]} (niższa niż używany)"
    update_margin(row)


def update_margin(row: dict) -> None:
    try:
        estimate, price_max = parse_price(row.get("szacowana_cena", "")), parse_price(row.get("cena_max", ""))
    except ValueError:
        return
    if estimate and price_max is not None:
        row["marza"] = f"{(estimate - price_max) / estimate:.0%}"


class UsedPrices:
    """Median of listing prices. Pages are cached, because variants of one model share the same search."""

    def __init__(self, pages: int):
        self.pages = pages
        self.cache: dict[str, list[Offer]] = {}

    def _download(self, search: Search) -> None:
        result = []
        for page in range(1, self.pages + 1):
            try:
                # when blocked, wait - better slower than computing from incomplete data
                result += fetch_offers(search.site, page_url(search.url, page), wait_if_blocked=True)
            except Exception as e:
                print(f"    błąd pobierania ({search.site}, strona {page}): {e}")
        self.cache[search.url] = result

    def prefetch(self, searches: list[Search]) -> None:
        """Downloads all pages up front: each site in a separate thread, with its own rate limit."""
        by_site: dict[str, dict[str, Search]] = {}
        for search in searches:
            if search.url not in self.cache:
                by_site.setdefault(search.site, {})[search.url] = search
        total = sum(len(s) for s in by_site.values())
        print(f"Pobieranie {total} wyszukiwań ({self.pages} str. na serwis), serwisy równolegle...")

        def worker(site_searches: list[Search]) -> None:
            for i, search in enumerate(site_searches, 1):
                self._download(search)
                if i % 20 == 0:
                    print(f"    {search.site}: {i}/{len(site_searches)}")

        threads = [threading.Thread(target=worker, args=(list(s.values()),), daemon=True) for s in by_site.values()]
        for thread in threads:
            thread.start()
        for thread in threads:
            while thread.is_alive():
                thread.join(0.5)

    def offers(self, search: Search) -> list[Offer]:
        if search.url not in self.cache:
            self._download(search)
        return self.cache[search.url]

    def estimate(self, searches: list[Search]) -> tuple[float | None, int]:
        """Median price of used offers (excluding new ones from shops and damaged ones) that describe this item -
        the same way as in the bot: title keywords, RAM kit capacity, OLX attributes."""
        prices_by_id = {}
        for search in searches:
            for offer in self.offers(search):
                if offer.price and offer.condition not in (DAMAGED, NEW) and search.describes(offer):
                    prices_by_id[offer.id] = offer.price
        samples = list(prices_by_id.values())
        if len(samples) < MIN_SAMPLES:
            return None, len(samples)
        # drop the extremes: damaged items for pennies and bundles / deterrent prices
        median = statistics.median(samples)
        trimmed = [p for p in samples if median * 0.5 <= p <= median * 2]
        if len(trimmed) < MIN_SAMPLES:
            return None, len(trimmed)
        return statistics.median(trimmed), len(trimmed)


class FormulaPrices:
    """Formula: the lowest new price from shops (or the launch price, when no longer sold) minus depreciation."""

    # a model still sold in shops doesn't lose value forever - depreciation is counted for at most this many years
    MAX_AGE_IF_SOLD = 4

    def __init__(self, formulas_path: Path):
        self.cache: dict[tuple[str, str], list[ShopProduct]] = {}  # (source, query) -> products
        self.failed: set[tuple[str, str]] = set()  # queries the shop didn't answer (e.g. a block)
        self.formulas = configparser.ConfigParser()
        self.formulas.read(formulas_path, encoding="utf-8")

    @staticmethod
    def query(row: dict) -> str:
        return row.get("nazwa") or row.get("szukaj", "")

    def _download(self, source: str, fetch, query: str) -> None:
        try:
            self.cache[(source, query)] = fetch(query)
        except http_client.Blocked as e:
            # a blocked source is skipped - the other source provides the price
            print(f"    {e} - pomijam „{query}”")
            self.cache[(source, query)] = []
            self.failed.add((source, query))
        except Exception as e:
            print(f"    błąd {source} („{query}”): {e}")
            self.cache[(source, query)] = []
            self.failed.add((source, query))

    def prefetch(self, queries: list[str]) -> None:
        """Downloads prices from all shops at once - each shop in a separate thread, with its own rate limit."""
        queries = list(dict.fromkeys(queries))
        print(f"Pobieranie cen nowych dla {len(queries)} przedmiotów ze sklepów: {', '.join(s[0] for s in SHOP_SOURCES)}...")

        def worker(source: str, fetch) -> None:
            for i, query in enumerate(queries, 1):
                self._download(source, fetch, query)
                if i % 20 == 0:
                    print(f"    {source}: {i}/{len(queries)}")

        threads = [threading.Thread(target=worker, args=(name, fetch), daemon=True) for name, fetch, _ in SHOP_SOURCES]
        for thread in threads:
            thread.start()
        for thread in threads:
            while thread.is_alive():
                thread.join(0.5)

    def new_price(self, category: str, row: dict, search: Search) -> tuple[float, str] | None:
        """The lowest new price across all shops, and the shop name."""
        launch_price = parse_price(row.get("cena_premierowa", ""))
        found = []
        for source, fetch, category_ok in SHOP_SOURCES:
            if (source, self.query(row)) not in self.cache:
                self._download(source, fetch, self.query(row))
            for product in self.cache[(source, self.query(row))]:
                if not search.title_ok(product.name) or not category_ok(category, product):
                    continue
                # much cheaper than at launch = most likely an accessory, not this product
                if launch_price and product.price < launch_price * 0.4:
                    continue
                found.append((product.price, source))
        return min(found) if found else None

    def estimate(self, category: str, row: dict, search: Search) -> float | None:
        drop_start = self.formulas.getfloat(category, "spadek_na_start", fallback=25) / 100
        drop_yearly = self.formulas.getfloat(category, "spadek_roczny", fallback=15) / 100
        launch_price = parse_price(row.get("cena_premierowa", ""))
        year = parse_price(row.get("rok_premiery", ""))

        # (new price, source) - both variants are computed and the lower one wins, because old models
        # still sitting in shops are often heavily overpriced
        candidates = []
        shop = self.new_price(category, row, search)
        kept = False
        if not shop and any((source, self.query(row)) in self.failed for source, _, _ in SHOP_SOURCES):
            # the shop blocked requests or didn't respond - keep the previous price (with its check date)
            shop, kept = row_store_price(row), True
        shop_price = shop[0] if shop else None
        if shop:
            candidates.append(shop)
        if launch_price and year:
            age = max(0, date.today().year - int(year))
            if shop_price:
                age = min(age, self.MAX_AGE_IF_SOLD)
            candidates.append((launch_price * (1 - drop_yearly) ** age, f"premiera {int(year)}"))
        if not candidates:
            return None

        # zrodlo_ceny_nowego says where cena_nowego comes from: a shop or the launch price (discontinued model)
        row["cena_nowego"] = str(round_price(shop_price or launch_price))
        row["zrodlo_ceny_nowego"] = shop[1] if shop else f"premiera {int(year)}" if year else "premiera"
        if not kept:
            row["data_ceny_nowego"] = date.today().isoformat() if shop else ""
        return min(candidates)[0] * (1 - drop_start)


def ensure_columns(headers: list[str], columns: list[str], before: str) -> None:
    """Inserts missing columns before the `before` column (or at the end)."""
    for column in columns:
        if column not in headers:
            headers.insert(headers.index(before) if before in headers else len(headers), column)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Aktualizacja szacowanych cen w plikach kategorii")
    parser.add_argument("--test", action="store_true", help="ceny ze wzoru (cena nowego - utrata wartości)")
    parser.add_argument("--margin", "--marza", dest="margin", action="store_true", help="tylko przelicz marżę")
    parser.add_argument("--category", "--kategoria", dest="category", help="tylko ta kategoria (nazwa pliku bez .csv)")
    parser.add_argument("--folder", help="folder kategorii")
    parser.add_argument("--site", "--serwis", dest="site", choices=["olx", "allegro"],
                        help="mediana tylko z ogłoszeń tego serwisu")
    parser.add_argument("--only-new", "--tylko-nowe", dest="only_new", action="store_true",
                        help="tylko wiersze bez szacowanej ceny")
    parser.add_argument("--new-prices", "--ceny-nowych", dest="new_prices", action="store_true",
                        help="tylko przepisz ceny nowych sztuk z categories_test i przelicz progi (bez pobierania ogłoszeń)")
    return parser.parse_args()


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    args = parse_args()

    settings = load_settings()
    prices.settings.update(min_share=settings["min_share"], margin=settings["target_margin"])
    folder = BASE_DIR / canonical_folder(args.folder or ("categories_test" if args.test else "categories"))
    paths = sorted(folder.glob(f"{canonical(args.category) if args.category else '*'}.csv"))
    if not paths:
        print(f"Brak plików CSV w {folder}")
        return
    if args.new_prices:
        copy_shop_prices(paths)
        return

    http_client.settings.update(
        pause_min=settings["pause_min"],
        pause_max=max(settings["pause_min"], settings["pause_max"]),
        block_minutes=settings["block_minutes"],
    )
    used = UsedPrices(settings["pages"])
    formula = FormulaPrices(BASE_DIR / "depreciation.ini")

    def selected(row: dict) -> bool:
        return not args.only_new or not row.get("szacowana_cena")

    if args.test:
        formula.prefetch([FormulaPrices.query(row) for path in paths for row in read_rows(path)[1] if selected(row)])
    elif not args.margin:
        to_fetch = []
        for path in paths:
            for row in read_rows(path)[1]:
                try:
                    to_fetch += row_searches(canonical(path.stem), row, args.site) if selected(row) else []
                except ValueError:
                    pass
        used.prefetch(to_fetch)

    for path in paths:
        category = canonical(path.stem)
        headers, rows = read_rows(path)
        print(f"== {category} ({len(rows)} przedmiotów)")
        if args.test:
            ensure_columns(headers, ["data_ceny_nowego"], "szacowana_cena")
        elif not args.margin:
            ensure_columns(headers, ["cena_nowego", "zrodlo_ceny_nowego", "data_ceny_nowego", "zrodlo_szacunku"],
                           "szacowana_cena")
            test_rows = test_folder_rows(path.name)
            for row in rows:
                if selected(row):
                    copy_shop_price(row, test_rows.get(row.get("nazwa", ""), {}))
            estimates = own_estimates(category, rows, used, args.site, selected)
            fallback = Fallbacks(category, rows, estimates, used, args.site)
            retention = f", używany typowo {fallback.retention:.0%} ceny nowego" if fallback.retention else ""
            print(f"  wiersze z ceną z ogłoszeń: {len(estimates)}{retention}")

        for row in rows:
            name = row.get("nazwa") or row.get("szukaj", "")
            if args.margin:
                update_margin(row)
                continue
            if not selected(row):
                continue
            try:
                searches = row_searches(category, row, args.site)
            except ValueError as e:
                print(f"  {name}: pominięto ({e})")
                continue
            if not searches:
                continue

            count = 0
            if args.test:
                estimate = formula.estimate(category, row, searches[0])
                info = row.get("zrodlo_ceny_nowego", "")
            else:
                estimate, count = estimates.get(name, (None, 0))
                info = f"ogłoszenia ({count})"
                if estimate is None:
                    estimate, info, count = fallback.estimate(row, searches[0])
                if estimate is not None:
                    row["zrodlo_szacunku"] = info

            if estimate is None:
                print(f"  {name}: za mało danych ({info or 'brak ceny nowego i premierowej'}) - bez zmian")
                continue
            apply_estimate(row, estimate, count)
            print(f"  {name}: {row['szacowana_cena']} zł (max {row['cena_max']} zł, {info})")
        write_rows(path, headers, rows)
    print("Gotowe.")


def row_searches(category: str, row: dict, site: str | None = None) -> list[Search]:
    """The row's searches, optionally on one site only. Prices are computed from Polish sites (without eBay)."""
    return [s for s in searches_for_row(category, row) if s.site == site or site is None and s.site in (OLX, ALLEGRO)]


def listing_count(row: dict) -> int:
    """How many listings the estimated price was computed from ("ogłoszenia (12)", "ogłoszenia modelu RTX 3060 (24)")."""
    count = re.match(r"ogłoszenia (?:modelu .* )?\((\d+)\)$", row.get("zrodlo_szacunku", ""))
    return int(count.group(1)) if count else 0


def copy_shop_prices(paths: list[Path]) -> None:
    """After update_prices_test: new shop prices into the categories folder and thresholds recomputed, without
    downloading listings."""
    for path in paths:
        headers, rows = read_rows(path)
        ensure_columns(headers, ["cena_nowego", "zrodlo_ceny_nowego", "data_ceny_nowego"], "szacowana_cena")
        test_rows = test_folder_rows(path.name)
        changed = 0
        for row in rows:
            before = row.get("cena_nowego", "")
            copy_shop_price(row, test_rows.get(row.get("nazwa", ""), {}))
            estimate = parse_price(row.get("szacowana_cena", "") or "")
            if estimate:
                apply_estimate(row, estimate, listing_count(row))
            changed += row.get("cena_nowego", "") != before
        write_rows(path, headers, rows)
        print(f"== {path.stem}: zmieniona cena nowego w {changed} z {len(rows)} wierszy")


def copy_shop_price(row: dict, test_row: dict) -> None:
    """New-item shop price from the categories_test folder (update_prices_test fetches it there). Raw, even
    when rejected - apply_estimate checks whether it's credible against the price from listings."""
    shop = row_store_price(test_row)
    row["cena_nowego"], row["zrodlo_ceny_nowego"] = (str(int(shop[0])), shop[1]) if shop else ("", "")
    row["data_ceny_nowego"] = test_row.get("data_ceny_nowego", "") if shop else ""


def own_estimates(category: str, rows: list[dict], used: UsedPrices, site: str | None,
                  selected) -> dict[str, tuple[float, int]]:
    """Median from listings for the rows being recalculated; other rows (with --only-new) contribute the price
    from the file if it was computed from listings - useful as a fallback for new rows."""
    result = {}
    for row in rows:
        name = row.get("nazwa") or row.get("szukaj", "")
        if not selected(row):
            source, price = row.get("zrodlo_szacunku", ""), parse_price(row.get("szacowana_cena", "") or "")
            count = re.search(r"^ogłoszenia \((\d+)\)$", source)
            if price and count:
                result[name] = (price, int(count.group(1)))
            continue
        try:
            searches = row_searches(category, row, site)
        except ValueError:
            continue
        if searches:
            estimate, count = used.estimate(searches)
            if estimate is not None:
                result[name] = (estimate, count)
    return result


class Fallbacks:
    """Price for a row without its own listings, in order: the whole model (e.g. all RTX 3060 - subcategory),
    similar items (RAM of the same type and capacity, a drive of the same kind and capacity; failing that,
    price per GB / TB), and finally the new price × the typical used-to-new ratio in the category."""

    def __init__(self, category: str, rows: list[dict], estimates: dict[str, tuple[float, int]], used: UsedPrices,
                 site: str | None):
        self.category = category
        self.subcategory = subcategory_estimates(category, rows, used, site)
        self.groups: dict[str, list[float]] = {}
        self.per_unit: dict[str, list[float]] = {}
        ratios = []
        for row in rows:
            name = row.get("nazwa") or row.get("szukaj", "")
            if name not in estimates:
                continue
            price = estimates[name][0]
            key, unit = self.keys(row)
            if key:
                self.groups.setdefault(key, []).append(price)
            if unit:
                self.per_unit.setdefault(unit[0], []).append(price / unit[1])
            new = shop_price(row) or (row_store_price(row) or (None,))[0]
            if new and 0.2 <= price / new <= 1.1:
                ratios.append(price / new)
        self.retention = statistics.median(ratios) if len(ratios) >= 5 else None

    def keys(self, row: dict) -> tuple[str, tuple[str, float] | None]:
        """(group of similar items, (unit-price kind, number of GB/TB)) - e.g. ("ram ddr4 16gb", ("ddr4", 16))."""
        search = Search(category=self.category, name=row.get("nazwa", ""), site="", url="", price_min=None, price_max=None)
        key = prices.group_key(search)
        size = re.search(r"(?<![\d.])(\d+)\s*(gb|tb)", normalize(search.name))
        if not key or not size:
            return key, None
        amount = int(size.group(1)) / (1000 if size.group(2) == "gb" and self.category == "drives" else 1)
        return key, (key.split()[1] if self.category == "ram" else key.split()[0], amount)

    def estimate(self, row: dict, search: Search) -> tuple[float | None, str, int]:
        model = row.get("podkategoria")
        if model in self.subcategory:
            estimate, count = self.subcategory[model]
            return estimate, f"ogłoszenia modelu {model} ({count})", count
        key, unit = self.keys(row)
        if key and len(self.groups.get(key, [])) >= 2:
            group_prices = self.groups[key]
            return statistics.median(group_prices), f"podobne: {key} ({len(group_prices)} wierszy)", 0
        if unit and len(self.per_unit.get(unit[0], [])) >= 3:
            per = statistics.median(self.per_unit[unit[0]])
            unit_label = "zł/GB" if self.category == "ram" else "zł/TB"
            return per * unit[1], f"cena za GB/TB ({unit[0]}: {per:.0f} {unit_label})", 0
        new = (row_store_price(row) or (None,))[0]
        if new and self.retention:
            return new * self.retention, f"cena nowego × {self.retention:.0%} (typowo w kategorii)", 0
        return None, "", 0


def subcategory_estimates(category: str, rows: list[dict], used: UsedPrices,
                          site: str | None = None) -> dict[str, tuple[float, int]]:
    """Median for a whole subcategory (e.g. all RTX 3060 regardless of variant).
    The subcategory's required words = those that all of its rows have."""
    groups: dict[str, list[dict]] = {}
    for row in rows:
        if row.get("podkategoria"):
            groups.setdefault(row["podkategoria"], []).append(row)
    result = {}
    for subcategory, sub_rows in groups.items():
        if len(sub_rows) < 2:  # one row = the same as its own listings
            continue
        try:
            searches = row_searches(category, sub_rows[0], site)
        except ValueError:
            continue
        if not searches:
            continue
        common = set(searches[0].required)
        for row in sub_rows[1:]:
            common &= set(words(row.get("wymagane_slowa", "")))
        excluded = set(searches[0].excluded)
        for row in sub_rows[1:]:
            excluded &= set(words(row.get("wykluczone_slowa", "")))
        model_searches = [replace(s, required=[w for w in s.required if w in common], excluded=sorted(excluded))
                          for s in searches]
        estimate, count = used.estimate(model_searches)
        if estimate is not None:
            result[subcategory] = (estimate, count)
    return result


def test_folder_rows(file_name: str) -> dict[str, dict]:
    """Rows from the categories_test folder, by item name."""
    path = BASE_DIR / "categories_test" / file_name
    return {row.get("nazwa", ""): row for row in read_rows(path)[1]} if path.exists() else {}


if __name__ == "__main__":
    try:
        main()
    except PermissionError as e:
        print(f"Nie można zapisać pliku - zamknij go w Excelu i spróbuj ponownie ({e.filename})")
