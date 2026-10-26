"""Wspólne skróty do budowania wierszy i ofert w testach."""
from items import Search
from scrapers import Offer


def row(category: str = "gpu", required: str = "", excluded: str = "", name: str = "Test", site: str = "olx",
        **fields) -> Search:
    return Search(category=category, name=name, site=site, url="", price_min=fields.pop("price_min", None),
                  price_max=fields.pop("price_max", None), required=[w for w in required.split(",") if w],
                  excluded=[w for w in excluded.split(",") if w], **fields)


def offer(title: str, price: float = 100.0, site: str = "olx", **fields) -> Offer:
    return Offer(id=fields.pop("id", "1"), site=site, title=title, url="", price=price, **fields)
