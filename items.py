"""Wczytywanie listy przedmiotów z CSV i dopasowywanie ofert."""
import csv
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from scrapers import ALLEGRO, OLX, Offer, build_search_url, site_from_url

SITE_ALIASES = {
    "olx": [OLX],
    "allegro": [ALLEGRO],
    "allegro lokalnie": [ALLEGRO],
    "allegrolokalnie": [ALLEGRO],
    "oba": [OLX, ALLEGRO],
    "": [OLX, ALLEGRO],
}
YES = {"tak", "t", "1", "yes", "y", "true", "x"}


@dataclass
class Search:
    """Jedno wyszukiwanie: przedmiot z CSV na konkretnym serwisie."""
    category: str
    name: str
    site: str
    url: str
    price_min: float | None
    price_max: float | None
    required: list[str] = field(default_factory=list)
    excluded: list[str] = field(default_factory=list)

    def matches(self, offer: Offer) -> bool:
        if offer.price is None:
            return False
        if self.price_min is not None and offer.price < self.price_min:
            return False
        if self.price_max is not None and offer.price > self.price_max:
            return False
        title = normalize(offer.title)
        if not all(_starts_word(word, title) for word in self.required):
            return False
        if any(_starts_word(word, title) for word in self.excluded):
            return False
        return True


def _starts_word(word: str, text: str) -> bool:
    """Czy któreś słowo w tekście zaczyna się od `word` („128” pasuje do „128GB”)."""
    return re.search(r"(?<!\w)" + re.escape(word), text) is not None


def normalize(text: str) -> str:
    """Małe litery bez polskich znaków, żeby „szklo” pasowało do „szkło”."""
    text = text.lower().replace("ł", "l")
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def _words(cell: str) -> list[str]:
    return [normalize(w.strip()) for w in cell.split(",") if w.strip()]


def _price(cell: str) -> float | None:
    cell = cell.strip().replace(" ", "").replace(",", ".")
    return float(cell) if cell else None


def _read_rows(path: Path) -> list[dict]:
    # Excel zapisuje CSV w UTF-8 (z BOM) albo w cp1250 - obsługujemy oba
    for encoding in ("utf-8-sig", "cp1250"):
        try:
            text = path.read_text(encoding=encoding)
            break
        except UnicodeDecodeError:
            continue
    if not text.strip():
        return []
    delimiter = ";" if text.splitlines()[0].count(";") >= text.splitlines()[0].count(",") else ","
    reader = csv.DictReader(text.splitlines(), delimiter=delimiter)
    return [{(k or "").strip().lower(): (v or "").strip() for k, v in row.items()} for row in reader]


def load_all_searches(categories_dir: Path) -> list[Search]:
    """Wczytuje wszystkie kategorie - każdy plik CSV w folderze to jedna kategoria."""
    searches = []
    for path in sorted(categories_dir.glob("*.csv")):
        try:
            searches += load_searches(path)
        except Exception as e:
            print(f"[CSV] błąd wczytywania {path.name}: {e}")
    return searches


def load_searches(path: Path) -> list[Search]:
    category = path.stem
    searches = []
    for line_no, row in enumerate(_read_rows(path), start=2):
        if row.get("aktywny", "tak").lower() not in YES:
            continue
        query = row.get("szukaj", "")
        if not query:
            continue
        name = row.get("nazwa") or query

        if query.startswith("http"):
            site = site_from_url(query)
            if site is None:
                print(f"[CSV] {path.name} wiersz {line_no}: nieobsługiwany link {query}")
                continue
            sites = [site]
        else:
            sites = SITE_ALIASES.get(row.get("serwis", "").lower())
            if sites is None:
                print(f"[CSV] {path.name} wiersz {line_no}: nieznany serwis „{row.get('serwis')}” (dozwolone: olx, allegro, oba)")
                continue

        try:
            price_min, price_max = _price(row.get("cena_min", "")), _price(row.get("cena_max", ""))
        except ValueError:
            print(f"[CSV] {path.name} wiersz {line_no}: błędna cena")
            continue

        for site in sites:
            searches.append(Search(
                category=category,
                name=name,
                site=site,
                url=build_search_url(site, query),
                price_min=price_min,
                price_max=price_max,
                required=_words(row.get("wymagane_slowa", "")),
                excluded=_words(row.get("wykluczone_slowa", "")),
            ))
    return searches
