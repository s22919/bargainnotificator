"""Missing-models report: once a week, a Discord list of models that showed up most often in OLX and Allegro
Lokalnie offers but match no row in the category files. Old parts (which we don't want anyway) and RAM are
skipped - for RAM, the generic rows ("RAM DDR4 16GB (dowolny)") cover every brand."""
import re
import threading
import time
from datetime import datetime, timedelta

import storage
from categories import canonical, label
from items import normalize
from scrapers import Offer

PATH = storage.DATA_DIR / "brakujace.json"
REPORT_PATH = storage.DATA_DIR / "raport_brakujacych.txt"
REPORT_DAYS = 7
REPORT_HOUR = 10  # the report goes out after this hour, so as not to wake anyone at night
TOP = 8
MIN_COUNT = 2
SAVE_SECONDS = 300

GPU_MODEL = re.compile(r"(?<![a-z0-9])(rtx|gtx|rx|arc)\s*-?\s*([ab]?\d{3,4})(?:\s*(ti\s*super|ti|super|xtx|xt|gre))?(?![a-z0-9])")
RYZEN = re.compile(r"(?<![a-z0-9])ryzen\s*([3579])\s*(?:pro\s*)?(\d{4}[a-z0-9]{0,3})(?![a-z0-9])")
INTEL = re.compile(r"(?<![a-z0-9])(i[3579])\s*-?\s*(\d{4,5}[a-z]{0,2})(?![a-z0-9])")
ULTRA = re.compile(r"(?<![a-z0-9])ultra\s*([579])\s*-?\s*(\d{3}[a-z]{0,2})(?![a-z0-9])")
CHIPSET = re.compile(r"(?<![a-z0-9])([abhxz]\d{3}[em]?)(?![a-z0-9])")
# motherboard chipsets for CPUs we consider too old (Ryzen 1000/2000, Intel 6th-8th gen)
OLD_CHIPSETS = re.compile(r"^(a320|b350|x370|h110|b150|h170|z170|b250|h270|z270)")
JUNK = re.compile(r"(?<![a-z])(kupie|zamienie|uszkodz|na czesci|niesprawn|laptop|notebook|sodimm|so-dimm|pudelko|opakowanie"
                  r"|wentylator do|chlodzenie do)")
BRANDS = {
    "motherboard": ("asus", "msi", "gigabyte", "asrock", "biostar", "nzxt"),
    "drives": ("samsung", "crucial", "western digital", "wd", "kingston", "lexar", "adata", "goodram", "seagate",
               "toshiba", "sandisk", "patriot", "kioxia", "silicon power", "pny", "netac", "solidigm"),
    "psu": ("corsair", "be quiet", "seasonic", "msi", "gigabyte", "endorfy", "silentiumpc", "thermaltake",
            "cooler master", "chieftec", "evga", "fsp", "xpg", "nzxt", "asus", "deepcool", "fractal", "lian li",
            "montech", "super flower", "enermax"),
    "case": ("fractal", "nzxt", "be quiet", "corsair", "lian li", "phanteks", "cooler master", "deepcool", "endorfy",
             "silentiumpc", "msi", "asus", "montech", "zalman", "thermaltake", "sharkoon", "jonsbo", "hyte", "kolink"),
    "cooling": ("noctua", "be quiet", "arctic", "deepcool", "thermalright", "cooler master", "endorfy", "silentiumpc",
                "corsair", "nzxt", "lian li", "msi", "asus", "id-cooling", "scythe", "alphacool"),
}
# words that are not part of a model name
STOP = {"zasilacz", "zasilacze", "obudowa", "chlodzenie", "procesora", "cpu", "komputerowy", "komputerowa", "do", "pc", "atx",
        "dysk", "ssd", "hdd", "pamiec", "ram", "plyta", "glowna", "karta", "graficzna", "nowy", "nowa", "uzywany",
        "uzywana", "sprawny", "sprawna", "gaming", "wentylator", "modularny", "black", "white", "czarna", "czarny",
        "biala", "bialy", "rgb", "argb", "m.2", "nvme", "sata", "w", "z", "i", "+", "-", "|", "/"}

_lock = threading.Lock()
_data: dict = {"since": None, "models": {}}
_state = {"loaded": False, "dirty": False, "saved": 0.0}


def model_key(category: str, text: str) -> str | None:
    """The model from the title (after normalize), e.g. "rtx 5070 ti", "ryzen 7 9700x", "msi b650 tomahawk",
    or None when the title doesn't look like a specific model or it's an old part."""
    if JUNK.search(text):
        return None
    if category == "gpu":
        m = GPU_MODEL.search(text)
        if not m:
            return None
        series, number, suffix = m.group(1), m.group(2), m.group(3)
        # GTX 9xx/10xx and RX 400/500 are considered too old
        if series == "gtx" and (len(number) == 3 or number.startswith("10")) or series == "rx" and len(number) == 3:
            return None
        return " ".join(part for part in (series, number, re.sub(r"\s+", " ", suffix or "")) if part)
    if category == "cpu":
        if m := RYZEN.search(text):
            return None if m.group(2)[0] in "12" else f"ryzen {m.group(1)} {m.group(2)}"
        if m := ULTRA.search(text):
            return f"core ultra {m.group(1)} {m.group(2)}"
        if m := INTEL.search(text):
            # 4 digits are generations 2-9; only the 9th is kept (6th to 8th are considered too old)
            digits = re.match(r"\d+", m.group(2)).group()
            return None if len(digits) == 4 and digits[0] != "9" else f"core {m.group(1)}-{m.group(2)}"
        return None
    if category == "drives":
        size = re.search(r"(?<![\d.])(\d+)\s*(gb|tb)", text)
        if size and size.group(2) == "gb" and int(size.group(1)) < 480:  # small, old drives
            return None
    if category == "motherboard":
        m = CHIPSET.search(text)
        if not m or OLD_CHIPSETS.match(m.group(1)):
            return None
        brand = next((b for b in BRANDS["motherboard"] if re.search(rf"(?<![a-z]){b}(?![a-z])", text)), "")
        after = [t for t in re.findall(r"[a-z0-9][a-z0-9.\-]*", text[m.end():]) if t not in STOP][:1]
        return " ".join(part for part in (brand, m.group(1), *after) if part)
    for brand in BRANDS.get(category, ()):
        if m := re.search(rf"(?<![a-z]){re.escape(brand)}(?![a-z])", text):
            tokens = [t for t in re.findall(r"[a-z0-9][a-z0-9.\-!]*", text[m.end():]) if t not in STOP][:2]
            return " ".join([brand, *tokens]) if tokens else None
    return None


def _merge_legacy(models: dict) -> dict:
    """Data saved before the translation uses Polish category names ("procesor") - merge them into the new ones."""
    merged: dict = {}
    for category, entries in models.items():
        target = merged.setdefault(canonical(category), {})
        for key, entry in entries.items():
            if key in target:
                target[key]["n"] += entry["n"]
            else:
                target[key] = entry
    return merged


def load() -> None:
    with _lock:
        if _state["loaded"]:
            return
        _state["loaded"] = True
        _data.update(storage.read_json(PATH, {}))
        _data["models"] = _merge_legacy(_data.get("models") or {})
        if not _data.get("since"):
            _data["since"] = datetime.now().isoformat(timespec="seconds")
            _state["dirty"] = True


def note_unmatched(category: str, offer: Offer) -> None:
    """Remembers the model from an offer that matches no row of the category."""
    key = model_key(category, normalize(offer.title))
    if not key:
        return
    with _lock:
        models = _data["models"].setdefault(category, {})
        entry = models.setdefault(key, {"n": 0, "przyklad": offer.title, "link": offer.url})
        entry["n"] += 1
        _state["dirty"] = True


def save(force: bool = False) -> None:
    with _lock:
        if not _state["dirty"] or not force and time.time() - _state["saved"] < SAVE_SECONDS:
            return
        try:
            storage.write_json(PATH, _data)
            _state.update(dirty=False, saved=time.time())
        except OSError:
            pass


def report_text() -> tuple[str, list[dict]]:
    """Text for the file and the fields of the Discord message (one per category)."""
    lines, fields = [], []
    for category, models in sorted(_data["models"].items()):
        # single offers are usually noise (laptops in the wrong category, part numbers)
        top = [kv for kv in sorted(models.items(), key=lambda kv: -kv[1]["n"]) if kv[1]["n"] >= MIN_COUNT][:TOP]
        if not top:
            continue
        lines.append(f"[{category}]")
        lines += [f"  {model}: {entry['n']}x, np. {entry['przyklad']} ({entry['link']})" for model, entry in top]
        value = "\n".join(f"• {model} - {entry['n']}×" for model, entry in top)
        fields.append({"name": label(category), "value": value[:1024], "inline": True})
    return "\n".join(lines), fields


def maybe_report(send) -> bool:
    """Once a week (after 10:00) sends the report via send(text, embed) and starts counting again."""
    now = datetime.now()
    with _lock:
        since = datetime.fromisoformat(_data["since"]) if _data.get("since") else now
        if now - since < timedelta(days=REPORT_DAYS) or now.hour < REPORT_HOUR:
            return False
        text, fields = report_text()
        _data.update(since=now.isoformat(timespec="seconds"), models={})
        _state["dirty"] = True
    if fields:
        header = f"Najczęstsze modele z ofert od {since:%d.%m} do {now:%d.%m}, do których nie pasuje żaden wiersz"
        try:
            REPORT_PATH.write_text(header + ":\n\n" + text + "\n", encoding="utf-8")
        except OSError:
            pass
        embed = {
            "title": "📋 Brakujące modele - raport tygodniowy",
            "description": header + ". Dopisz wybrane do plików kategorii i uruchom update_prices.bat "
                                    "(szczegóły i przykładowe oferty: raport_brakujacych.txt).",
            "fields": fields,
            "color": 0x5865F2,
        }
        send("Raport brakujących modeli", embed)
    save(force=True)
    return True
