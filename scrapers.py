"""Pobieranie listy ofert z OLX i Allegro Lokalnie."""
import html as html_lib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import quote, urlencode, urlparse, parse_qsl, urlunparse

from bs4 import BeautifulSoup, SoupStrainer

import http_client

try:  # lxml czyta strony kilka razy szybciej niż wbudowany parser (wbudowany działa, gdy lxml brak)
    import lxml  # noqa: F401
    HTML_PARSER = "lxml"
except ImportError:
    HTML_PARSER = "html.parser"

OLX = "olx"
ALLEGRO = "allegro"
EBAY = "ebay"
# gotowe komputery - osobna kategoria pobierania (bez pliku CSV), wyceniana z sumy części
PCS = "komputery"
# stan przedmiotu: nowy, używany, uszkodzony ("" = serwis nie podał)
NEW, USED, DAMAGED = "new", "used", "damaged"


@dataclass
class Offer:
    id: str
    site: str
    title: str
    url: str
    price: float | None
    created: datetime | None = None  # OLX i eBay podają datę dodania
    location: str = ""
    image: str = ""
    condition: str = ""
    original_price: str = ""  # eBay: cena w obcej walucie i wysyłka, przed przeliczeniem na zł
    description: str = ""  # opis ogłoszenia (tylko OLX podaje go na liście ofert)
    seller: str = ""  # identyfikator sprzedawcy (OLX, eBay) - do wykrywania serii identycznych ofert
    seller_since: datetime | None = None  # OLX: od kiedy sprzedawca ma konto
    business: bool = False  # OLX: sprzedaje firma
    negotiable: bool = False  # cena do negocjacji
    delivery: bool = False  # OLX: można kupić z Przesyłką OLX
    delivery_price: float | None = None  # OLX: najtańsza dostawa w Przesyłce OLX
    auction: bool = False  # Allegro Lokalnie: licytacja - cena może jeszcze wzrosnąć
    seller_rating: str = ""  # eBay: odsetek pozytywnych ocen sprzedawcy i ich liczba
    params: dict = field(default_factory=dict)  # OLX: parametry ogłoszenia (pojemność, typ pamięci, ...)


def site_from_url(url: str) -> str | None:
    host = urlparse(url).netloc.lower()
    if "olx.pl" in host:
        return OLX
    if "allegrolokalnie.pl" in host:
        return ALLEGRO
    return None


def _set_query_param(url: str, key: str, value: str) -> str:
    parts = urlparse(url)
    params = [(k, v) for k, v in parse_qsl(parts.query) if k != key]
    params.append((key, value))
    return urlunparse(parts._replace(query=urlencode(params, safe=":[]")))


# kategorie serwisów odpowiadające naszym plikom kategorii - dzięki nim w wynikach nie ma laptopów i zestawów
OLX_CATEGORIES = {
    "procesor": "procesory",
    "plytaglowna": "plyty-glowne",
    "ram": "pamieci-ram",
    "gpu": "karty-graficzne",
    "dyski": "dyski",
    "zasilacze": "zasilacze",
    "obudowa": "obudowy",
    "chlodzenie": "chlodzenie-do-komputerow",
}
ALLEGRO_COMPONENTS = "komputery/podzespoly-komputerowe-4226"
# podkategorie Allegro Lokalnie (dyski nie mają własnej - wtedy wszystkie podzespoły)
ALLEGRO_CATEGORIES = {
    "procesor": "podzespoly-komputerowe/procesory-257222",
    "plytaglowna": "podzespoly-komputerowe/plyty-glowne-4228",
    "ram": "podzespoly-komputerowe/pamiec-ram-257226",
    "gpu": "podzespoly-komputerowe/karty-graficzne-260019",
    "dyski": ALLEGRO_COMPONENTS,
    "zasilacze": "podzespoly-komputerowe/zasilacze-259437",
    "obudowa": "podzespoly-komputerowe/obudowy-259436",
    "chlodzenie": "podzespoly-komputerowe/chlodzenie-i-tuning-260015",
}


def build_search_url(site: str, query: str, category: str = "") -> str:
    """Zwraca link wyszukiwania posortowany od najnowszych.

    `query` może być gotowym linkiem albo samą frazą. Fraza z kategorią z OLX_CATEGORIES
    szuka tylko w odpowiedniej kategorii serwisu."""
    if query.startswith("http"):
        if site == OLX:
            return _set_query_param(query, "search[order]", "created_at:desc")
        return _set_query_param(query, "sort", "startingTime-desc")

    if site == EBAY:
        import ebay  # import tutaj, bo ebay.py importuje ten moduł
        return ebay.search_url(query)
    slug = quote(re.sub(r"\s+", "-", query.strip().lower()))
    if site == OLX:
        path = f"elektronika/komputery/podzespoly-i-czesci/{OLX_CATEGORIES[category]}/" if category in OLX_CATEGORIES else "oferty/"
        return f"https://www.olx.pl/{path}q-{slug}/?search%5Border%5D=created_at:desc"
    path = f"{ALLEGRO_COMPONENTS}/" if category in OLX_CATEGORIES else ""
    return f"https://allegrolokalnie.pl/oferty/{path}q/{slug}?sort=startingTime-desc"


def category_feed_url(site: str, category: str) -> str | None:
    """Najnowsze ogłoszenia z całej kategorii serwisu (None = kategoria bez odpowiednika w serwisie)."""
    if category == PCS:
        if site == OLX:
            return "https://www.olx.pl/elektronika/komputery/komputery-stacjonarne/?search%5Border%5D=created_at:desc"
        if site == ALLEGRO:
            return "https://allegrolokalnie.pl/oferty/komputery/komputery-stacjonarne-486?sort=startingTime-desc"
        return None
    if site == OLX and category in OLX_CATEGORIES:
        return f"https://www.olx.pl/elektronika/komputery/podzespoly-i-czesci/{OLX_CATEGORIES[category]}/?search%5Border%5D=created_at:desc"
    if site == ALLEGRO and category in ALLEGRO_CATEGORIES:
        return f"https://allegrolokalnie.pl/oferty/{ALLEGRO_CATEGORIES[category]}?sort=startingTime-desc"
    return None


def page_url(url: str, page: int) -> str:
    return url if page == 1 else _set_query_param(url, "page", str(page))


def fetch_offers(site: str, url: str, wait_if_blocked: bool = False) -> list[Offer]:
    if site == EBAY:
        import ebay
        return ebay.fetch(url)
    resp = http_client.get(url, wait_if_blocked=wait_if_blocked)
    if site == OLX:
        return _parse_olx(resp.text)
    return _parse_allegro(resp.text)


@dataclass
class ShopProduct:
    name: str
    category: str
    price: float


def fetch_skapiec(query: str) -> list[ShopProduct]:
    """Najniższe ceny nowych produktów z porównywarki skapiec.pl (zbiera oferty wielu sklepów, m.in. x-kom).
    Kategoria to numer kategorii Skąpca (np. 14 = karty graficzne)."""
    resp = http_client.get("https://www.skapiec.pl/szukaj", params={"query": query})
    soup = BeautifulSoup(resp.text, HTML_PARSER)
    products = []
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
        except ValueError:
            continue
        listing = data.get("mainEntity") if isinstance(data, dict) else None
        if not isinstance(listing, dict) or listing.get("@type") != "ItemList":
            continue
        for element in listing.get("itemListElement", []):
            item = element.get("item", {})
            price = (item.get("offers") or {}).get("lowPrice")
            category = re.search(r"/cat/(\d+)/", item.get("url", ""))
            if price:
                products.append(ShopProduct(
                    name=item.get("name", ""),
                    category=category.group(1) if category else "",
                    price=float(price),
                ))
    return products


def fetch_morele(query: str) -> list[ShopProduct]:
    """Produkty nowe z wyszukiwarki morele.net (pierwsza strona wyników)."""
    resp = http_client.get("https://www.morele.net/wyszukiwarka/", params={"q": query})
    soup = BeautifulSoup(resp.text, HTML_PARSER)
    products = []
    for card in soup.select('[data-testid="product-card"][data-product-price]'):
        try:
            price = float(card["data-product-price"])
        except ValueError:
            continue
        products.append(ShopProduct(
            name=card.get("data-product-name", ""),
            category=card.get("data-product-category-name", ""),
            price=price,
        ))
    return products


def _plain_text(html: str) -> str:
    """Opis z HTML: nowe linie zostają (linie specyfikacji komputera), znaczniki i encje znikają."""
    text = re.sub(r"<br\s*/?>|<p[^>]*>|</p>|</li>|</div>", "\n", html, flags=re.I)
    return html_lib.unescape(re.sub(r"<[^>]+>", " ", text))


def _param_value(value) -> str:
    """Wartość parametru OLX jako tekst (parametry wielokrotnego wyboru są listą)."""
    return ",".join(map(str, value)) if isinstance(value, list) else str(value or "")


def _date(value: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(value) if value else None
    except ValueError:
        return None


def _parse_olx(html: str) -> list[Offer]:
    marker = "window.__PRERENDERED_STATE__"
    start = html.find(marker)
    if start == -1:
        raise ValueError("OLX: nie znaleziono danych ofert na stronie (zmieniła się budowa strony?)")
    raw_js = html[start + len(marker):].split("=", 1)[1].lstrip()
    # stan jest zapisany jako string JSON zawierający JSON
    raw, _ = json.JSONDecoder().raw_decode(raw_js)
    page = json.loads(raw)

    offers = []
    for ad in page["listing"]["listing"]["ads"]:
        regular = (ad.get("price") or {}).get("regularPrice") or {}
        city = ((ad.get("location") or {}).get("cityName")) or ""
        photos = ad.get("photos") or []
        params = {p["key"]: _param_value(p.get("normalizedValue")) for p in ad.get("params") or [] if p.get("key")}
        user = ad.get("user") or {}
        delivery = bool(((ad.get("delivery") or {}).get("rock") or {}).get("active"))
        cents = (((ad.get("payAndShip") or {}).get("deliveryPrice") or {}).get("baseAmount") or {}).get("cents")
        offers.append(Offer(
            id=str(ad["id"]),
            site=OLX,
            title=ad["title"],
            url=ad["url"],
            price=regular.get("value"),
            created=_date(ad.get("createdTime")),
            location=city,
            image=photos[0] if photos else "",
            condition=params.get("state") if params.get("state") in (NEW, USED, DAMAGED) else "",
            description=_plain_text(ad.get("description") or ""),
            seller=str(user.get("id") or ""),
            seller_since=_date(user.get("created")),
            business=bool(ad.get("isBusiness")),
            negotiable=bool(regular.get("negotiable")),
            delivery=delivery,
            delivery_price=cents / 100 if delivery and cents else None,
            params=params,
        ))
    return offers


# Allegro Lokalnie podaje stan tylko w danych strony (schema.org), po adresie oferty
SCHEMA_CONDITIONS = {"NewCondition": NEW, "UsedCondition": USED, "RefurbishedCondition": USED, "DamagedCondition": DAMAGED}


def _allegro_conditions(soup: BeautifulSoup) -> dict[str, str]:
    conditions = {}
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
        except ValueError:
            continue
        if not isinstance(data, dict) or data.get("@type") != "ItemList":
            continue
        for element in data.get("itemListElement", []):
            item = element.get("item", {})
            condition = SCHEMA_CONDITIONS.get(str(item.get("itemCondition", "")).rsplit("/", 1)[-1])
            if item.get("url") and condition:
                conditions[urlparse(item["url"]).path] = condition
    return conditions


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


def _parse_allegro(html: str) -> list[Offer]:
    # tylko karty ofert i dane schema.org - reszty strony nie budujemy (szybciej)
    soup = BeautifulSoup(html, HTML_PARSER, parse_only=SoupStrainer(["a", "script"]))
    conditions = _allegro_conditions(soup)
    offers = []
    for card in soup.select("a.mlc-card.mlc-itembox"):
        offer_id = card.get("data-card-analytics-click")
        title_el = card.select_one("h3.mlc-itembox__title")
        if not offer_id or not title_el:
            continue
        price_el = card.select_one(".mlc-itembox__price .ml-offer-price")
        price = None
        if price_el:
            dollars = _digits(price_el.select_one(".ml-offer-price__dollars").get_text()) if price_el.select_one(".ml-offer-price__dollars") else ""
            cents = _digits(price_el.select_one(".ml-offer-price__cents").get_text()) if price_el.select_one(".ml-offer-price__cents") else ""
            if dollars:
                price = float(dollars) + (int(cents) / 100 if cents else 0)
        location_el = card.select_one(".mlc-itembox__location")
        img_el = card.select_one(".mlc-itembox__image img")
        offer_type = card.select_one(".mlc-itembox__offer-type")
        offers.append(Offer(
            id=offer_id,
            site=ALLEGRO,
            title=title_el.get_text(strip=True),
            url="https://allegrolokalnie.pl" + card["href"] if card["href"].startswith("/") else card["href"],
            price=price,
            location=location_el.get_text(" ", strip=True) if location_el else "",
            image=img_el.get("src", "") if img_el else "",
            condition=conditions.get(urlparse(card["href"]).path, ""),
            negotiable=card.select_one(".ml-negotiation-etiquette") is not None,
            # typy ofert: buy_now (kup teraz), bidding (licytacja), classified (ogłoszenie)
            auction=bool(offer_type and "mlc-itembox__offer-type--bidding" in offer_type.get("class", [])),
        ))
    return offers
