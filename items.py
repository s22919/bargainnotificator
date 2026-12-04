"""Loading and saving item lists (CSV) and matching offers to them."""
import csv
import io
import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import storage
from categories import canonical
from scrapers import ALLEGRO, DAMAGED, EBAY, OLX, Offer, build_search_url, site_from_url

SITE_ALIASES = {
    "olx": [OLX],
    "allegro": [ALLEGRO],
    "allegro lokalnie": [ALLEGRO],
    "allegrolokalnie": [ALLEGRO],
    "ebay": [EBAY],
    # "oba" ("both") dates back to when there were two sites - it means all of them (eBay only with keys in config.ini)
    "oba": [OLX, ALLEGRO, EBAY],
    "wszystkie": [OLX, ALLEGRO, EBAY],
    "": [OLX, ALLEGRO, EBAY],
}
YES = {"tak", "t", "1", "yes", "y", "true", "x"}
# zrodlo_ceny_nowego when the shop price is not a threshold (update_prices / prices.price_rules):
# "odrzucona: morele.net (ponad 3x używanej)" or "podejrzana: sklep (niższa niż używany)"
REJECTED = re.compile(r"^(?:odrzucona|podejrzana): (.*) \((?:ponad \d+x używanej|niższa niż używany)\)$")


@dataclass
class Search:
    """One search: an item from a CSV file on a specific site."""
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
    new_price: float | None = None  # new-item price used as the threshold (none = discontinued or unreliable price)
    new_price_source: str = ""  # shop the new-item price comes from
    query: str = ""  # the `szukaj` column: a phrase or a custom URL
    generic: bool = False  # an "any brand" part in a complete PC (bundles.generic_parts)
    store_price: float | None = None  # shop price, also when it's not a threshold (e.g. suspiciously low)
    new_price_date: str = ""  # when the shop price was checked
    new_price_note: str = ""  # why the shop price is not a threshold (prices.price_rules)
    estimate_info: str = ""  # where the typical used price comes from, e.g. "z 12 ofert z ostatnich 30 dni"
    estimate_count: int = 0  # how many listings the price in the file was computed from (zrodlo_szacunku)
    learning_only: bool = False  # no price at all - the bot only collects offer prices, no alerts

    @property
    def key(self) -> str:
        """Row identifier (the same on every site)."""
        return f"{self.category}|{self.name}"

    def title_ok(self, title: str) -> bool:
        return self.normalized_ok(normalize(title))

    def normalized_ok(self, title: str) -> bool:
        """Like title_ok, for text already passed through normalize() - with many rows and a long description
        we normalize once."""
        if not all(starts_word(word, title) for word in self.required):
            return False
        return not any(starts_word(word, title) for word in self.excluded)

    def describes(self, offer: Offer, text: str | None = None) -> bool:
        """Whether the offer is this item (ignoring price): title keywords, total capacity of RAM kits and
        OLX attributes. text = offer_text(offer) - computed once per offer, not for every row."""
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
        if self.new_price and offer.price >= self.new_price:  # must be cheaper than new in a shop
            return False
        return self.describes(offer, text)


def starts_word(word: str, text: str) -> bool:
    """Whether any word in the text starts with `word` ("128" matches "128GB")."""
    return keyword_regex(word).search(text) is not None


# between parts of a keyword there may be a space, hyphen, dot, underscore, slash or nothing
SEPARATOR = r"[\s\-_./]*"


@lru_cache(maxsize=None)
def keyword_regex(word: str) -> re.Pattern:
    """Keyword regex that tolerates different spellings: "nh-d15" matches "NH-D15", "NHD15" and "NH D15",
    "3060" matches "RTX3060", "ti" matches "3060Ti", and "16gb" matches "16 GB".

    The word is split into letter parts and digit parts. Its start must fall at the start of a word in the
    title, with exceptions:
    - a model number (3+ digits) may directly follow a series name of 2+ letters ("rtx3060", "rx580"),
      but not a single letter ("2x16gb" doesn't match "16gb"),
    - a letter word (2+ letters) may directly follow digits ("3060ti", "5800xt").
    Usually the start of a word is enough ("128" matches "128GB"), but these must be whole words (no more
    letters after them): short letter suffixes (up to 3: "pc" doesn't match "PCIe", "ti" doesn't match
    "Titanium", "ii" doesn't match "III", "pro" doesn't match "procesor") and words ending in "!"
    ("komputer!" doesn't match "komputerowa")."""
    whole = word.endswith("!")
    word = word.rstrip("!")
    parts = re.findall(r"[a-z]+|\d+", word)
    if not parts:
        return re.compile(re.escape(word))
    if parts[0].isdigit():
        start = r"(?:(?<![a-z0-9])|(?<=[a-z]{2}))" if len(parts[0]) >= 3 else r"(?<![a-z0-9])"
    else:
        start = r"(?<![a-z])" if len(parts[0]) >= 2 else r"(?<![a-z0-9])"
    # a single trailing letter ("x570-a", "x570s") separated by a space or hyphen in the title must not be the
    # start of a longer word ("x570 aorus"), but when glued on it works as a prefix ("12700k" -> "12700kf")
    if len(parts) > 1 and len(parts[-1]) == 1 and parts[-1].isalpha():
        last = parts.pop()
        end = r"(?![a-z])" if whole else ""
        return re.compile(start + SEPARATOR.join(parts) + f"(?:{last}|[\\s\\-_./]+{last}(?![a-z])){end}")
    if parts[-1].isalpha() and len(parts[-1]) <= 3:
        whole = True
    return re.compile(start + SEPARATOR.join(parts) + (r"(?![a-z])" if whole else ""))


def base_word(word: str) -> str:
    """The word without the "whole word" marker (komputer! -> komputer) - for comparing word lists."""
    return word.rstrip("!")


def normalize(text: str) -> str:
    """Lowercase without Polish diacritics, so that "szklo" matches "szkło"."""
    text = text.lower().replace("ł", "l")
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


# --- capacity and attributes ---

# a kit of several modules: "2x16GB", "2 x 16 GB", "(4x8GB)"
KIT = re.compile(r"(?<![\d.])([1-8])\s*x\s*(\d{1,3})\s*gb")
CAPACITY = re.compile(r"(?<![\d.x])(\d{1,3})\s*gb(?![a-z])")
# capacity shorthand: "RTX 5060 Ti 16G" = 16GB (but not "2.5G LAN")
SHORT_GB = re.compile(r"(?<![a-z\d.])(\d{1,3})\s*g(?![a-z])")
# GPU memory in the title ("RTX 3060 12GB") - then the OLX attribute isn't needed
VRAM_IN_TITLE = re.compile(r"(?<![\dx])\d{1,2}\s*gb")
# capacities that have their own range on OLX (48GB falls between ranges - sellers pick differently)
RAM_SIZES_IN_PARAMS = {8, 16, 32, 64, 128}
UNIT_GB = {"gb": 1, "tb": 1000}


def ram_capacity(text: str) -> int | None:
    """Total memory capacity from the title (after normalize): "32GB (2x16GB)" and "2 x 16 GB" are 32."""
    if kit := KIT.search(text):
        return int(kit.group(1)) * int(kit.group(2))
    sizes = [int(size) for size in CAPACITY.findall(text)]
    return max(sizes) if sizes else None


def offer_text(offer: Offer) -> str:
    """Title after normalize(), with the "16G" shorthand replaced by "16gb". For RAM kits ("2x16GB") the total
    capacity is appended ("32gb"), so that the 32GB row, which requires the word "32gb", matches."""
    text = SHORT_GB.sub(r"\1gb", normalize(offer.title))
    if kit := KIT.search(text):
        text += f" {int(kit.group(1)) * int(kit.group(2))}gb"
    return text


def param_range(value: str | None) -> tuple[float, float] | None:
    """Range in GB from an OLX attribute: "24gb-32gb", "up-to-4gb", "64gb-and-more", "0-128gb", "1tb-and-more"."""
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
    """Capacity from the row's required words ("32gb" -> 32, "1tb" -> 1000)."""
    for word in search.required:
        if m := re.fullmatch(r"(\d+)(gb|tb)", base_word(word)):
            return int(m.group(1)) * UNIT_GB[m.group(2)]
    return None


def row_vram_gb(search: Search) -> int | None:
    """GPU memory from the row name ("RTX 3060 12GB" -> 12); none = a model with a single memory variant."""
    m = re.search(r"(?<![\d.])(\d{1,2})\s*gb", normalize(search.name))
    return int(m.group(1)) if m else None


def specs_ok(search: Search, offer: Offer, text: str) -> bool:
    """Capacity and listing attributes: a 2x32GB kit is not a 32GB row, SO-DIMM memory (for laptops) is not
    DIMM, and a drive with the "HDD" attribute is not an SSD. Only OLX provides attributes."""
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
    elif search.category == "drives":
        kind = params.get("disktype_components_and_parts", "")
        if kind.startswith("external"):
            return False
        if kind in ("ssd", "hdd") and (kind == "hdd") != ("hdd" in normalize(search.name)):
            return False
        size = row_size_gb(search)
        if size and not in_range(size, params.get("diskcapacity_components_and_parts")):
            return False
    return True


# --- CSV files ---

def words(cell: str) -> list[str]:
    return [normalize(w.strip()) for w in cell.split(",") if w.strip()]


def parse_price(cell: str) -> float | None:
    cell = cell.strip().replace(" ", "").replace(",", ".").removesuffix("zł")
    return float(cell) if cell else None


def shop_price(row: dict) -> float | None:
    """New-item price in a shop. For discontinued models cena_nowego is the launch price, and for an
    unreliable price (update_prices: "odrzucona: …", "podejrzana: …") - in both cases None."""
    if not row.get("zrodlo_ceny_nowego") or row["zrodlo_ceny_nowego"].startswith(("premiera", "odrzucona", "podejrzana")):
        return None
    try:
        return parse_price(row.get("cena_nowego", ""))
    except ValueError:
        return None


def row_store_price(row: dict) -> tuple[float, str] | None:
    """(shop price, shop) also when update_prices rejected it - the bot checks by itself whether it fits the
    current used price. None = launch price (discontinued model) or no price."""
    source = row.get("zrodlo_ceny_nowego", "")
    rejected = REJECTED.match(source)
    source = rejected.group(1) if rejected else source
    price = shop_price({**row, "zrodlo_ceny_nowego": source})
    return (price, source) if price else None


def read_rows(path: Path) -> tuple[list[str], list[dict]]:
    """Returns (headers, rows). Row keys are lowercase."""
    # Excel saves CSV as UTF-8 (with BOM) or cp1250 - both are supported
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
    # UTF-8 with BOM and a semicolon - this is how Excel opens Polish characters correctly
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=headers, delimiter=";", lineterminator="\n", extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    storage.write_atomic(path, buf.getvalue(), encoding="utf-8-sig")


def sites_for(row: dict) -> list[str] | None:
    """Sites to search for the row's item (None = invalid row)."""
    query = row.get("szukaj", "")
    if query.startswith("http"):
        site = site_from_url(query)
        return [site] if site else None
    return SITE_ALIASES.get(row.get("serwis", "").lower())


def load_all_searches(categories_dir: Path) -> list[Search]:
    """Loads all categories - every CSV file in the folder is one category."""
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


# loaded files: path -> ((modification time, size), searches) - a file is read again only after it changes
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
            searches += searches_for_row(canonical(path.stem), row)
        except ValueError as e:
            print(f"[CSV] {path.name} wiersz {line_no}: {e}")
    _loaded[path] = (stamp, searches)
    return list(searches)
