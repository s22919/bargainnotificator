"""Czytanie list ofert OLX i Allegro Lokalnie (na małych, zmyślonych stronach w tym samym formacie)."""
import json
import unittest

from scrapers import _parse_allegro, _parse_olx

OLX_AD = {
    "id": 123, "title": "RTX 3060 12GB", "url": "https://www.olx.pl/d/oferta/rtx-3060.html",
    "price": {"regularPrice": {"value": 950, "negotiable": True}},
    "createdTime": "2026-10-26T12:00:00+01:00", "location": {"cityName": "Poznań"}, "photos": ["https://img/1.jpg"],
    "params": [{"key": "state", "normalizedValue": "used"}, {"key": "graphicscardmemory", "normalizedValue": "10gb-12gb"},
               {"key": "sim_options", "normalizedValue": ["a", "b"]}],
    "description": "Karta sprawna<br />Procesor: brak &amp; inne<p>Ostatnia linia</p>",
    "user": {"id": 77, "created": "2026-10-20T10:00:00+02:00"}, "isBusiness": False,
    "delivery": {"rock": {"active": True}}, "payAndShip": {"deliveryPrice": {"baseAmount": {"cents": 999}}},
}

ALLEGRO_PAGE = """
<html><body>
<a class="mlc-card mlc-itembox" data-card-analytics-click="abc-1" href="/oferta/rx-6600">
  <h3 class="mlc-itembox__title">RX 6600 Sapphire</h3>
  <div class="ml-negotiation-etiquette"><span>do negocjacji</span></div>
  <span class="mlc-itembox__offer-type mlc-itembox__offer-type--bidding">Licytacja</span>
  <div class="mlc-itembox__price"><span class="ml-offer-price">
    <span class="ml-offer-price__dollars">1 500</span><span class="ml-offer-price__cents">50</span></span></div>
  <div class="mlc-itembox__location">Kraków</div>
</a>
<a class="mlc-card mlc-itembox" data-card-analytics-click="abc-2" href="/oferta/rtx-3070">
  <h3 class="mlc-itembox__title">RTX 3070</h3>
  <span class="mlc-itembox__offer-type mlc-itembox__offer-type--buy_now">Kup teraz</span>
  <div class="mlc-itembox__price"><span class="ml-offer-price"><span class="ml-offer-price__dollars">1 200</span></span></div>
</a>
<script type="application/ld+json">{"@type": "ItemList", "itemListElement": [
  {"item": {"url": "https://allegrolokalnie.pl/oferta/rx-6600", "itemCondition": "https://schema.org/UsedCondition"}},
  {"item": {"url": "https://allegrolokalnie.pl/oferta/rtx-3070", "itemCondition": "https://schema.org/DamagedCondition"}}
]}</script>
</body></html>
"""


class Olx(unittest.TestCase):
    def test_dane_ogloszenia(self):
        state = {"listing": {"listing": {"ads": [OLX_AD]}}}
        page = "<script>window.__PRERENDERED_STATE__= " + json.dumps(json.dumps(state)) + ";</script>"
        ad = _parse_olx(page)[0]
        self.assertEqual((ad.id, ad.price, ad.condition, ad.location), ("123", 950, "used", "Poznań"))
        self.assertEqual([line.strip() for line in ad.description.splitlines() if line.strip()],
                         ["Karta sprawna", "Procesor: brak & inne", "Ostatnia linia"])
        self.assertEqual((ad.seller, ad.seller_since.year, ad.business, ad.negotiable), ("77", 2026, False, True))
        self.assertEqual((ad.delivery, ad.delivery_price), (True, 9.99))
        self.assertEqual(ad.params, {"state": "used", "graphicscardmemory": "10gb-12gb", "sim_options": "a,b"})

    def test_brak_danych_na_stronie(self):
        with self.assertRaises(ValueError):
            _parse_olx("<html>nic</html>")


class AllegroLokalnie(unittest.TestCase):
    def test_karty_ofert(self):
        first, second = _parse_allegro(ALLEGRO_PAGE)
        self.assertEqual((first.id, first.price, first.condition, first.location), ("abc-1", 1500.5, "used", "Kraków"))
        self.assertTrue(first.auction and first.negotiable)
        self.assertEqual((second.price, second.condition, second.auction, second.negotiable), (1200, "damaged", False, False))


if __name__ == "__main__":
    unittest.main()
