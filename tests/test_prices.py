"""Prices learned from offers, alert thresholds and the cost of buying on eBay."""
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import ebay
import prices
from tests.helpers import offer, row

NOW = datetime(2026, 10, 26, 12, 0)


def clear_history() -> None:
    prices._rows.clear()
    prices._groups.clear()
    prices._known.clear()


def add(search, price: float, days_ago: float = 0, condition: str = "used", number: list = [0]) -> None:
    number[0] += 1
    entry = {"kategoria": search.category, "wiersz": search.name, "grupa": prices.group_key(search), "serwis": "olx",
             "id": str(number[0]), "sprzedawca": str(number[0]), "tytul": "", "stan": condition}
    prices._remember(entry, NOW - timedelta(days=days_ago), price)


class Thresholds(unittest.TestCase):
    def setUp(self):
        prices.settings.update(min_share=0.25, margin=0.30)

    def test_new_price_is_the_threshold(self):
        self.assertEqual(prices.price_rules(1000, 1500, 10), (250, 1500, 1500, ""))

    def test_new_over_3x_used_is_not_a_threshold(self):
        price_min, price_max, new, note = prices.price_rules(500, 1600, 10)
        self.assertIsNone(new)
        self.assertEqual(price_max, 350)  # 70% of the typical used price
        self.assertIn("ponad", note)

    def test_new_cheaper_than_used_is_suspicious(self):
        price_min, price_max, new, note = prices.price_rules(1640, 530, 8)
        self.assertIsNone(new)
        self.assertEqual(price_max, 1150)
        self.assertIn("niższa", note)
        # with few listings the typical price is uncertain - the shop price stays the threshold
        self.assertEqual(prices.price_rules(1640, 530, 2)[2], 530)
        self.assertEqual(prices.price_rules(1000, 850, 3)[2], 850)
        # but a price over 40% below used with 3 listings is an error (RTX 5080 "new" for 2899 PLN)
        self.assertIsNone(prices.price_rules(6500, 2899, 3)[2])


class Learning(unittest.TestCase):
    def setUp(self):
        clear_history()

    def tearDown(self):
        clear_history()

    def test_no_history_uses_file_price(self):
        card = row("gpu", "3060", name="RTX 3060 12GB", estimated_price=1400)
        self.assertEqual(prices.estimate(card, NOW), (1400, "z pliku kategorii", 0))

    def test_offers_shift_file_price(self):
        card = row("gpu", "3060", name="RTX 3060 12GB", estimated_price=1400)
        for _ in range(10):
            add(card, 1000)
        value, info, count = prices.estimate(card, NOW)
        self.assertAlmostEqual(value, (10 * 1000 + 5 * 1400) / 15)
        self.assertEqual(count, 10)
        self.assertIn("z 10 ofert", info)

    def test_older_offers_weigh_less_and_outliers_drop(self):
        card = row("gpu", "3060", name="RTX 3060 12GB")
        for price in (900, 950, 1000, 1050, 100, 9000):
            add(card, price)
        for _ in range(3):
            add(card, 2000, days_ago=200)  # older than 90 days - not counted
        self.assertEqual(prices.estimate(card, NOW)[0], 950)

    def test_new_items_from_shops_dont_count_as_used(self):
        card = row("gpu", "3060", name="RTX 3060 12GB", estimated_price=1000)
        for _ in range(5):
            add(card, 1600, condition="new")
        self.assertEqual(prices.estimate(card, NOW)[0], 1000)

    def test_group_helps_row_without_offers(self):
        fury = row("ram", "fury,ddr4,16gb", name="Kingston Fury Beast DDR4 16GB 3200", estimated_price=500)
        other = row("ram", "vengeance,ddr4,16gb", name="Corsair Vengeance DDR4 16GB 3200")
        for _ in range(5):
            add(other, 300)
        value, info, count = prices.estimate(fury, NOW)
        self.assertAlmostEqual(value, (5 * 300 + 5 * 500) / 10)
        self.assertEqual(count, 0)

    def test_record_skips_repeats_and_extreme_prices(self):
        card = row("gpu", "3060", name="RTX 3060 12GB", estimated_price=1000)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(prices, "HISTORY_PATH", Path(tmp) / "historia.csv"):
            self.assertTrue(prices.record(card, offer("RTX 3060", 1000, id="a", seller="s1"), NOW))
            self.assertFalse(prices.record(card, offer("RTX 3060", 1000, id="a", seller="s1"), NOW))  # same offer
            self.assertFalse(prices.record(card, offer("RTX 3060", 1000, id="b", seller="s1"), NOW))  # seller series
            self.assertFalse(prices.record(card, offer("RTX 3060", 100, id="c", seller="s2"), NOW))  # empty box
            self.assertFalse(prices.record(card, offer("RTX 3060", 900, id="d", condition="damaged"), NOW))
            self.assertEqual(len((Path(tmp) / "historia.csv").read_text(encoding="utf-8-sig").splitlines()), 2)

    def test_history_with_old_category_names_still_counts(self):
        cpu = row("cpu", "ryzen,5600", name="AMD Ryzen 5 5600", estimated_price=400)
        entry = {"kategoria": "procesor", "wiersz": cpu.name, "grupa": "", "serwis": "olx", "id": "x",
                 "sprzedawca": "x", "tytul": "", "stan": "used"}
        prices._remember(entry, NOW, 300)
        self.assertEqual(prices.estimate(cpu, NOW)[2], 1)


class EbayCost(unittest.TestCase):
    def setUp(self):
        rates = {"PLN": 1.0, "GBP": 5.0, "EUR": 4.3}
        self.patch = mock.patch.object(ebay, "pln_rate", side_effect=rates.get)
        self.patch.start()
        ebay.settings.update(import_vat=0.23, customs_fee=30.0, fx_margin=0.02)

    def tearDown(self):
        self.patch.stop()

    def test_from_eu_without_vat(self):
        total, text = ebay.landed_price((100.0, "GBP"), (10.0, "GBP"), "DE")
        self.assertAlmostEqual(total, 110 * 5 * 1.02)
        self.assertNotIn("VAT", text)

    def test_outside_eu_import_vat(self):
        total, text = ebay.landed_price((100.0, "GBP"), (10.0, "GBP"), "GB")
        self.assertAlmostEqual(total, round(110 * 5 * 1.02 * 1.23, 2))
        self.assertIn("23% VAT", text)

    def test_expensive_outside_eu_with_customs_fee(self):
        total, text = ebay.landed_price((300.0, "GBP"), (10.0, "GBP"), "GB")
        self.assertAlmostEqual(total, round(310 * 5 * 1.02 * 1.23 + 30, 2))
        self.assertIn("odprawa", text)


if __name__ == "__main__":
    unittest.main()
