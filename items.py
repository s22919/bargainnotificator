"""Wczytywanie i zapisywanie list przedmiotów (CSV) oraz dopasowywanie ofert."""
import csv
import io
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
    subcategory: str = ""
    estimated_price: float | None = None

    def title_ok(self, title: str) -> bool:
        title = normalize(title)
        if not all(starts_word(word, title) for word in self.required):
            return False
        return not any(starts_word(word, title) for word in self.excluded)

    def matches(self, offer: Offer) -> bool:
        if offer.price is None:
            return False
        if self.price_min is not None and offer.price < self.price_min:
            return False
        if self.price_max is not None and offer.price > self.price_max:
            return False
        return self.title_ok(offer.title)


def starts_word(word: str, text: str) -> bool:
    """Czy któreś słowo w tekście zaczyna się od `word` („128” pasuje do „128GB”)."""
    return re.search(r"(?<!\w)" + re.escape(word), text) is not None


def normalize(text: str) -> str:
    """Małe litery bez polskich znaków, żeby „szklo” pasowało do „szkło”."""
    text = text.lower().replace("ł", "l")
    text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    # „1 TB” -> „1tb”, „16 GB” -> „16gb”, żeby pasowało do wymaganych słów
    return re.sub(r"(\d)\s+(tb|gb|mhz|w)\b", r"\1\2", text)


def words(cell: str) -> list[str]:
    return [normalize(w.strip()) for w in cell.split(",") if w.strip()]


def parse_price(cell: str) -> float | None:
    cell = cell.strip().replace(" ", "").replace(",", ".").removesuffix("zł")
    return float(cell) if cell else None


def read_rows(path: Path) -> tuple[list[str], list[dict]]:
    """Zwraca (nagłówki, wiersze). Wiersze mają klucze małymi literami."""
    # Excel zapisuje CSV w UTF-8 (z BOM) albo w cp1250 - obsługujemy oba
    for encoding in ("utf-8-sig", "cp1250"):
        try:
            text = path.read_text(encoding=encoding)
            break
        except UnicodeDecodeError:
            continue
    if not text.strip():
        return [], []
    first = text.splitlines()[0]
    delimiter = ";" if first.count(";") >= first.count(",") else ","
    reader = csv.DictReader(text.splitlines(), delimiter=delimiter)
    headers = [(h or "").strip().lower() for h in reader.fieldnames or []]
    rows = [{(k or "").strip().lower(): (v or "").strip() for k, v in row.items()} for row in reader]
    return headers, rows


def write_rows(path: Path, headers: list[str], rows: list[dict]) -> None:
    # UTF-8 z BOM i średnik - tak Excel poprawnie otwiera polskie znaki
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=headers, delimiter=";", lineterminator="\n", extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    path.write_text(buf.getvalue(), encoding="utf-8-sig")


def sites_for(row: dict) -> list[str] | None:
    """Serwisy, na których szukać przedmiotu z wiersza (None = błędny wiersz)."""
    query = row.get("szukaj", "")
    if query.startswith("http"):
        site = site_from_url(query)
        return [site] if site else None
    return SITE_ALIASES.get(row.get("serwis", "").lower())


def load_all_searches(categories_dir: Path) -> list[Search]:
    """Wczytuje wszystkie kategorie - każdy plik CSV w folderze to jedna kategoria."""
    searches = []
    for path in sorted(categories_dir.glob("*.csv")):
        try:
            searches += load_searches(path)
        except Exception as e:
            print(f"[CSV] błąd wczytywania {path.name}: {e}")
    return searches


def searches_for_row(category: str, row: dict) -> list[Search]:
    query = row.get("szukaj", "")
    if not query:
        return []
    sites = sites_for(row)
    if sites is None:
        raise ValueError(f"nieobsługiwany link lub serwis „{row.get('serwis')}” (dozwolone: olx, allegro, oba)")
    try:
        price_min, price_max = parse_price(row.get("cena_min", "")), parse_price(row.get("cena_max", ""))
        estimated = parse_price(row.get("szacowana_cena", ""))
    except ValueError:
        raise ValueError("błędna cena")
    return [
        Search(
            category=category,
            name=row.get("nazwa") or query,
            site=site,
            url=build_search_url(site, query, category),
            price_min=price_min,
            price_max=price_max,
            required=words(row.get("wymagane_slowa", "")),
            excluded=words(row.get("wykluczone_slowa", "")),
            subcategory=row.get("podkategoria", ""),
            estimated_price=estimated,
        )
        for site in sites
    ]


def load_searches(path: Path) -> list[Search]:
    searches = []
    for line_no, row in enumerate(read_rows(path)[1], start=2):
        if row.get("aktywny", "tak").lower() not in YES:
            continue
        try:
            searches += searches_for_row(path.stem, row)
        except ValueError as e:
            print(f"[CSV] {path.name} wiersz {line_no}: {e}")
    return searches
