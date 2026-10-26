"""Wysyłanie powiadomień na Discorda przez webhook."""
import time

from curl_cffi import requests

from bundles import Bundle
from items import Search
from scrapers import EBAY, OLX, Offer

SITE_NAMES = {OLX: "OLX", "allegro": "Allegro Lokalnie", EBAY: "eBay"}
SITE_COLORS = {OLX: 0x23E5DB, "allegro": 0xFF5A00, EBAY: 0xE53238}
# kolor ramki: zielony = oferta poniżej typowej ceny używanego, szary = powyżej
GREEN, GRAY = 0x2ECC71, 0x95A5A6


def format_price(price: float) -> str:
    return f"{price:,.2f}".replace(",", " ").replace(".", ",").removesuffix(",00") + " zł"


def difference(price: float, reference: float) -> str:
    """„540 zł taniej (−45%)” albo „50 zł drożej (+8%)”."""
    diff = reference - price
    word = "taniej" if diff >= 0 else "drożej"
    return f"{format_price(abs(diff))} {word} ({-diff / reference:+.0%})".replace("-", "−")


def price_fields(offer: Offer, label: str = "Cena") -> list[dict]:
    """Cena w zł; dla eBay razem z wysyłką do Polski i z kwotą w oryginalnej walucie."""
    if not offer.original_price:
        return [{"name": label, "value": format_price(offer.price), "inline": True}]
    return [
        {"name": f"{label} z wysyłką do PL", "value": format_price(offer.price), "inline": True},
        {"name": "W walucie sprzedawcy", "value": offer.original_price, "inline": True},
    ]


def headline(search: Search, offer: Offer) -> str:
    """Najważniejsza informacja, pokazywana dużą czcionką: o ile taniej niż nowy (albo niż typowy używany)."""
    if search.new_price:
        return f"{difference(offer.price, search.new_price)} niż nowy"
    if search.estimated_price:
        return f"{difference(offer.price, search.estimated_price)} niż typowy używany"
    return format_price(offer.price)


def send(webhook_url: str, user_id: str, search: Search, offer: Offer) -> None:
    fields = price_fields(offer)
    if search.new_price:
        source = f" ({search.new_price_source})" if search.new_price_source else ""
        fields.append({"name": "Nowy w sklepie", "value": format_price(search.new_price) + source, "inline": True})
    color = SITE_COLORS.get(offer.site, 0x5865F2)
    if search.estimated_price:
        below_used = offer.price <= search.estimated_price
        color = GREEN if below_used else GRAY
        fields.append({"name": "Typowy używany", "value": format_price(search.estimated_price), "inline": True})
        fields.append({
            "name": "Względem używanego",
            "value": ("🟢 " if below_used else "⚪ ") + difference(offer.price, search.estimated_price),
            "inline": True,
        })
    if offer.location:
        fields.append({"name": "Lokalizacja", "value": offer.location, "inline": True})
    footer = [SITE_NAMES.get(offer.site, offer.site), search.category, search.subcategory, search.name]
    embed = {
        "title": offer.title[:256],
        "url": offer.url,
        "color": color,
        "fields": fields,
        "footer": {"text": " · ".join(part for part in footer if part)},
    }
    if offer.image:
        embed["thumbnail"] = {"url": offer.image}

    # „## ” = duża czcionka na Discordzie
    post(webhook_url, user_id, f"**{search.name}** [{search.category}]\n## {headline(search, offer)}\n{offer.url}", embed)


def bundle_headline(bundle: Bundle, offer: Offer) -> str:
    return f"{bundle.kind.capitalize()}: {difference(offer.price, bundle.separate_value)} niż części osobno"


def send_bundle(webhook_url: str, user_id: str, bundle: Bundle, offer: Offer) -> None:
    lines = []
    for part in bundle.parts:
        if part.new_price:
            lines.append(f"• {part.name}: nowy {format_price(part.new_price)}")
        elif part.generic:
            lines.append(f"• {part.name}: ok. {format_price(part.price_max or 0)} (mediana marek), używany ok. "
                         f"{format_price(part.estimated_price or 0)}")
        else:
            lines.append(f"• {part.name}: używany ok. {format_price(part.estimated_price or 0)} (wycofany)")
    fields = [
        *price_fields(offer, f"Cena ({bundle.kind})"),
        {"name": "Części osobno", "value": format_price(bundle.separate_value), "inline": True},
    ]
    color = SITE_COLORS.get(offer.site, 0x5865F2)
    if bundle.used_value:
        below_used = offer.price <= bundle.used_value
        color = GREEN if below_used else GRAY
        fields.append({"name": "Typowo używane razem", "value": format_price(bundle.used_value), "inline": True})
        fields.append({
            "name": "Względem używanych",
            "value": ("🟢 " if below_used else "⚪ ") + difference(offer.price, bundle.used_value),
            "inline": True,
        })
    if offer.location:
        fields.append({"name": "Lokalizacja", "value": offer.location, "inline": True})
    embed = {
        "title": offer.title[:256],
        "url": offer.url,
        "description": "Rozpoznane części (inne rzeczy, np. obudowa czy zasilacz bez modelu, nie są wliczone):\n"
                       + "\n".join(lines),
        "color": color,
        "fields": fields,
        "footer": {"text": f"{SITE_NAMES.get(offer.site, offer.site)} · {bundle.kind}"},
    }
    if offer.image:
        embed["thumbnail"] = {"url": offer.image}
    names = " + ".join(part.name for part in bundle.parts)
    post(webhook_url, user_id, f"**{names}**\n## {bundle_headline(bundle, offer)}\n{offer.url}", embed)


def post(webhook_url: str, user_id: str, text: str, embed: dict) -> None:
    mention = f"<@{user_id}> " if user_id else ""
    payload = {
        "content": mention + text,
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
