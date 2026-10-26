"""Rozpoznawanie zestawów (np. procesor + RAM + płyta) w jednym ogłoszeniu i liczenie, czy się opłacają."""
import re
import statistics
from dataclasses import dataclass, replace

from items import Search, normalize, words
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


def _as_part(search: Search, extra_words: set[str] = frozenset()) -> Search:
    """Wiersz bez wykluczeń, które dotyczą innych kategorii i słów „zestaw”."""
    foreign = BUNDLE_WORDS.union(extra_words, *(w for c, w in CATEGORY_WORDS.items() if c != search.category))
    return replace(search, excluded=[w for w in search.excluded if w not in foreign])


def bundle_parts(searches: list[Search]) -> list[tuple[Search, Search]]:
    """(wiersz, wiersz do szukania jako część zestawu) - liczone raz, a nie przy każdej ofercie."""
    return [(search, _as_part(search)) for search in searches]


def find_bundle(offer: Offer, parts: list[tuple[Search, Search]]) -> Bundle | None:
    """Zestaw, jeśli tytuł wygląda na kilka rzeczy i rozpoznajemy przedmioty z co najmniej 2 kategorii.
    Z każdej kategorii bierzemy najdokładniej pasujący wiersz (najwięcej wymaganych słów)."""
    title = normalize(offer.title)
    if not BUNDLE_MARKER.search(title) or ONLY_MENTIONED.search(title):
        return None
    best: dict[str, Search] = {}
    for search, part in parts:
        if search.site != offer.site:
            continue
        if not part.normalized_ok(title):
            continue
        current = best.get(search.category)
        if current is None or len(search.required) > len(current.required):
            best[search.category] = search
    return Bundle(list(best.values())) if len(best) >= 2 else None


# --- gotowe komputery ---

# w ogłoszeniach komputerów te słowa są zawsze, a wiersze je wykluczają (żeby nie łapać komputerów jako części)
PC_WORDS = {"komputer", "pc", "zestaw", "komplet", "gaming", "stacjonarn", "desktop"}
PC_JUNK = re.compile(r"(?<![a-z])(kupie|zamienie|uszkodzon|na czesci|niesprawn|nie dziala|nie wlacza|sama obudowa)")
# komputer musi mieć rozpoznany procesor albo kartę - inaczej wycena z samego RAM-u i dysku nic nie mówi
PC_KEY_CATEGORIES = {"procesor", "gpu"}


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
    """W komputerach rzadko pada marka części: „RTX 3060”, „16GB DDR4”, „SSD 1TB”. Dla takich zapisów
    tworzymy części ogólne - karta = cały model (wszyscy producenci), RAM i dyski = pojemność i typ."""
    groups: dict[tuple, list[Search]] = {}
    for search in searches:
        name = normalize(search.name)
        capacity = re.search(r"(?<![a-z0-9])(\d+)\s*(gb|tb)", name)
        if search.category == "gpu" and search.subcategory:
            groups.setdefault((search.site, "gpu", search.subcategory), []).append(search)
        elif search.category == "ram" and capacity:
            ddr = re.search(r"ddr[45]", name)
            groups.setdefault((search.site, "ram", ddr.group() if ddr else "", capacity.group(1) + "gb"), []).append(search)
        elif search.category == "dyski" and capacity:
            kind = "hdd" if "hdd" in name else "ssd"
            groups.setdefault((search.site, "dyski", kind, capacity.group(1) + capacity.group(2)), []).append(search)

    parts = []
    for key, rows in groups.items():
        site, category = key[0], key[1]
        if category == "gpu":
            # wymagana pełna nazwa modelu („rtx 3060”), bo samo „580” złapałoby zasilacz 580 W
            excluded = sorted(set(rows[0].excluded).intersection(*(r.excluded for r in rows)))
            parts.append(_generic(f"{key[2]} (dowolny producent)", "gpu", site, words(key[2].replace(" ", ",")), excluded, rows))
        elif category == "ram":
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
                   excluded=[w for w in part.excluded if w not in FAMILY_WORDS])


def pc_parts(searches: list[Search]) -> list[tuple[Search, Search]]:
    """Części do rozpoznawania w komputerach: wszystkie wiersze (bez wykluczeń słów „komputer”, „pc”…)
    oraz części ogólne. Konkretny wiersz wygrywa z ogólnym, bo ma więcej wymaganych słów."""
    rows = [(search, _pc_variant(search)) for search in searches]
    return rows + [(part, _as_part(part, PC_WORDS)) for part in generic_parts(searches)]


def find_pc(offer: Offer, parts: list[tuple[Search, Search]]) -> Bundle | None:
    """Komputer z rozpoznanymi częściami (tytuł + opis): po jednej części z kategorii, najdokładniej pasującej."""
    # bez rozdzielczości („1600x900”, „1920 x 1080”), które udają modele procesorów („1600X”)
    text = RESOLUTION.sub(" ", normalize(f"{offer.title}\n{offer.description}"))
    if PC_JUNK.search(normalize(offer.title)):
        return None
    best: dict[str, Search] = {}
    for search, part in parts:
        if search.site != offer.site or not part.normalized_ok(text):
            continue
        current = best.get(search.category)
        if current is None or len(search.required) > len(current.required):
            best[search.category] = search
    if len(best) < 2 or not PC_KEY_CATEGORIES & best.keys():
        return None
    return Bundle(list(best.values()), kind="komputer")
