"""Pobieranie listy ofert z OLX i Allegro Lokalnie."""
import json
import re
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import quote, urlencode, urlparse, parse_qsl, urlunparse

from bs4 import BeautifulSoup

import http_client

OLX = "olx"
ALLEGRO = "allegro"


@dataclass
class Offer:
    id: str
    site: str
    title: str
    url: str
    price: float | None
    created: datetime | None = None  # tylko OLX podaje datę dodania
    location: str = ""
    image: str = ""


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


def build_search_url(site: str, query: str, category: str = "") -> str:
    """Zwraca link wyszukiwania posortowany od najnowszych.

    `query` może być gotowym linkiem albo samą frazą. Fraza z kategorią z OLX_CATEGORIES
    szuka tylko w odpowiedniej kategorii serwisu."""
    if query.startswith("http"):
        if site == OLX:
            return _set_query_param(query, "search[order]", "created_at:desc")
        return _set_query_param(query, "sort", "startingTime-desc")

    slug = quote(re.sub(r"\s+", "-", query.strip().lower()))
    if site == OLX:
        path = f"elektronika/komputery/podzespoly-i-czesci/{OLX_CATEGORIES[category]}/" if category in OLX_CATEGORIES else "oferty/"
        return f"https://www.olx.pl/{path}q-{slug}/?search%5Border%5D=created_at:desc"
    path = f"{ALLEGRO_COMPONENTS}/" if category in OLX_CATEGORIES else ""
    return f"https://allegrolokalnie.pl/oferty/{path}q/{slug}?sort=startingTime-desc"


def page_url(url: str, page: int) -> str:
    return url if page == 1 else _set_query_param(url, "page", str(page))


def fetch_offers(site: str, url: str, wait_if_blocked: bool = False) -> list[Offer]:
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
    soup = BeautifulSoup(resp.text, "html.parser")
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
    soup = BeautifulSoup(resp.text, "html.parser")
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


def _parse_olx(html: str) -> list[Offer]:
    marker = "window.__PRERENDERED_STATE__"
    start = html.find(marker)
    if start == -1:
        raise ValueError("OLX: nie znaleziono danych ofert na stronie (zmieniła się budowa strony?)")
    raw_js = html[start + len(marker):].split("=", 1)[1].lstrip()
    # stan jest zapisany jako string JSON zawierający JSON
    raw, _ = json.JSONDecoder().raw_decode(raw_js)
    state = json.loads(raw)

    offers = []
    for ad in state["listing"]["listing"]["ads"]:
        regular = (ad.get("price") or {}).get("regularPrice") or {}
        city = ((ad.get("location") or {}).get("cityName")) or ""
        photos = ad.get("photos") or []
        offers.append(Offer(
            id=str(ad["id"]),
            site=OLX,
            title=ad["title"],
            url=ad["url"],
            price=regular.get("value"),
            created=datetime.fromisoformat(ad["createdTime"]) if ad.get("createdTime") else None,
            location=city,
            image=photos[0] if photos else "",
        ))
    return offers


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


def _parse_allegro(html: str) -> list[Offer]:
    soup = BeautifulSoup(html, "html.parser")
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
        offers.append(Offer(
            id=offer_id,
            site=ALLEGRO,
            title=title_el.get_text(strip=True),
            url="https://allegrolokalnie.pl" + card["href"] if card["href"].startswith("/") else card["href"],
            price=price,
            location=location_el.get_text(" ", strip=True) if location_el else "",
            image=img_el.get("src", "") if img_el else "",
        ))
    return offers
