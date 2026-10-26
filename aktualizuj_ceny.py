"""Aktualizuje kolumny szacowana_cena, cena_min, cena_max i marza w plikach kategorii.

Tryby:
  python aktualizuj_ceny.py              mediana cen z obecnych ogłoszeń OLX + Allegro Lokalnie (folder kategorie)
  python aktualizuj_ceny.py --test       wzór: cena nowego (morele.net) minus utrata wartości (folder kategorie_test)
  python aktualizuj_ceny.py --marza      tylko przelicza marżę z obecnych szacowana_cena i cena_max

Dodatkowo: --kategoria gpu (tylko jedna kategoria), --folder NAZWA (inny folder),
--serwis olx (mediana tylko z jednego serwisu, np. gdy Allegro Lokalnie blokuje),
--tylko-nowe (tylko wiersze bez szacowanej ceny, np. świeżo dopisane modele),
--ceny-nowych (po aktualizuj_ceny_test: tylko przepisuje ceny nowych sztuk do folderu kategorie i liczy progi).

Bot w trakcie pracy sam uczy się cen z ofert (ceny.py) - ten skrypt daje ceny startowe.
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

import ceny
import http_client
from ceny import round_price
from items import (Search, normalize, parse_price, read_rows, row_store_price, searches_for_row, shop_price, words,
                   write_rows)
from scrapers import ALLEGRO, DAMAGED, NEW, OLX, Offer, ShopProduct, fetch_morele, fetch_offers, fetch_skapiec, page_url

BASE_DIR = Path(__file__).parent
MIN_SAMPLES = 3
# kategorie produktów na morele.net, które pasują do naszych kategorii (początki nazw)
MORELE_CATEGORIES = {
    "procesor": ["procesor"],
    "plytaglowna": ["plyty glowne"],
    "ram": ["pamiec"],
    "gpu": ["karty graficzne"],
    "dyski": ["dysk"],
    "zasilacze": ["zasilacz"],
    "obudowa": ["obudowy"],
    "chlodzenie": ["chlodzeni"],
}
# numery kategorii na skapiec.pl (brak wpisu = bez filtra, np. dyski SSD i HDD mają różne numery)
SKAPIEC_CATEGORIES = {
    "procesor": {"1"},
    "plytaglowna": {"13"},
    "ram": {"7"},
    "gpu": {"14"},
    "zasilacze": {"37"},
    "obudowa": {"11"},
}


def _morele_category_ok(category: str, product: ShopProduct) -> bool:
    allowed = MORELE_CATEGORIES.get(category)
    return not allowed or normalize(product.category).startswith(tuple(allowed))


def _skapiec_category_ok(category: str, product: ShopProduct) -> bool:
    allowed = SKAPIEC_CATEGORIES.get(category)
    return not allowed or product.category in allowed


# źródła cen nowych: (nazwa, pobieranie, filtr kategorii)
SHOP_SOURCES = [
    ("morele.net", fetch_morele, _morele_category_ok),
    ("skapiec.pl", fetch_skapiec, _skapiec_category_ok),
]


def load_settings() -> dict:
    cfg = configparser.ConfigParser()
    cfg.read(BASE_DIR / "config.ini", encoding="utf-8")
    return {
        "target_margin": cfg.getfloat("ceny", "docelowa_marza_procent", fallback=30) / 100,
        "min_share": cfg.getfloat("ceny", "minimalna_cena_procent", fallback=25) / 100,
        "pages": cfg.getint("ceny", "strony_ogloszen", fallback=2),
        "pause_min": cfg.getfloat("sprawdzanie", "przerwa_min_sekund", fallback=2),
        "pause_max": cfg.getfloat("sprawdzanie", "przerwa_max_sekund", fallback=5),
        "block_minutes": cfg.getfloat("sprawdzanie", "przerwa_po_blokadzie_minut", fallback=5),
    }


def apply_estimate(row: dict, estimate: float, count: int = 0) -> None:
    """Ceny wiersza według tych samych zasad, których używa bot (ceny.price_rules): model w sklepach -
    powiadomienie o każdej ofercie tańszej od nowej sztuki; cena sklepu ponad 3× wyższa od typowej używanej
    albo niższa od niej (przy min. 5 ogłoszeniach) nie jest progiem - wtedy jak przy modelu wycofanym
    cena_max = typowa używana minus docelowa marża. cena_min odcina śmieci: pudełka, licytacje od 1 zł."""
    row["szacowana_cena"] = str(round_price(estimate))
    store = row_store_price(row)
    price_min, price_max, new, note = ceny.price_rules(estimate, store[0] if store else None, count)
    row["cena_min"] = str(price_min)
    row["cena_max"] = str(int(price_max))
    if store and new:
        row["zrodlo_ceny_nowego"] = store[1]
    elif store and store[0] > estimate:
        row["zrodlo_ceny_nowego"] = f"odrzucona: {store[1]} (ponad {ceny.MAX_NEW_TO_USED}x używanej)"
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
    """Mediana cen z ogłoszeń. Strony są zapamiętywane, bo wersje jednego modelu mają to samo wyszukiwanie."""

    def __init__(self, pages: int):
        self.pages = pages
        self.cache: dict[str, list[Offer]] = {}

    def _download(self, search: Search) -> None:
        result = []
        for page in range(1, self.pages + 1):
            try:
                # przy blokadzie czekamy - lepiej wolniej niż liczyć z niepełnych danych
                result += fetch_offers(search.site, page_url(search.url, page), wait_if_blocked=True)
            except Exception as e:
                print(f"    błąd pobierania ({search.site}, strona {page}): {e}")
        self.cache[search.url] = result

    def prefetch(self, searches: list[Search]) -> None:
        """Pobiera wszystkie strony z góry: każdy serwis w osobnym wątku, z własnym limitem tempa."""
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
        """Mediana cen używanych (bez nowych ze sklepów i uszkodzonych) ofert, które opisują ten przedmiot -
        tak samo jak w bocie: słowa z tytułu, pojemność zestawów RAM, parametry z OLX."""
        prices = {}
        for search in searches:
            for offer in self.offers(search):
                if offer.price and offer.condition not in (DAMAGED, NEW) and search.describes(offer):
                    prices[offer.id] = offer.price
        samples = list(prices.values())
        if len(samples) < MIN_SAMPLES:
            return None, len(samples)
        # odrzucamy skrajności: uszkodzone za grosze i zestawy/odstraszające ceny
        median = statistics.median(samples)
        trimmed = [p for p in samples if median * 0.5 <= p <= median * 2]
        if len(trimmed) < MIN_SAMPLES:
            return None, len(trimmed)
        return statistics.median(trimmed), len(trimmed)


class FormulaPrices:
    """Wzór: najniższa cena nowego ze sklepów (albo premierowa, gdy już nie ma w sklepach) minus utrata wartości."""

    # model nadal w sklepach nie traci wartości w nieskończoność - liczymy spadek za co najwyżej tyle lat
    MAX_AGE_IF_SOLD = 4

    def __init__(self, formulas_path: Path):
        self.cache: dict[tuple[str, str], list[ShopProduct]] = {}  # (źródło, zapytanie) -> produkty
        self.failed: set[tuple[str, str]] = set()  # zapytania, na które sklep nie odpowiedział (np. blokada)
        self.formulas = configparser.ConfigParser()
        self.formulas.read(formulas_path, encoding="utf-8")

    @staticmethod
    def query(row: dict) -> str:
        return row.get("nazwa") or row.get("szukaj", "")

    def _download(self, source: str, fetch, query: str) -> None:
        try:
            self.cache[(source, query)] = fetch(query)
        except http_client.Blocked as e:
            # zablokowane źródło pomijamy - cenę da drugie źródło
            print(f"    {e} - pomijam „{query}”")
            self.cache[(source, query)] = []
            self.failed.add((source, query))
        except Exception as e:
            print(f"    błąd {source} („{query}”): {e}")
            self.cache[(source, query)] = []
            self.failed.add((source, query))

    def prefetch(self, queries: list[str]) -> None:
        """Pobiera ceny ze wszystkich sklepów naraz - każdy sklep w osobnym wątku, z własnym limitem tempa."""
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
        """Najniższa cena nowego ze wszystkich sklepów i nazwa sklepu."""
        launch_price = parse_price(row.get("cena_premierowa", ""))
        found = []
        for source, fetch, category_ok in SHOP_SOURCES:
            if (source, self.query(row)) not in self.cache:
                self._download(source, fetch, self.query(row))
            for product in self.cache[(source, self.query(row))]:
                if not search.title_ok(product.name) or not category_ok(category, product):
                    continue
                # dużo taniej niż na premierze = najpewniej akcesorium, a nie ten produkt
                if launch_price and product.price < launch_price * 0.4:
                    continue
                found.append((product.price, source))
        return min(found) if found else None

    def estimate(self, category: str, row: dict, search: Search) -> float | None:
        drop_start = self.formulas.getfloat(category, "spadek_na_start", fallback=25) / 100
        drop_yearly = self.formulas.getfloat(category, "spadek_roczny", fallback=15) / 100
        launch_price = parse_price(row.get("cena_premierowa", ""))
        year = parse_price(row.get("rok_premiery", ""))

        # (cena nowego, źródło) - liczymy oba warianty i bierzemy niższy, bo stare modele
        # leżące jeszcze w sklepach bywają mocno zawyżone
        candidates = []
        shop = self.new_price(category, row, search)
        kept = False
        if not shop and any((source, self.query(row)) in self.failed for source, _, _ in SHOP_SOURCES):
            # sklep zablokował zapytania albo nie odpowiedział - zostaje poprzednia cena (z datą jej sprawdzenia)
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

        # zrodlo_ceny_nowego mówi, skąd jest cena_nowego: sklep albo premiera (model wycofany)
        row["cena_nowego"] = str(round_price(shop_price or launch_price))
        row["zrodlo_ceny_nowego"] = shop[1] if shop else f"premiera {int(year)}" if year else "premiera"
        if not kept:
            row["data_ceny_nowego"] = date.today().isoformat() if shop else ""
        return min(candidates)[0] * (1 - drop_start)


def ensure_columns(headers: list[str], columns: list[str], before: str) -> None:
    """Dopisuje brakujące kolumny przed kolumną `before` (albo na końcu)."""
    for column in columns:
        if column not in headers:
            headers.insert(headers.index(before) if before in headers else len(headers), column)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Aktualizacja szacowanych cen w plikach kategorii")
    parser.add_argument("--test", action="store_true", help="ceny ze wzoru (cena nowego - utrata wartości)")
    parser.add_argument("--marza", action="store_true", help="tylko przelicz marżę")
    parser.add_argument("--kategoria", help="tylko ta kategoria (nazwa pliku bez .csv)")
    parser.add_argument("--folder", help="folder kategorii")
    parser.add_argument("--serwis", choices=["olx", "allegro"], help="mediana tylko z ogłoszeń tego serwisu")
    parser.add_argument("--tylko-nowe", action="store_true", help="tylko wiersze bez szacowanej ceny")
    parser.add_argument("--ceny-nowych", action="store_true",
                        help="tylko przepisz ceny nowych sztuk z kategorie_test i przelicz progi (bez pobierania ogłoszeń)")
    args = parser.parse_args()

    settings = load_settings()
    ceny.settings.update(min_share=settings["min_share"], margin=settings["target_margin"])
    folder = BASE_DIR / (args.folder or ("kategorie_test" if args.test else "kategorie"))
    paths = sorted(folder.glob(f"{args.kategoria or '*'}.csv"))
    if not paths:
        print(f"Brak plików CSV w {folder}")
        return
    if args.ceny_nowych:
        copy_shop_prices(paths)
        return

    http_client.settings.update(
        pause_min=settings["pause_min"],
        pause_max=max(settings["pause_min"], settings["pause_max"]),
        block_minutes=settings["block_minutes"],
    )
    used = UsedPrices(settings["pages"])
    formula = FormulaPrices(BASE_DIR / "wzory_test.ini")

    def selected(row: dict) -> bool:
        return not args.tylko_nowe or not row.get("szacowana_cena")

    if args.test:
        formula.prefetch([FormulaPrices.query(row) for path in paths for row in read_rows(path)[1] if selected(row)])
    elif not args.marza:
        to_fetch = []
        for path in paths:
            for row in read_rows(path)[1]:
                try:
                    to_fetch += row_searches(path.stem, row, args.serwis) if selected(row) else []
                except ValueError:
                    pass
        used.prefetch(to_fetch)

    for path in paths:
        category = path.stem
        headers, rows = read_rows(path)
        print(f"== {category} ({len(rows)} przedmiotów)")
        if args.test:
            ensure_columns(headers, ["data_ceny_nowego"], "szacowana_cena")
        elif not args.marza:
            ensure_columns(headers, ["cena_nowego", "zrodlo_ceny_nowego", "data_ceny_nowego", "zrodlo_szacunku"],
                           "szacowana_cena")
            test_rows = test_folder_rows(path.name)
            for row in rows:
                if selected(row):
                    copy_shop_price(row, test_rows.get(row.get("nazwa", ""), {}))
            estimates = own_estimates(category, rows, used, args.serwis, selected)
            fallback = Fallbacks(category, rows, estimates, used, args.serwis)
            retention = f", używany typowo {fallback.retention:.0%} ceny nowego" if fallback.retention else ""
            print(f"  wiersze z ceną z ogłoszeń: {len(estimates)}{retention}")

        for row in rows:
            name = row.get("nazwa") or row.get("szukaj", "")
            if args.marza:
                update_margin(row)
                continue
            if not selected(row):
                continue
            try:
                searches = row_searches(category, row, args.serwis)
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
    """Wyszukiwania wiersza, opcjonalnie tylko w jednym serwisie. Ceny liczymy z polskich serwisów (bez eBay)."""
    return [s for s in searches_for_row(category, row) if s.site == site or site is None and s.site in (OLX, ALLEGRO)]


def listing_count(row: dict) -> int:
    """Z ilu ogłoszeń policzono szacowaną cenę („ogłoszenia (12)”, „ogłoszenia modelu RTX 3060 (24)”)."""
    count = re.match(r"ogłoszenia (?:modelu .* )?\((\d+)\)$", row.get("zrodlo_szacunku", ""))
    return int(count.group(1)) if count else 0


def copy_shop_prices(paths: list[Path]) -> None:
    """Po aktualizuj_ceny_test: nowe ceny ze sklepów do folderu kategorie i progi od nowa, bez pobierania ogłoszeń."""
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
    """Cena nowej sztuki ze sklepu - z folderu kategorie_test (tam pobiera ją aktualizuj_ceny_test). Surowa,
    także odrzucona - czy jest wiarygodna, sprawdza apply_estimate względem ceny z ogłoszeń."""
    shop = row_store_price(test_row)
    row["cena_nowego"], row["zrodlo_ceny_nowego"] = (str(int(shop[0])), shop[1]) if shop else ("", "")
    row["data_ceny_nowego"] = test_row.get("data_ceny_nowego", "") if shop else ""


def own_estimates(category: str, rows: list[dict], used: UsedPrices, site: str | None,
                  selected) -> dict[str, tuple[float, int]]:
    """Mediana z ogłoszeń dla wierszy do przeliczenia; pozostałe wiersze (przy --tylko-nowe) dają cenę z pliku,
    jeśli była policzona z ogłoszeń - przydaje się do cen zapasowych dla nowych wierszy."""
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
    """Cena dla wiersza bez własnych ogłoszeń, po kolei: cały model (np. wszystkie RTX 3060 - podkategoria),
    podobne przedmioty (RAM tego samego typu i pojemności, dysk tego samego rodzaju i pojemności; gdy brak -
    cena za GB / TB), a na końcu cena nowego × typowy % wartości używanego w tej kategorii."""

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
        """(grupa podobnych, (rodzaj ceny jednostkowej, liczba GB/TB)) - np. („ram ddr4 16gb”, („ddr4”, 16))."""
        search = Search(category=self.category, name=row.get("nazwa", ""), site="", url="", price_min=None, price_max=None)
        key = ceny.group_key(search)
        size = re.search(r"(?<![\d.])(\d+)\s*(gb|tb)", normalize(search.name))
        if not key or not size:
            return key, None
        amount = int(size.group(1)) / (1000 if size.group(2) == "gb" and self.category == "dyski" else 1)
        return key, (key.split()[1] if self.category == "ram" else key.split()[0], amount)

    def estimate(self, row: dict, search: Search) -> tuple[float | None, str, int]:
        model = row.get("podkategoria")
        if model in self.subcategory:
            estimate, count = self.subcategory[model]
            return estimate, f"ogłoszenia modelu {model} ({count})", count
        key, unit = self.keys(row)
        if key and len(self.groups.get(key, [])) >= 2:
            prices = self.groups[key]
            return statistics.median(prices), f"podobne: {key} ({len(prices)} wierszy)", 0
        if unit and len(self.per_unit.get(unit[0], [])) >= 3:
            per = statistics.median(self.per_unit[unit[0]])
            label = "zł/GB" if self.category == "ram" else "zł/TB"
            return per * unit[1], f"cena za GB/TB ({unit[0]}: {per:.0f} {label})", 0
        new = (row_store_price(row) or (None,))[0]
        if new and self.retention:
            return new * self.retention, f"cena nowego × {self.retention:.0%} (typowo w kategorii)", 0
        return None, "", 0


def subcategory_estimates(category: str, rows: list[dict], used: UsedPrices,
                          site: str | None = None) -> dict[str, tuple[float, int]]:
    """Mediana dla całej podkategorii (np. wszystkie RTX 3060 niezależnie od wersji).
    Wymagane słowa podkategorii = te, które mają wszystkie jej wiersze."""
    groups: dict[str, list[dict]] = {}
    for row in rows:
        if row.get("podkategoria"):
            groups.setdefault(row["podkategoria"], []).append(row)
    result = {}
    for subcategory, sub_rows in groups.items():
        if len(sub_rows) < 2:  # jeden wiersz = to samo co jego własne ogłoszenia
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
    """Wiersze z folderu kategorie_test, po nazwie przedmiotu."""
    path = BASE_DIR / "kategorie_test" / file_name
    return {row.get("nazwa", ""): row for row in read_rows(path)[1]} if path.exists() else {}


if __name__ == "__main__":
    try:
        main()
    except PermissionError as e:
        print(f"Nie można zapisać pliku - zamknij go w Excelu i spróbuj ponownie ({e.filename})")
