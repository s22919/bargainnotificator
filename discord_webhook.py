"""Wysyłanie powiadomień na Discorda przez webhook."""
import time

from curl_cffi import requests

from items import Search
from scrapers import OLX, Offer

SITE_NAMES = {OLX: "OLX", "allegro": "Allegro Lokalnie"}
SITE_COLORS = {OLX: 0x23E5DB, "allegro": 0xFF5A00}


def format_price(price: float) -> str:
    return f"{price:,.2f}".replace(",", " ").replace(".", ",").removesuffix(",00") + " zł"


def send(webhook_url: str, user_id: str, search: Search, offer: Offer) -> None:
    fields = [{"name": "Cena", "value": format_price(offer.price), "inline": True}]
    if search.estimated_price:
        margin = (search.estimated_price - offer.price) / search.estimated_price
        fields.append({"name": "Szacowana cena", "value": format_price(search.estimated_price), "inline": True})
        fields.append({"name": "Marża", "value": f"{margin:.0%}", "inline": True})
    if offer.location:
        fields.append({"name": "Lokalizacja", "value": offer.location, "inline": True})
    footer = [SITE_NAMES.get(offer.site, offer.site), search.category, search.subcategory, search.name]
    embed = {
        "title": offer.title[:256],
        "url": offer.url,
        "color": SITE_COLORS.get(offer.site, 0x5865F2),
        "fields": fields,
        "footer": {"text": " · ".join(part for part in footer if part)},
    }
    if offer.image:
        embed["thumbnail"] = {"url": offer.image}

    mention = f"<@{user_id}> " if user_id else ""
    payload = {
        "content": f"{mention}Nowa oferta [{search.category}]: **{search.name}**\n{offer.url}",
        "embeds": [embed],
        "allowed_mentions": {"users": [user_id] if user_id else []},
    }

    for _ in range(5):
        resp = requests.post(webhook_url, json=payload, timeout=30)
        if resp.status_code == 429:  # limit Discorda - czekamy ile każe
            time.sleep(float(resp.json().get("retry_after", 1)))
            continue
        resp.raise_for_status()
        return
    raise RuntimeError("Discord: przekroczono limit zapytań")
