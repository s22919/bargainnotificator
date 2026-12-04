"""eBay through the official Browse API: the newest offers from Europe that ship to Poland, prices in PLN
including shipping.

The keys (client_id, client_secret) are free at developer.ebay.com and go into config.ini [ebay]."""
import base64
import threading
import time
from datetime import date, datetime
from urllib.parse import urlencode

from curl_cffi import requests

import http_client
import metrics
import storage
from categories import PCS
from scrapers import DAMAGED, EBAY, NEW, USED, Offer

API = "https://api.ebay.com/buy/browse/v1/item_summary/search"
TOKEN_URL = "https://api.ebay.com/identity/v1/oauth2/token"

settings = {
    "client_id": "",
    "client_secret": "",
    "markets": ["EBAY_DE", "EBAY_GB", "EBAY_FR", "EBAY_IT", "EBAY_ES", "EBAY_NL", "EBAY_AT", "EBAY_BE", "EBAY_IE", "EBAY_CH", "EBAY_PL"],
    "daily_limit": 4500,
    "import_vat": 0.23,  # import VAT for purchases from outside the EU (e.g. the UK, Switzerland, Norway)
    "customs_fee": 30.0,  # carrier customs-clearance fee (parcels over 150 EUR), PLN
    "fx_margin": 0.02,  # the bank / eBay converts currency at a worse rate than the NBP average
}
USAGE_PATH = storage.DATA_DIR / "stan_ebay.json"

# eBay categories (IDs shared by European marketplaces); drives are SSD and HDD - two categories
CATEGORIES = {
    "cpu": ["164"],
    "motherboard": ["1244"],
    "ram": ["170083"],
    "gpu": ["27386"],
    "drives": ["175669", "56083"],
    "psu": ["42017"],
    "case": ["42014"],
    "cooling": ["131486"],
    PCS: ["179"],  # PC Desktops & All-In-Ones
}
# European countries (without Russia and Belarus - no shipping to Poland from there)
EUROPE = {
    "AD", "AL", "AT", "BA", "BE", "BG", "CH", "CY", "CZ", "DE", "DK", "EE", "ES", "FI", "FR", "GB", "GR", "HR", "HU", "IE",
    "IS", "IT", "LI", "LT", "LU", "LV", "MC", "MD", "ME", "MK", "MT", "NL", "NO", "PL", "PT", "RO", "RS", "SE", "SI", "SK",
    "SM", "UA", "VA", "XK",
}
# EU countries (and Monaco, treated like France) - purchases from other European countries add import VAT
EU_VAT = {
    "AT", "BE", "BG", "CY", "CZ", "DE", "DK", "EE", "ES", "FI", "FR", "GR", "HR", "HU", "IE", "IT", "LT", "LU",
    "LV", "MC", "MT", "NL", "PL", "PT", "RO", "SE", "SI", "SK",
}
# up to 150 EUR eBay collects the VAT at purchase; above that the parcel goes through customs at the carrier (extra fee)
CUSTOMS_FREE_EUR = 150
# titles in English and German - the Polish exclusions from the CSV won't catch them
JUNK_WORDS = ("defekt", "defective", "for parts", "broken", "faulty", "not working", "box only", "empty box",
              "leerkarton", "nur ovp", "nur karton", "laptop", "notebook")
CONDITIONS = {"1000": NEW, "1500": NEW, "7000": DAMAGED}  # the rest (2000-6000) are used and refurbished

_token = {"value": "", "expires": 0.0}
_lock = threading.Lock()
_usage = {"day": None, "count": 0}
_rates: dict = {"day": None, "rates": {}}


class LimitReached(http_client.Blocked):
    """The daily eBay request quota is used up - pause until midnight."""


def configured() -> bool:
    return bool(settings["client_id"] and settings["client_secret"])


def feed_urls(category: str, market: str) -> list[str]:
    """API request URLs for a category. The marketplace (X-EBAY-C-MARKETPLACE-ID header) is stored after #."""
    params = {
        "sort": "newlyListed",
        "limit": "200",
        # delivery to Poland, new and used (not "for parts"), Buy It Now only (auction prices are misleadingly low)
        "filter": "deliveryCountry:PL,conditions:{NEW|USED},buyingOptions:{FIXED_PRICE|BEST_OFFER}",
    }
    return [f"{API}?{urlencode({**params, 'category_ids': cid})}#{market}" for cid in CATEGORIES.get(category, [])]


def search_url(query: str, market: str = "EBAY_DE") -> str:
    params = {"q": query, "sort": "newlyListed", "limit": "200", "filter": "deliveryCountry:PL,conditions:{NEW|USED}"}
    return f"{API}?{urlencode(params)}#{market}"


def _access_token() -> str:
    with _lock:
        if _token["value"] and time.time() < _token["expires"] - 60:
            return _token["value"]
        basic = base64.b64encode(f"{settings['client_id']}:{settings['client_secret']}".encode()).decode()
        resp = requests.post(
            TOKEN_URL,
            headers={"Authorization": f"Basic {basic}", "Content-Type": "application/x-www-form-urlencoded"},
            data="grant_type=client_credentials&scope=https%3A%2F%2Fapi.ebay.com%2Foauth%2Fapi_scope",
            timeout=30,
        )
        resp.raise_for_status()
        data = resp.json()
        _token.update(value=data["access_token"], expires=time.time() + float(data.get("expires_in", 7200)))
        return _token["value"]


def _count_request() -> None:
    """Counts today's requests - including those made before the bot was restarted (stan_ebay.json)."""
    with _lock:
        if _usage["day"] is None:
            saved = storage.read_json(USAGE_PATH, {})
            _usage.update(day=saved.get("day"), count=saved.get("count", 0))
        today = date.today().isoformat()
        if _usage["day"] != today:
            _usage.update(day=today, count=0)
        if _usage["count"] >= settings["daily_limit"]:
            midnight = datetime.combine(date.today(), datetime.min.time()).timestamp() + 24 * 3600
            raise LimitReached("api.ebay.com (dzienny limit zapytań)", midnight)
        _usage["count"] += 1
        metrics.EBAY_REQUESTS_TODAY.set(_usage["count"])
        try:
            storage.write_json(USAGE_PATH, {"day": today, "count": _usage["count"]})
        except OSError:
            pass


def pln_rate(currency: str) -> float | None:
    """NBP average exchange rate (table A), fetched once a day."""
    if currency == "PLN":
        return 1.0
    if _rates["day"] != date.today():
        resp = http_client.get("https://api.nbp.pl/api/exchangerates/tables/A/", params={"format": "json"})
        _rates.update(day=date.today(), rates={r["code"]: float(r["mid"]) for r in resp.json()[0]["rates"]})
    return _rates["rates"].get(currency)


def _money(amount: dict | None) -> tuple[float, str] | None:
    if not amount or amount.get("value") is None:
        return None
    return float(amount["value"]), amount.get("currency", "")


def fetch(url: str) -> list[Offer]:
    if not configured():
        return []
    api_url, _, market = url.partition("#")
    _count_request()
    resp = http_client.get(api_url, headers={
        "Authorization": f"Bearer {_access_token()}",
        "X-EBAY-C-MARKETPLACE-ID": market or "EBAY_DE",
        # shipping cost calculated to Poland
        "X-EBAY-C-ENDUSERCTX": "contextualLocation=country%3DPL",
    })
    return parse(resp.json())


def _fx_margin(currency: str) -> float:
    return 1.0 if currency == "PLN" else 1 + settings["fx_margin"]


def landed_price(price: tuple[float, str], ship: tuple[float, str], country: str) -> tuple[float, str] | None:
    """What you really pay in PLN: price + shipping at the NBP rate with the conversion margin, and for
    shipments from outside the EU also import VAT (and the customs fee above 150 EUR). The second element is
    the description shown in the alert."""
    price_rate, ship_rate, eur = pln_rate(price[1]), pln_rate(ship[1]), pln_rate("EUR")
    if price_rate is None or ship_rate is None:
        return None
    total = price[0] * price_rate * _fx_margin(price[1]) + ship[0] * ship_rate * _fx_margin(ship[1])
    text = f"{price[0]:.2f} {price[1]} + {ship[0]:.2f} {ship[1]} wysyłka do PL"
    if country not in EU_VAT:
        fee = settings["customs_fee"] if eur and total / eur > CUSTOMS_FREE_EUR else 0.0
        total = total * (1 + settings["import_vat"]) + fee
        text += f" + {settings['import_vat']:.0%} VAT importowy"
        if fee:
            text += f" + {fee:.0f} zł odprawa"
        text += f" (wysyłka spoza UE: {country})"
    return round(total, 2), text


def parse(data: dict) -> list[Offer]:
    offers = []
    for item in data.get("itemSummaries", []):
        location = item.get("itemLocation") or {}
        if location.get("country") not in EUROPE:
            continue
        title = item.get("title", "")
        if any(word in title.lower() for word in JUNK_WORDS):
            continue
        price = _money(item.get("price"))
        # cheapest shipping to Poland; offers without a stated cost are skipped (the real total is unknown)
        shipping = [m for m in (_money(o.get("shippingCost")) for o in item.get("shippingOptions") or []) if m]
        if not price or not shipping:
            continue
        ship = min(shipping, key=lambda m: m[0] * (pln_rate(m[1]) or float("inf")))
        landed = landed_price(price, ship, location.get("country", ""))
        if landed is None:
            continue
        created = item.get("itemCreationDate")
        seller = item.get("seller") or {}
        rating = ""
        if seller.get("feedbackPercentage"):
            rating = f"{seller['feedbackPercentage']}% pozytywnych ({seller.get('feedbackScore', 0)} ocen)"
        offers.append(Offer(
            id=item["itemId"],
            site=EBAY,
            title=title,
            url=item.get("itemWebUrl", ""),
            price=landed[0],
            created=datetime.fromisoformat(created.replace("Z", "+00:00")) if created else None,
            location=", ".join(p for p in (location.get("city"), location.get("country")) if p),
            image=(item.get("image") or {}).get("imageUrl", ""),
            condition=CONDITIONS.get(str(item.get("conditionId", "")), USED),
            original_price=landed[1],
            seller=seller.get("username", ""),
            seller_rating=rating,
        ))
    return offers
