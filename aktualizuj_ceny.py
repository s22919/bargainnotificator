"""Aktualizuje kolumny szacowana_cena, cena_max i marza w plikach kategorii.

Tryby:
  python aktualizuj_ceny.py              mediana cen z obecnych ogłoszeń OLX + Allegro Lokalnie (folder kategorie)
  python aktualizuj_ceny.py --test       wzór: cena nowego (morele.net) minus utrata wartości (folder kategorie_test)
  python aktualizuj_ceny.py --marza      tylko przelicza marżę z obecnych szacowana_cena i cena_max

Dodatkowo: --kategoria gpu (tylko jedna kategoria), --folder NAZWA (inny folder),
--serwis olx (mediana tylko z jednego serwisu, np. gdy Allegro Lokalnie blokuje).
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
from items import Search, normalize, parse_price, read_rows, searches_for_row, shop_price, words, write_rows
from scrapers import ALLEGRO, OLX, Offer, ShopProduct, fetch_morele, fetch_offers, fetch_skapiec, page_url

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


MAX_NEW_TO_USED = 3
REJECTED = re.compile(r"^odrzucona: (.*) \(ponad \d+x używanej\)$")


def raw_shop_price(row: dict) -> tuple[float, str] | None:
    """Cena ze sklepu i nazwa sklepu, także gdy w tym folderze została odrzucona (porównanie z inną ceną używanej)."""
    source = row.get("zrodlo_ceny_nowego", "")
    rejected = REJECTED.match(source)
    source = rejected.group(1) if rejected else source
    return (price, source) if (price := shop_price({**row, "zrodlo_ceny_nowego": source})) else None


def round_price(price: float) -> int:
    step = 10 if price >= 200 else 5
    return int(round(price / step) * step)


def apply_estimate(row: dict, estimate: float, target_margin: float, min_share: float) -> None:
    """Model w sklepach: powiadomienie o każdej ofercie tańszej od nowej sztuki.
    Model wycofany: cena_max = szacowana cena używanego minus docelowa marża.
    cena_min odcina śmieci: pudełka, licytacje od 1 zł, fałszywe ceny."""
    row["szacowana_cena"] = str(round_price(estimate))
    row["cena_min"] = str(round_price(estimate * min_share))
    new_price = shop_price(row)
    # cena „nowego” kilka razy wyższa niż używanego to zwykle zestaw kilku sztuk, złe dopasowanie w sklepie
    # albo resztki po absurdalnej cenie - wtedy przedmiot liczymy jak wycofany
    if new_price and new_price > MAX_NEW_TO_USED * estimate:
        row["zrodlo_ceny_nowego"] = f"odrzucona: {row['zrodlo_ceny_nowego']} (ponad {MAX_NEW_TO_USED}x używanej)"
        new_price = None
    row["cena_max"] = str(int(new_price) if new_price else round_price(estimate * (1 - target_margin)))
    update_margin(row)


def update_margin(row: dict) -> None:
    try:
        estimate, price_max = parse_price(row.get("szacowana_cena", "")), parse_price(row.get("cena_max", ""))
    except ValueError:
        return
    if estimate and price_max is not None:
        row["marza"] = f"{(estimate - price_max) / estimate:.0%}"


class UsedPrices:
    """Mediana cen z ogłoszeń. Strony są zapamiętywane, bo wersje jednej karty mają to samo wyszukiwanie."""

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
        prices = {}
        for search in searches:
            for offer in self.offers(search):
                if offer.price and search.title_ok(offer.title):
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
        except Exception as e:
            print(f"    błąd {source} („{query}”): {e}")
            self.cache[(source, query)] = []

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
        return min(candidates)[0] * (1 - drop_start)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Aktualizacja szacowanych cen w plikach kategorii")
    parser.add_argument("--test", action="store_true", help="ceny ze wzoru (cena nowego - utrata wartości)")
    parser.add_argument("--marza", action="store_true", help="tylko przelicz marżę")
    parser.add_argument("--kategoria", help="tylko ta kategoria (nazwa pliku bez .csv)")
    parser.add_argument("--folder", help="folder kategorii")
    parser.add_argument("--serwis", choices=["olx", "allegro"], help="mediana tylko z ogłoszeń tego serwisu")
    args = parser.parse_args()

    settings = load_settings()
    folder = BASE_DIR / (args.folder or ("kategorie_test" if args.test else "kategorie"))
    paths = sorted(folder.glob(f"{args.kategoria or '*'}.csv"))
    if not paths:
        print(f"Brak plików CSV w {folder}")
        return

    http_client.settings.update(
        pause_min=settings["pause_min"],
        pause_max=max(settings["pause_min"], settings["pause_max"]),
        block_minutes=settings["block_minutes"],
    )
    used = UsedPrices(settings["pages"])
    formula = FormulaPrices(BASE_DIR / "wzory_test.ini")

    if args.test:
        formula.prefetch([FormulaPrices.query(row) for path in paths for row in read_rows(path)[1]])
    elif not args.marza:
        to_fetch = []
        for path in paths:
            for row in read_rows(path)[1]:
                try:
                    to_fetch += row_searches(path.stem, row, args.serwis)
                except ValueError:
                    pass
        used.prefetch(to_fetch)

    for path in paths:
        category = path.stem
        headers, rows = read_rows(path)
        print(f"== {category} ({len(rows)} przedmiotów)")
        if not args.test and not args.marza:
            for column in ("cena_nowego", "zrodlo_ceny_nowego", "zrodlo_szacunku"):
                if column not in headers:
                    headers.insert(headers.index("szacowana_cena") if "szacowana_cena" in headers else len(headers), column)
            subcategory_prices = subcategory_estimates(category, rows, used, args.serwis)
            test_rows = test_folder_rows(path.name)
            formula_prices = test_folder_prices(test_rows)
            factor = formula_calibration(category, rows, used, formula_prices, args.serwis)
            print(f"  poprawka wzoru względem ogłoszeń: × {factor:.2f}")

        for row in rows:
            name = row.get("nazwa") or row.get("szukaj", "")
            if args.marza:
                update_margin(row)
                continue
            try:
                searches = row_searches(category, row, args.serwis)
            except ValueError as e:
                print(f"  {name}: pominięto ({e})")
                continue
            if not searches:
                continue

            if args.test:
                estimate = formula.estimate(category, row, searches[0])
                info = row.get("zrodlo_ceny_nowego", "")
            else:
                # cena nowej sztuki ze sklepu - z folderu kategorie_test (tam pobiera ją aktualizuj_ceny_test)
                # (surowa cena ze sklepu - czy jest wiarygodna, sprawdza apply_estimate względem ceny z ogłoszeń)
                shop = raw_shop_price(test_rows.get(name, {}))
                row["cena_nowego"], row["zrodlo_ceny_nowego"] = (str(int(shop[0])), shop[1]) if shop else ("", "")
                estimate, count = used.estimate(searches)
                info = f"ogłoszenia ({count})"
                # za mało ogłoszeń tej wersji: najpierw cały model (GPU), potem wzór z kategorie_test
                if estimate is None and row.get("podkategoria") in subcategory_prices:
                    estimate, count = subcategory_prices[row["podkategoria"]]
                    info = f"ogłoszenia modelu {row['podkategoria']} ({count})"
                if estimate is None and formula_prices.get(name):
                    estimate, info = formula_prices[name] * factor, f"wzór × {factor:.2f} (kategorie_test)"
                if estimate is not None:
                    row["zrodlo_szacunku"] = info

            if estimate is None:
                print(f"  {name}: za mało danych ({info or 'brak ceny nowego i premierowej'}) - bez zmian")
                continue
            apply_estimate(row, estimate, settings["target_margin"], settings["min_share"])
            print(f"  {name}: {row['szacowana_cena']} zł (max {row['cena_max']} zł, {info})")
        write_rows(path, headers, rows)
    print("Gotowe.")


def row_searches(category: str, row: dict, site: str | None = None) -> list[Search]:
    """Wyszukiwania wiersza, opcjonalnie tylko w jednym serwisie. Ceny liczymy z polskich serwisów (bez eBay)."""
    return [s for s in searches_for_row(category, row) if s.site == site or site is None and s.site in (OLX, ALLEGRO)]


def subcategory_estimates(category: str, rows: list[dict], used: UsedPrices, site: str | None = None) -> dict[str, tuple[float, int]]:
    """Mediana dla całej podkategorii (np. wszystkie RTX 3060 niezależnie od producenta).
    Wymagane słowa podkategorii = te, które mają wszystkie jej wiersze (bez nazwy producenta)."""
    groups: dict[str, list[dict]] = {}
    for row in rows:
        if row.get("podkategoria"):
            groups.setdefault(row["podkategoria"], []).append(row)
    result = {}
    for subcategory, sub_rows in groups.items():
        try:
            searches = row_searches(category, sub_rows[0], site)
        except ValueError:
            continue
        if not searches:
            continue
        common = set(searches[0].required)
        for row in sub_rows[1:]:
            common &= set(words(row.get("wymagane_slowa", "")))
        model_searches = [replace(s, required=[w for w in s.required if w in common]) for s in searches]
        estimate, count = used.estimate(model_searches)
        if estimate is not None:
            result[subcategory] = (estimate, count)
    return result


MIN_CALIBRATION_PAIRS = 5


def formula_calibration(category: str, rows: list[dict], used: UsedPrices, formula_prices: dict[str, float],
                        site: str | None = None) -> float:
    """Ile razy ceny z ogłoszeń są wyższe od wzoru (mediana z przedmiotów, które mają obie ceny).
    Wzór nie zna obecnych cen rynkowych (np. drożejącego RAM-u), więc braki uzupełniamy wzorem × ta poprawka."""
    ratios = []
    for row in rows:
        formula_price = formula_prices.get(row.get("nazwa", ""))
        if not formula_price:
            continue
        try:
            searches = row_searches(category, row, site)
        except ValueError:
            continue
        if searches:
            estimate, _ = used.estimate(searches)
            if estimate is not None:
                ratios.append(estimate / formula_price)
    return statistics.median(ratios) if len(ratios) >= MIN_CALIBRATION_PAIRS else 1.0


def test_folder_rows(file_name: str) -> dict[str, dict]:
    """Wiersze z folderu kategorie_test, po nazwie przedmiotu."""
    path = BASE_DIR / "kategorie_test" / file_name
    return {row.get("nazwa", ""): row for row in read_rows(path)[1]} if path.exists() else {}


def test_folder_prices(test_rows: dict[str, dict]) -> dict[str, float]:
    """Szacowane ceny ze wzoru (folder kategorie_test), po nazwie przedmiotu."""
    prices = {}
    for row in test_rows.values():
        try:
            price = parse_price(row.get("szacowana_cena", ""))
        except ValueError:
            continue
        if price:
            prices[row.get("nazwa", "")] = price
    return prices


if __name__ == "__main__":
    try:
        main()
    except PermissionError as e:
        print(f"Nie można zapisać pliku - zamknij go w Excelu i spróbuj ponownie ({e.filename})")
