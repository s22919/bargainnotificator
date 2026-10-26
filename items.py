"""Wczytywanie i zapisywanie list przedmiotów (CSV) oraz dopasowywanie ofert."""
import csv
import io
import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import pliki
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
# zrodlo_ceny_nowego, gdy cena sklepu nie jest progiem (aktualizuj_ceny / ceny.price_rules):
# „odrzucona: morele.net (ponad 3x używanej)” albo „podejrzana: sklep (niższa niż używany)”
REJECTED = re.compile(r"^(?:odrzucona|podejrzana): (.*) \((?:ponad \d+x używanej|niższa niż używany)\)$")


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
    new_price: float | None = None  # cena nowej sztuki będąca progiem (brak = model wycofany albo cena niepewna)
    new_price_source: str = ""  # sklep, z którego jest cena nowej sztuki
    query: str = ""  # kolumna `szukaj`: fraza albo własny link
    generic: bool = False  # część „dowolnej marki” w gotowym komputerze (bundles.generic_parts)
    store_price: float | None = None  # cena ze sklepu, także gdy nie jest progiem (np. podejrzanie niska)
    new_price_date: str = ""  # kiedy sprawdzono cenę w sklepie
    new_price_note: str = ""  # dlaczego cena ze sklepu nie jest progiem (ceny.price_rules)
    estimate_info: str = ""  # skąd typowa cena używanego, np. „z 12 ofert z ostatnich 30 dni”
    estimate_count: int = 0  # z ilu ogłoszeń policzono cenę w pliku (zrodlo_szacunku)
    learning_only: bool = False  # brak jakiejkolwiek ceny - bot tylko zbiera ceny ofert, nie powiadamia

    @property
    def key(self) -> str:
        """Identyfikator wiersza (ten sam na wszystkich serwisach)."""
        return f"{self.category}|{self.name}"

    def title_ok(self, title: str) -> bool:
        return self.normalized_ok(normalize(title))

    def normalized_ok(self, title: str) -> bool:
        """Jak title_ok, dla tekstu już po normalize() - przy wielu wierszach i długim opisie normalizujemy raz."""
        if not all(starts_word(word, title) for word in self.required):
            return False
        return not any(starts_word(word, title) for word in self.excluded)

    def describes(self, offer: Offer, text: str | None = None) -> bool:
        """Czy oferta to ten przedmiot (bez patrzenia na cenę): słowa z tytułu, łączna pojemność zestawów RAM
        i parametry z OLX. text = offer_text(offer) - liczony raz na ofertę, a nie dla każdego wiersza."""
        if text is None:
            text = offer_text(offer)
        return self.normalized_ok(text) and specs_ok(self, offer, text)

    def matches(self, offer: Offer, text: str | None = None) -> bool:
        if self.learning_only or offer.price is None or offer.condition == DAMAGED:
            return False
        if self.price_min is not None and offer.price < self.price_min:
            return False
        if self.price_max is not None and offer.price > self.price_max:
            return False
        if self.new_price and offer.price >= self.new_price:  # musi być taniej niż nowy w sklepie
            return False
        return self.describes(offer, text)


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
    - słowo z liter (min. 2) może stać tuż po cyfrach („3060ti”, „5800xt”).
    Zwykle wystarczy początek słowa („128” pasuje do „128GB”), ale całe słowo (bez dalszych liter) muszą
    stanowić: krótkie końcówki z liter (do 3: „pc” nie pasuje do „PCIe”, „ti” do „Titanium”, „ii” do „III”,
    „pro” do „procesor”) i słowa zakończone „!” („komputer!” nie pasuje do „komputerowa”)."""
    whole = word.endswith("!")
    word = word.rstrip("!")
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
        end = r"(?![a-z])" if whole else ""
        return re.compile(start + SEPARATOR.join(parts) + f"(?:{last}|[\\s\\-_./]+{last}(?![a-z])){end}")
    if parts[-1].isalpha() and len(parts[-1]) <= 3:
        whole = True
    return re.compile(start + SEPARATOR.join(parts) + (r"(?![a-z])" if whole else ""))


def base_word(word: str) -> str:
    """Słowo bez znacznika „całe słowo” (komputer! -> komputer) - do porównań list słów."""
    return word.rstrip("!")


def normalize(text: str) -> str:
    """Małe litery bez polskich znaków, żeby „szklo” pasowało do „szkło”."""
    text = text.lower().replace("ł", "l")
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


# --- pojemność i parametry ---

# zestaw kilku kości: „2x16GB”, „2 x 16 GB”, „(4x8GB)”
KIT = re.compile(r"(?<![\d.])([1-8])\s*x\s*(\d{1,3})\s*gb")
CAPACITY = re.compile(r"(?<![\d.x])(\d{1,3})\s*gb(?![a-z])")
# skrót pojemności: „RTX 5060 Ti 16G” = 16GB (ale nie „2.5G LAN”)
SHORT_GB = re.compile(r"(?<![a-z\d.])(\d{1,3})\s*g(?![a-z])")
# pojemność pamięci karty w tytule („RTX 3060 12GB”) - wtedy parametr z OLX nie jest potrzebny
VRAM_IN_TITLE = re.compile(r"(?<![\dx])\d{1,2}\s*gb")
# pojemności, które mają w OLX własny przedział (48GB wypada między przedziałami - sprzedawcy wybierają różnie)
RAM_SIZES_IN_PARAMS = {8, 16, 32, 64, 128}
UNIT_GB = {"gb": 1, "tb": 1000}


def ram_capacity(text: str) -> int | None:
    """Łączna pojemność pamięci z tytułu (po normalize): „32GB (2x16GB)” i „2 x 16 GB” to 32."""
    if kit := KIT.search(text):
        return int(kit.group(1)) * int(kit.group(2))
    sizes = [int(size) for size in CAPACITY.findall(text)]
    return max(sizes) if sizes else None


def offer_text(offer: Offer) -> str:
    """Tytuł po normalize(), ze skrótem „16G” zamienionym na „16gb”. Przy zestawach RAM („2x16GB”) dopisana
    łączna pojemność („32gb”), żeby pasował wiersz 32GB, który wymaga słowa „32gb”."""
    text = SHORT_GB.sub(r"\1gb", normalize(offer.title))
    if kit := KIT.search(text):
        text += f" {int(kit.group(1)) * int(kit.group(2))}gb"
    return text


def param_range(value: str | None) -> tuple[float, float] | None:
    """Przedział z parametru OLX w GB: „24gb-32gb”, „up-to-4gb”, „64gb-and-more”, „0-128gb”, „1tb-and-more”."""
    if not value:
        return None
    numbers = re.findall(r"(\d+)(gb|tb)?", value)
    if not numbers:
        return None
    unit = next((u for _, u in reversed(numbers) if u), "gb")
    values = [int(n) * UNIT_GB[u or unit] for n, u in numbers]
    if value.startswith("up-to"):
        return 0.0, values[0]
    if value.endswith("and-more"):
        return values[0], float("inf")
    return values[0], values[-1]


def in_range(size: float, value: str | None) -> bool:
    bounds = param_range(value)
    return bounds is None or bounds[0] <= size <= bounds[1]


def row_size_gb(search: Search) -> int | None:
    """Pojemność z wymaganych słów wiersza („32gb” -> 32, „1tb” -> 1000)."""
    for word in search.required:
        if m := re.fullmatch(r"(\d+)(gb|tb)", base_word(word)):
            return int(m.group(1)) * UNIT_GB[m.group(2)]
    return None


def row_vram_gb(search: Search) -> int | None:
    """Pamięć karty z nazwy wiersza („RTX 3060 12GB” -> 12); brak = model z jedną wersją pamięci."""
    m = re.search(r"(?<![\d.])(\d{1,2})\s*gb", normalize(search.name))
    return int(m.group(1)) if m else None


def specs_ok(search: Search, offer: Offer, text: str) -> bool:
    """Pojemność i parametry ogłoszenia: zestaw 2x32GB to nie wiersz 32GB, pamięć SO-DIMM (do laptopa)
    to nie DIMM, a dysk z parametrem „HDD” to nie SSD. Parametry podaje tylko OLX."""
    params = offer.params
    if search.category == "ram":
        size, total = row_size_gb(search), ram_capacity(text)
        if size and total and total != size:
            return False
        if params.get("form_memory") == "so_dimm":
            return False
        kind = params.get("typeofmemory")
        ddr = next((w for w in search.required if w in ("ddr4", "ddr5")), None)
        if ddr and kind and kind != ddr:
            return False
        if size in RAM_SIZES_IN_PARAMS and not in_range(size, params.get("totalcapacity")):
            return False
    elif search.category == "gpu":
        vram = row_vram_gb(search)
        if vram and not VRAM_IN_TITLE.search(text) and not in_range(vram, params.get("graphicscardmemory")):
            return False
    elif search.category == "dyski":
        kind = params.get("disktype_components_and_parts", "")
        if kind.startswith("external"):
            return False
        if kind in ("ssd", "hdd") and (kind == "hdd") != ("hdd" in normalize(search.name)):
            return False
        size = row_size_gb(search)
        if size and not in_range(size, params.get("diskcapacity_components_and_parts")):
            return False
    return True


# --- pliki CSV ---

def words(cell: str) -> list[str]:
    return [normalize(w.strip()) for w in cell.split(",") if w.strip()]


def parse_price(cell: str) -> float | None:
    cell = cell.strip().replace(" ", "").replace(",", ".").removesuffix("zł")
    return float(cell) if cell else None


def shop_price(row: dict) -> float | None:
    """Cena nowej sztuki w sklepie. Przy modelach wycofanych cena_nowego to cena z premiery, a przy cenie
    niewiarygodnej (aktualizuj_ceny: „odrzucona: …”, „podejrzana: …”) - wtedy None."""
    if not row.get("zrodlo_ceny_nowego") or row["zrodlo_ceny_nowego"].startswith(("premiera", "odrzucona", "podejrzana")):
        return None
    try:
        return parse_price(row.get("cena_nowego", ""))
    except ValueError:
        return None


def row_store_price(row: dict) -> tuple[float, str] | None:
    """(cena ze sklepu, sklep) także wtedy, gdy aktualizuj_ceny ją odrzucił - bot sam sprawdza, czy pasuje
    do aktualnej ceny używanego. None = cena z premiery (model wycofany) albo brak."""
    source = row.get("zrodlo_ceny_nowego", "")
    rejected = REJECTED.match(source)
    source = rejected.group(1) if rejected else source
    price = shop_price({**row, "zrodlo_ceny_nowego": source})
    return (price, source) if price else None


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
    pliki.write_atomic(path, buf.getvalue(), encoding="utf-8-sig")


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
    store = row_store_price(row)
    count = re.search(r"\((\d+)\)", row.get("zrodlo_szacunku", ""))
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
            new_price_source=store[1] if store else "",
            query=query,
            store_price=store[0] if store else None,
            new_price_date=row.get("data_ceny_nowego", ""),
            estimate_count=int(count.group(1)) if count and row.get("zrodlo_szacunku", "").startswith("ogłoszenia") else 0,
            learning_only=estimated is None and price_max is None and not store,
        )
        for site in sites
    ]


# wczytane pliki: ścieżka -> ((czas zmiany, rozmiar), wyszukiwania) - plik jest czytany ponownie dopiero po zmianie
_loaded: dict[Path, tuple[tuple[int, int], list[Search]]] = {}


def load_searches(path: Path) -> list[Search]:
    stat = path.stat()
    stamp = (stat.st_mtime_ns, stat.st_size)
    cached = _loaded.get(path)
    if cached and cached[0] == stamp:
        return list(cached[1])
    searches = []
    for line_no, row in enumerate(read_rows(path)[1], start=2):
        if row.get("aktywny", "tak").lower() not in YES:
            continue
        try:
            searches += searches_for_row(path.stem, row)
        except ValueError as e:
            print(f"[CSV] {path.name} wiersz {line_no}: {e}")
    _loaded[path] = (stamp, searches)
    return list(searches)
