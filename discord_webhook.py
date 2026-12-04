"""Sending alerts to Discord through a webhook. The message texts are in Polish."""
import re
import time
from datetime import datetime, timezone

from curl_cffi import requests

from bundles import Bundle
from categories import label
from items import Search, normalize
from scrapers import EBAY, OLX, Offer

SITE_NAMES = {OLX: "OLX", "allegro": "Allegro Lokalnie", EBAY: "eBay"}
SITE_COLORS = {OLX: 0x23E5DB, "allegro": 0xFF5A00, EBAY: 0xE53238}
# deal tier relative to the typical used price: emoji and embed colour
TIERS = {
    "okazja": ("🔥", 0xE67E22),  # steal: up to 80% of the typical used price
    "dobra": ("🟢", 0x2ECC71),  # good: up to the typical used price
    "zwykla": ("⚪", 0x95A5A6),  # regular: cheaper than new, but above the typical used price
}
settings = {"deal_share": 0.8}
# contact outside the platform and prepayments - typical of scams
SCAM_PHRASES = re.compile(r"whatsapp|telegram|napisz (na )?(mail|e-?maila?)|kontakt (mailowy|e-?mail)|tylko przelew"
                          r"|przedplat|zaliczk")
NEW_ACCOUNT_DAYS = 30
VERY_CHEAP = 0.5


def format_price(price: float) -> str:
    return f"{price:,.2f}".replace(",", " ").replace(".", ",").removesuffix(",00") + " zł"


def difference(price: float, reference: float) -> str:
    """Text like "540 zł taniej (−45%)" (cheaper) or "50 zł drożej (+8%)" (more expensive)."""
    diff = reference - price
    word = "taniej" if diff >= 0 else "drożej"
    return f"{format_price(abs(diff))} {word} ({-diff / reference:+.0%})".replace("-", "−")


def tier(price: float, used: float | None) -> str:
    if not used:
        return "zwykla"
    if price <= used * settings["deal_share"]:
        return "okazja"
    return "dobra" if price <= used else "zwykla"


def should_ping(price: float, used: float | None, store: float | None, auction: bool) -> bool:
    """@everyone only for 🔥 and 🟢 - not for auctions (the price will still go up) or offers above the new price
    in a shop (also when the shop price is suspicious and isn't a threshold)."""
    return tier(price, used) != "zwykla" and not auction and not (store and price >= store)


def price_fields(offer: Offer, label: str = "Cena") -> list[dict]:
    """Price in PLN; for eBay including shipping to Poland, plus the amount in the original currency."""
    if not offer.original_price:
        return [{"name": label, "value": format_price(offer.price), "inline": True}]
    return [
        {"name": f"{label} z wysyłką do PL", "value": format_price(offer.price), "inline": True},
        {"name": "W walucie sprzedawcy", "value": offer.original_price, "inline": True},
    ]


def _date(value: str) -> str:
    try:
        return datetime.fromisoformat(value).strftime("%d.%m.%Y")
    except ValueError:
        return value


def new_price_fields(search: Search) -> list[dict]:
    """New-item price: shop and check date, and when the price is not a threshold - why."""
    if not search.store_price:
        return []
    source = ", ".join(part for part in (search.new_price_source, _date(search.new_price_date)) if part)
    value = format_price(search.store_price) + (f" ({source})" if source else "")
    if search.new_price:
        return [{"name": "Nowy w sklepie", "value": value, "inline": True}]
    return [{"name": "Cena w sklepie (nie jest progiem)", "value": f"{value} - {search.new_price_note}", "inline": False}]


def account_age_days(offer: Offer) -> int | None:
    if not offer.seller_since:
        return None
    since = offer.seller_since if offer.seller_since.tzinfo else offer.seller_since.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - since).days


def seller_fields(offer: Offer) -> list[dict]:
    """Who sells and how to buy: business / private, account age, OLX shipping, negotiable, auction."""
    fields = []
    if offer.site == OLX:
        who = "firma" if offer.business else "osoba prywatna"
        age = account_age_days(offer)
        if age is not None:
            who += f", ⚠ nowe konto ({age} dni)" if age < NEW_ACCOUNT_DAYS else f", konto od {offer.seller_since:%Y}"
        fields.append({"name": "Sprzedawca", "value": who, "inline": True})
        delivery = "nie (odbiór osobisty)"
        if offer.delivery:
            delivery = f"tak, od {format_price(offer.delivery_price)}" if offer.delivery_price else "tak"
        fields.append({"name": "Przesyłka OLX", "value": delivery, "inline": True})
    elif offer.seller_rating:
        fields.append({"name": "Sprzedawca", "value": offer.seller_rating, "inline": True})
    if offer.negotiable:
        fields.append({"name": "Negocjacja", "value": "cena do negocjacji", "inline": True})
    if offer.auction:
        fields.append({"name": "Licytacja", "value": "cena może jeszcze wzrosnąć", "inline": True})
    return fields


def warnings(offer: Offer, used: float | None) -> list[str]:
    """Warning signs (🚩): a request to contact off-platform or to prepay, a very cheap offer from a new account."""
    reasons = []
    if SCAM_PHRASES.search(normalize(f"{offer.title}\n{offer.description}")):
        reasons.append("prośba o kontakt poza serwisem albo przedpłatę")
    age = account_age_days(offer)
    if used and offer.price < used * VERY_CHEAP and age is not None and age < NEW_ACCOUNT_DAYS:
        reasons.append(f"ponad połowę taniej niż typowo, a konto ma {age} dni")
    return reasons


def headline(search: Search, offer: Offer) -> str:
    """The key information, shown in large type: how much cheaper than new (or than the typical used price)."""
    mark = TIERS[tier(offer.price, search.estimated_price)][0]
    if search.new_price:
        return f"{mark} {difference(offer.price, search.new_price)} niż nowy"
    if search.estimated_price:
        return f"{mark} {difference(offer.price, search.estimated_price)} niż typowy używany"
    return format_price(offer.price)


def send(webhook_url: str, search: Search, offer: Offer) -> None:
    used = search.estimated_price
    level = tier(offer.price, used)
    fields = price_fields(offer) + new_price_fields(search)
    color = SITE_COLORS.get(offer.site, 0x5865F2)
    if used:
        color = TIERS[level][1]
        info = f" ({search.estimate_info})" if search.estimate_info else ""
        fields.append({"name": "Typowy używany", "value": format_price(used) + info, "inline": True})
        fields.append({"name": "Względem używanego", "value": f"{TIERS[level][0]} {difference(offer.price, used)}", "inline": True})
    fields += seller_fields(offer)
    if offer.location:
        fields.append({"name": "Lokalizacja", "value": offer.location, "inline": True})
    flags = warnings(offer, used)
    if flags:
        fields.append({"name": "🚩 Uwaga", "value": "; ".join(flags), "inline": False})
    footer = [SITE_NAMES.get(offer.site, offer.site), label(search.category), search.subcategory, search.name]
    embed = {
        "title": offer.title[:256],
        "url": offer.url,
        "color": color,
        "fields": fields,
        "footer": {"text": " · ".join(part for part in footer if part)},
    }
    if offer.image:
        embed["thumbnail"] = {"url": offer.image}

    # "## " = large type on Discord
    flag = "🚩 " if flags else ""
    ping = should_ping(offer.price, used, search.store_price, offer.auction)
    post(webhook_url, f"**{search.name}** [{label(search.category)}]\n## {flag}{headline(search, offer)}\n{offer.url}",
         embed, ping)


def bundle_headline(bundle: Bundle, offer: Offer) -> str:
    mark = TIERS[tier(offer.price, bundle.used_value)][0]
    return f"{mark} {bundle.kind.capitalize()}: {difference(offer.price, bundle.separate_value)} niż części osobno"


def send_bundle(webhook_url: str, bundle: Bundle, offer: Offer) -> None:
    lines = []
    for part in bundle.parts:
        if part.new_price:
            lines.append(f"• {part.name}: nowy {format_price(part.new_price)}")
        elif part.generic:
            lines.append(f"• {part.name}: ok. {format_price(part.price_max or 0)} (mediana marek), używany ok. "
                         f"{format_price(part.estimated_price or 0)}")
        else:
            lines.append(f"• {part.name}: używany ok. {format_price(part.estimated_price or 0)} (bez pewnej ceny nowego)")
    fields = [
        *price_fields(offer, f"Cena ({bundle.kind})"),
        {"name": "Części osobno", "value": format_price(bundle.separate_value), "inline": True},
    ]
    used = bundle.used_value
    color = SITE_COLORS.get(offer.site, 0x5865F2)
    if used:
        level = tier(offer.price, used)
        color = TIERS[level][1]
        fields.append({"name": "Typowo używane razem", "value": format_price(used), "inline": True})
        fields.append({"name": "Względem używanych", "value": f"{TIERS[level][0]} {difference(offer.price, used)}", "inline": True})
    fields += seller_fields(offer)
    if offer.location:
        fields.append({"name": "Lokalizacja", "value": offer.location, "inline": True})
    flags = warnings(offer, used)
    if flags:
        fields.append({"name": "🚩 Uwaga", "value": "; ".join(flags), "inline": False})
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
    flag = "🚩 " if flags else ""
    ping = should_ping(offer.price, used, None, offer.auction)
    post(webhook_url, f"**{names}**\n## {flag}{bundle_headline(bundle, offer)}\n{offer.url}", embed, ping)


def post(webhook_url: str, text: str, embed: dict | None = None, ping: bool = False) -> None:
    """ping = @everyone (notifies the whole channel; the webhook needs the "Mention @everyone" permission,
    otherwise it's plain text). Without a ping the message appears in the channel silently."""
    payload = {
        "content": ("@everyone " if ping else "") + text,
        "allowed_mentions": {"parse": ["everyone"] if ping else []},
    }
    if embed:
        payload["embeds"] = [embed]
    for _ in range(5):
        resp = requests.post(webhook_url, json=payload, timeout=30)
        if resp.status_code == 429:  # Discord rate limit - wait as long as it says
            time.sleep(float(resp.json().get("retry_after", 1)))
            continue
        resp.raise_for_status()
        return
    raise RuntimeError("Discord: przekroczono limit zapytań")
