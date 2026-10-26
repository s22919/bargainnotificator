"""Rozpoznawanie zestawów (np. procesor + RAM + płyta) w jednym ogłoszeniu i liczenie, czy się opłacają."""
import re
import statistics
from dataclasses import dataclass, replace

from items import SHORT_GB, Search, base_word, keyword_regex, normalize, offer_text, param_range, starts_word
from scrapers import DAMAGED, Offer

# słowa, po których poznajemy przedmiot danej kategorii. W zwykłym dopasowaniu wiersze wykluczają słowa
# innych kategorii (żeby nie łapać zestawów), więc przy szukaniu części zestawu te wykluczenia pomijamy
CATEGORY_WORDS = {
    "gpu": {"rtx", "gtx", "radeon", "rx", "geforce", "karta", "backplate", "waterblock", "gaming"},
    "procesor": {"ryzen", "intel", "amd", "i3", "i5", "i7", "i9", "procesor", "cpu"},
    "ram": {"ram", "ddr4", "ddr5", "8gb", "16gb", "32gb", "64gb", "pamiec"},
    "plytaglowna": {"plyta", "gaming"},
    "dyski": {"ssd", "hdd", "dysk"},
    "zasilacze": {"zasilacz"},
    "obudowa": {"obudowa"},
    "chlodzenie": {"radiator", "wentylator", "chlodzenie", "cooler"},
}
BUNDLE_WORDS = {"zestaw", "komplet"}

# po tym poznajemy, że ogłoszenie to zestaw kilku rzeczy
BUNDLE_MARKER = re.compile(r"\+|&|(?<![a-z])(zestaw|komplet|oraz|wraz|combo|bundle|z|ze)(?![a-z])")
# a po tym, że druga rzecz jest tylko wspomniana („chłodzenie do Ryzen 5 3600”, „płyta obsługuje Ryzen 5000”)
ONLY_MENTIONED = re.compile(
    r"kompatybil|obsluguj|wspier|pasuj"
    r"|(?<![a-z])(do|pod|dla)\s+(procesor|ryzen|intel|amd|am4|am5|lga|plyt|kart|rtx|gtx|radeon)"
)


@dataclass
class Bundle:
    parts: list[Search]  # po jednym przedmiocie z każdej rozpoznanej kategorii
    kind: str = "zestaw"  # „zestaw” albo „komputer”

    @property
    def price_max(self) -> float:
        """Suma progów części: dla części w sklepach cena nowej, dla wycofanych cena_max (70% używanej)."""
        return sum(part_limit(p) for p in self.parts)

    @property
    def price_min(self) -> float:
        return sum(p.price_min or 0 for p in self.parts)

    @property
    def separate_value(self) -> float:
        """Ile kosztowałyby części osobno: nowe w sklepie, wycofane jako używane, ogólne - mediana progów marek."""
        return sum(p.new_price or (p.price_max if p.generic else p.estimated_price) or 0 for p in self.parts)

    @property
    def used_value(self) -> float | None:
        """Typowa cena wszystkich części kupionych jako używane (None = któraś nie ma szacunku)."""
        prices = [p.estimated_price for p in self.parts]
        return sum(prices) if all(prices) else None

    def matches(self, offer: Offer) -> bool:
        if offer.price is None or offer.condition == DAMAGED:
            return False
        return self.price_min <= offer.price < self.price_max


def part_limit(part: Search) -> float:
    if part.new_price:
        return part.new_price
    return part.price_max or part.estimated_price or 0


# słowa nazwy części muszą stać blisko siebie: „ryzen 5 5600” tak, „ryzen … (dalej w opisie) 5600 MHz” nie
WINDOW = 40
# części ogólne (pojemność i typ) jeszcze bliżej: „ssd 1tb”, a nie „ssd 256 gb + hdd 2tb”
GENERIC_WINDOW = 16


def near_ok(part: Search, text: str) -> bool:
    """Jak Search.normalized_ok, ale wszystkie wymagane słowa muszą wystąpić w jednym miejscu tekstu."""
    if any(starts_word(word, text) for word in part.excluded):
        return False
    found = []
    for word in part.required:
        spans = [m.span() for m in keyword_regex(word).finditer(text)]
        if not spans:
            return False
        found.append(spans)
    if len(found) < 2:
        return True
    window = GENERIC_WINDOW if part.generic else WINDOW
    for start, end in found[0]:
        low, high = start, end
        for spans in found[1:]:
            near = min(spans, key=lambda span: abs(span[0] - start))
            low, high = min(low, near[0]), max(high, near[1])
        if high - low <= window:
            return True
    return False


GPU_SUFFIXES = ("ti", "super", "xtx", "xt", "gre")


VRAM_WORD = re.compile(r"\d{1,2}gb?")
GPU_SERIES = re.compile(r"(?<![a-z])(rtx|gtx|rx)(?![a-z])")


def gpu_phrase(required: list[str], name: str = "") -> list[str]:
    """Seria, numer karty, dopisek i pamięć muszą stać obok siebie („rx 6600”, „rx 7800 xt”, „rtx 3060 8g”) -
    inaczej „i5-6600K” wyglądałby jak RX 6600, „Ryzen 7 7800 X3D / RX 9070 XT” jak RX 7800 XT, a
    „RTX 3060, 8GB RAM” jak RTX 3060 8GB."""
    number = next((w for w in required if re.fullmatch(r"\d{3,4}", w)), None)
    if not number:
        return required
    series = GPU_SERIES.search(normalize(name))
    prefix = [series.group(1)] if series else []
    suffixes = [w for w in GPU_SUFFIXES if w in required]
    vram = [w for w in required if VRAM_WORD.fullmatch(w)]
    phrase = [*prefix, number, *suffixes, *vram]
    return [w for w in required if w not in phrase] + [" ".join(phrase)]


def _as_part(search: Search, extra_words: set[str] = frozenset()) -> Search:
    """Wiersz bez wykluczeń, które dotyczą innych kategorii i słów „zestaw”. Karty: bez wykluczeń pojemności
    („8gb” w wierszu RTX 3060 12GB), bo w zestawach i komputerach pojemność dotyczy zwykle RAM-u."""
    foreign = BUNDLE_WORDS.union(extra_words, *(w for c, w in CATEGORY_WORDS.items() if c != search.category))
    excluded = [w for w in search.excluded if base_word(w) not in foreign]
    if search.category != "gpu":
        return replace(search, excluded=excluded)
    return replace(search, required=gpu_phrase(search.required, search.name),
                   excluded=[w for w in excluded if not VRAM_WORD.fullmatch(base_word(w))])


def bundle_parts(searches: list[Search]) -> list[tuple[Search, Search]]:
    """(wiersz, wiersz do szukania jako część zestawu) - liczone raz, a nie przy każdej ofercie."""
    return [(search, _as_part(search)) for search in searches]


def find_bundle(offer: Offer, parts: list[tuple[Search, Search]]) -> Bundle | None:
    """Zestaw, jeśli tytuł wygląda na kilka rzeczy i rozpoznajemy przedmioty z co najmniej 2 kategorii.
    Z każdej kategorii bierzemy najdokładniej pasujący wiersz (najwięcej wymaganych słów)."""
    title = offer_text(offer)
    if not BUNDLE_MARKER.search(title) or ONLY_MENTIONED.search(title):
        return None
    best = _best_parts(title, parts, offer.site)
    return Bundle(list(best.values())) if len(best) >= 2 else None


def _best_parts(text: str, parts: list[tuple[Search, Search]], site: str) -> dict[str, Search]:
    best: dict[str, Search] = {}
    for search, part in parts:
        if search.site != site or not near_ok(part, text):
            continue
        current = best.get(search.category)
        if current is None or len(search.required) > len(current.required):
            best[search.category] = search
    return best


# --- gotowe komputery ---

# w ogłoszeniach komputerów te słowa są zawsze, a wiersze je wykluczają (żeby nie łapać komputerów jako części)
PC_WORDS = {"komputer", "pc", "zestaw", "komplet", "gaming", "stacjonarn", "desktop"}
PC_JUNK = re.compile(r"(?<![a-z])(kupie|zamienie|uszkodzon|na czesci|niesprawn|nie dziala|nie wlacza|sama obudowa)")
# komputer musi mieć rozpoznany procesor albo kartę - inaczej wycena z samego RAM-u i dysku nic nie mówi
PC_KEY_CATEGORIES = {"procesor", "gpu"}
# czy tytuł w ogóle wymienia kartę / procesor (choćby taki, którego nie ma w plikach)
GPU_IN_TITLE = re.compile(r"(?<![a-z0-9])(rtx|gtx|rx|arc)\s*-?\s*[a-z]?\d{3,4}(?!\d)")
CPU_IN_TITLE = re.compile(r"(?<![a-z0-9])(ryzen|i[3579]|core\s*ultra|ultra\s*[579]|xeon|athlon|pentium|celeron)(?![a-z])")
# linie specyfikacji w opisie: „Procesor: Ryzen 5 5600”, „- RTX 3060 12GB”, krótkie „SSD 1TB”
SPEC_LABEL = re.compile(r"(?<![a-z])(procesor|cpu|karta|grafika|gpu|plyta|pamiec|ram|dysk|ssd|hdd|nvme|m\.2|zasilacz"
                        r"|psu|obudowa|chlodzenie|cooler)")
BULLET = re.compile(r"^(?:[-•*▪►✓✔✅·+]|\d+[.)]\s)")
SHORT_LINE = 40
MAX_SPEC_LINE = 100


def _median(values: list[float | None]) -> float | None:
    values = [v for v in values if v]
    return statistics.median(values) if values else None


def _generic(name: str, category: str, site: str, required: list[str], excluded: list[str], rows: list[Search]) -> Search:
    """Część „dowolnej marki” wyceniona medianą podobnych wierszy (np. wszystkie DDR4 16GB).
    Próg = mediana progów wierszy; ceny nowej nie podajemy, bo różne marki mają bardzo różne ceny w sklepach."""
    return Search(
        category=category, name=name, site=site, url="",
        price_min=_median([r.price_min for r in rows]) or 0,
        price_max=_median([part_limit(r) for r in rows]),
        required=required, excluded=excluded,
        estimated_price=_median([r.estimated_price for r in rows]),
        generic=True,
    )


def generic_parts(searches: list[Search]) -> list[Search]:
    """W komputerach rzadko pada marka RAM-u i dysku: „16GB DDR4”, „SSD 1TB”. Dla takich zapisów tworzymy
    części ogólne (pojemność i typ). Karty nie potrzebują - wiersze kart są już dla dowolnego producenta."""
    groups: dict[tuple, list[Search]] = {}
    for search in searches:
        name = normalize(search.name)
        capacity = re.search(r"(?<![a-z0-9])(\d+)\s*(gb|tb)", name)
        if search.category == "ram" and capacity:
            ddr = re.search(r"ddr[45]", name)
            groups.setdefault((search.site, "ram", ddr.group() if ddr else "", capacity.group(1) + "gb"), []).append(search)
        elif search.category == "dyski" and capacity:
            kind = "hdd" if "hdd" in name else "ssd"
            groups.setdefault((search.site, "dyski", kind, capacity.group(1) + capacity.group(2)), []).append(search)

    parts = []
    for key, rows in groups.items():
        site, category = key[0], key[1]
        if category == "ram":
            ddr, size = key[2], key[3]
            if not ddr:
                continue
            excluded = ["sodimm", "so-dimm", "laptop"]
            parts.append(_generic(f"RAM {ddr.upper()} {size.upper()} (dowolny)", "ram", site, [ddr, size], excluded, rows))
            # „16GB RAM” bez typu - wyceniamy jak DDR4 (tańszy)
            if ddr == "ddr4":
                parts.append(_generic(f"RAM {size.upper()} (dowolny)", "ram", site, [size, "ram"], excluded, rows))
        else:
            kind, size = key[2], key[3]
            names = ["ssd", "nvme", "m.2"] if kind == "ssd" else ["hdd"]
            parts += [_generic(f"{kind.upper()} {size.upper()} (dowolny)", "dyski", site, [size, word], ["usb", "zewnetrzn"], rows)
                      for word in names]
    return parts


FAMILY_WORDS = {"ryzen", "intel", "core", "amd"}
RESOLUTION = re.compile(r"(?<!\d)\d{3,4}\s*x\s*\d{3,4}(?!\d)")


def _pc_variant(search: Search) -> Search:
    """W komputerach często pada sam model procesora („5800X3D”, „12400F”) - wtedy nazwa rodziny nie jest
    wymagana. Model z samych cyfr („3600”) dalej wymaga „ryzen”, bo inaczej łapałby RAM 3600 MHz."""
    part = _as_part(search, PC_WORDS)
    if search.category != "procesor":
        return part
    distinctive = any(re.search(r"\d", w) and re.search(r"[a-z]", w) and len(w) >= 5 for w in part.required)
    if not distinctive:
        return part
    # w opisie komputera łatwo o „AMD” czy „Intel” przy innych częściach (np. „karta AMD Radeon” przy i5),
    # a wyraźny model wystarczy, żeby nie pomylić procesorów
    return replace(part, required=[w for w in part.required if w not in FAMILY_WORDS],
                   excluded=[w for w in part.excluded if base_word(w) not in FAMILY_WORDS])


def pc_parts(searches: list[Search]) -> list[tuple[Search, Search]]:
    """Części do rozpoznawania w komputerach: wszystkie wiersze (bez wykluczeń słów „komputer”, „pc”…)
    oraz części ogólne. Konkretny wiersz wygrywa z ogólnym, bo ma więcej wymaganych słów."""
    rows = [(search, _pc_variant(search)) for search in searches]
    return rows + [(part, _as_part(part, PC_WORDS)) for part in generic_parts(searches)]


def spec_lines(description: str) -> list[str]:
    """Linie opisu wyglądające jak specyfikacja (po normalize). Zwykłe zdania pomijamy - „kupiłem mocniejszy
    komputer z RTX 2080 Ti” nie opisuje sprzedawanego komputera."""
    lines = []
    for line in SHORT_GB.sub(r"\1gb", normalize(description)).splitlines():
        line = line.strip()
        if not line or len(line) > MAX_SPEC_LINE:
            continue
        label = line.split(":", 1)[0] if ":" in line else ""
        if len(line) <= SHORT_LINE or BULLET.match(line) or (label and len(label) <= 30 and SPEC_LABEL.search(label)):
            lines.append(RESOLUTION.sub(" ", line))
    return lines


def params_ok(part: Search, params: dict) -> bool:
    """Parametry ogłoszenia OLX (seria procesora, rodzaj karty, typ i pojemność RAM, rodzaj dysku) nie mogą
    przeczyć rozpoznanej części."""
    if not params:
        return True
    name = normalize(part.name)
    if part.category == "procesor":
        series = params.get("processorseries_desktops", "")
        if series == "amd":
            return "ryzen" in name or "amd" in name
        if series.startswith("intel-core-i"):
            return "intel" in name and ("ultra" in name or re.search(rf"(?<![a-z0-9])i{series[-1]}(?![0-9])", name) is not None)
    elif part.category == "gpu":
        return params.get("graphicscard_desktops") != "integrated"
    elif part.category == "ram":
        kind = params.get("ramtype_desktops", "")
        if kind in ("ddr2", "ddr3") or kind in ("ddr4", "ddr5") and "ddr" in name and kind not in name:
            return False
        size = re.search(r"(?<![\d.])(\d+)\s*gb", name)
        bounds = param_range(params.get("ramsize_desktops"))
        if size and bounds and not bounds[0] <= int(size.group(1)) <= bounds[1]:
            return False
    elif part.category == "dyski":
        kind = params.get("disktype_desktops", "")
        hdd = "hdd" in name
        if kind == "lack" or kind == "hdd" and not hdd or kind == "ssd" and hdd:
            return False
    return True


def find_pc(offer: Offer, parts: list[tuple[Search, Search]]) -> Bundle | None:
    """Komputer z rozpoznanymi częściami: najpierw tytuł, potem linie specyfikacji z opisu (tylko kategorie,
    których nie ma w tytule - karta i procesor z opisu nie liczą się, gdy tytuł wymienia inne). Po jednej
    części z kategorii, najdokładniej pasującej i zgodnej z parametrami ogłoszenia."""
    # bez rozdzielczości („1600x900”, „1920 x 1080”), które udają modele procesorów („1600X”)
    title = RESOLUTION.sub(" ", offer_text(offer))
    if PC_JUNK.search(title):
        return None
    best = _best_parts(title, parts, offer.site)
    named_in_title = {"gpu": GPU_IN_TITLE.search(title) is not None, "procesor": CPU_IN_TITLE.search(title) is not None}
    for line in spec_lines(offer.description):
        for category, search in _best_parts(line, parts, offer.site).items():
            if category not in best and not named_in_title.get(category):
                best[category] = search
    best = {category: part for category, part in best.items() if params_ok(part, offer.params)}
    if len(best) < 2 or not PC_KEY_CATEGORIES & best.keys():
        return None
    return Bundle(list(best.values()), kind="komputer")
