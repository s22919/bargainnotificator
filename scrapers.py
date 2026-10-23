"""Pobieranie listy ofert z OLX i Allegro Lokalnie."""
import json
import re
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import quote, urlencode, urlparse, parse_qsl, urlunparse

from bs4 import BeautifulSoup
from curl_cffi import requests

OLX = "olx"
ALLEGRO = "allegro"

# curl_cffi podszywa się pod Chrome - bez tego OLX zwraca 403
_session = requests.Session(impersonate="chrome")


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


def build_search_url(site: str, query: str) -> str:
    """Zwraca link wyszukiwania posortowany od najnowszych.

    `query` może być gotowym linkiem albo samą frazą."""
    if query.startswith("http"):
        if site == OLX:
            return _set_query_param(query, "search[order]", "created_at:desc")
        return _set_query_param(query, "sort", "startingTime-desc")

    slug = quote(re.sub(r"\s+", "-", query.strip().lower()))
    if site == OLX:
        return f"https://www.olx.pl/oferty/q-{slug}/?search%5Border%5D=created_at:desc"
    return f"https://allegrolokalnie.pl/oferty/q/{slug}?sort=startingTime-desc"


def fetch_offers(site: str, url: str) -> list[Offer]:
    resp = _session.get(url, timeout=30)
    resp.raise_for_status()
    if site == OLX:
        return _parse_olx(resp.text)
    return _parse_allegro(resp.text)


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


def _parse_price(text: str) -> float | None:
    digits = re.sub(r"[^\d,]", "", text).replace(",", ".")
    return float(digits) if digits else None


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
            dollars = price_el.select_one(".ml-offer-price__dollars")
            cents = price_el.select_one(".ml-offer-price__cents")
            text = (dollars.get_text() if dollars else "") + ("," + cents.get_text() if cents else "")
            price = _parse_price(text)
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
