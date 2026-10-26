"""Wczytywanie i zapisywanie list przedmiotów (CSV) oraz dopasowywanie ofert."""
import csv
import io
import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from scrapers import ALLEGRO, DAMAGED, EBAY, OLX, Offer, build_search_url, site_from_url

SITE_ALIASES = {
    "olx": [OLX],
    "allegro": [ALLEGRO],
    "allegro lokalnie": [ALLEGRO],
    "allegrolokalnie": [ALLEGRO],
    "ebay": [EBAY],
    # „oba” zostało z czasów dwóch serwisów - oznacza wszystkie (eBay tylko z kluczami w config.ini)
    "oba": [OLX, ALLEGRO, EBAY],
    "wszystkie": [OLX, ALLEGRO, EBAY],
    "": [OLX, ALLEGRO, EBAY],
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
    new_price: float | None = None  # najtańsza nowa sztuka w sklepie (brak = model wycofany)
    new_price_source: str = ""
    query: str = ""  # kolumna `szukaj`: fraza albo własny link
    generic: bool = False  # część „dowolnej marki” w gotowym komputerze (bundles.generic_parts)

    def title_ok(self, title: str) -> bool:
        return self.normalized_ok(normalize(title))

    def normalized_ok(self, title: str) -> bool:
        """Jak title_ok, dla tekstu już po normalize() - przy wielu wierszach i długim opisie normalizujemy raz."""
        if not all(starts_word(word, title) for word in self.required):
            return False
        return not any(starts_word(word, title) for word in self.excluded)

    def matches(self, offer: Offer) -> bool:
        if offer.price is None or offer.condition == DAMAGED:
            return False
        if self.price_min is not None and offer.price < self.price_min:
            return False
        if self.price_max is not None and offer.price > self.price_max:
            return False
        if self.new_price and offer.price >= self.new_price:  # musi być taniej niż nowy w sklepie
            return False
        return self.title_ok(offer.title)


def starts_word(word: str, text: str) -> bool:
    """Czy któreś słowo w tekście zaczyna się od `word` („128” pasuje do „128GB”)."""
    return keyword_regex(word).search(text) is not None


# między częściami słowa kluczowego może być spacja, myślnik, kropka, podkreślnik, ukośnik albo nic
SEPARATOR = r"[\s\-_./]*"


@lru_cache(maxsize=None)
def keyword_regex(word: str) -> re.Pattern:
    """Regex słowa kluczowego odporny na zapis: „nh-d15” pasuje do „NH-D15”, „NHD15” i „NH D15”,
    „3060” do „RTX3060”, „ti” do „3060Ti”, a „16gb” do „16 GB”.

    Słowo dzielimy na części z liter i z cyfr. Początek musi wypaść na początku słowa w tytule, z wyjątkami:
    - numer modelu (min. 3 cyfry) może stać tuż po nazwie serii z min. 2 liter („rtx3060”, „rx580”),
      ale nie po pojedynczej literze („2x16gb” nie pasuje do „16gb”),
    - słowo z liter (min. 2) może stać tuż po cyfrach („3060ti”, „5800xt”)."""
    parts = re.findall(r"[a-z]+|\d+", word)
    if not parts:
        return re.compile(re.escape(word))
    if parts[0].isdigit():
        start = r"(?:(?<![a-z0-9])|(?<=[a-z]{2}))" if len(parts[0]) >= 3 else r"(?<![a-z0-9])"
    else:
        start = r"(?<![a-z])" if len(parts[0]) >= 2 else r"(?<![a-z0-9])"
    # pojedyncza litera na końcu („x570-a”, „x570s”) oddzielona w tytule spacją lub myślnikiem nie może być
    # początkiem dłuższego słowa („x570 aorus”), ale sklejona dalej działa jak początek („12700k” -> „12700kf”)
    if len(parts) > 1 and len(parts[-1]) == 1 and parts[-1].isalpha():
        last = parts.pop()
        return re.compile(start + SEPARATOR.join(parts) + f"(?:{last}|[\\s\\-_./]+{last}(?![a-z]))")
    return re.compile(start + SEPARATOR.join(parts))


def normalize(text: str) -> str:
    """Małe litery bez polskich znaków, żeby „szklo” pasowało do „szkło”."""
    text = text.lower().replace("ł", "l")
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def words(cell: str) -> list[str]:
    return [normalize(w.strip()) for w in cell.split(",") if w.strip()]


def parse_price(cell: str) -> float | None:
    cell = cell.strip().replace(" ", "").replace(",", ".").removesuffix("zł")
    return float(cell) if cell else None


def shop_price(row: dict) -> float | None:
    """Cena nowej sztuki w sklepie. Przy modelach wycofanych cena_nowego to cena z premiery, a przy cenie
    odrzuconej jako niewiarygodna (aktualizuj_ceny, „odrzucona: …”) - wtedy None."""
    if not row.get("zrodlo_ceny_nowego") or row["zrodlo_ceny_nowego"].startswith(("premiera", "odrzucona")):
        return None
    try:
        return parse_price(row.get("cena_nowego", ""))
    except ValueError:
        return None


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
            new_price=shop_price(row),
            new_price_source=row.get("zrodlo_ceny_nowego", ""),
            query=query,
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
