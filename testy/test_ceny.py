"""Ceny uczące się z ofert, progi i koszt zakupu na eBay."""
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import ceny
import ebay
from testy.pomocnicze import offer, row

NOW = datetime(2026, 10, 26, 12, 0)


def clear_history() -> None:
    ceny._rows.clear()
    ceny._groups.clear()
    ceny._known.clear()


def add(search, price: float, days_ago: float = 0, condition: str = "used", number: list = [0]) -> None:
    number[0] += 1
    entry = {"kategoria": search.category, "wiersz": search.name, "grupa": ceny.group_key(search), "serwis": "olx",
             "id": str(number[0]), "sprzedawca": str(number[0]), "tytul": "", "stan": condition}
    ceny._remember(entry, NOW - timedelta(days=days_ago), price)


class Progi(unittest.TestCase):
    def setUp(self):
        ceny.settings.update(min_share=0.25, margin=0.30)

    def test_cena_nowego_jest_progiem(self):
        self.assertEqual(ceny.price_rules(1000, 1500, 10), (250, 1500, 1500, ""))

    def test_nowy_ponad_3x_drozszy_nie_jest_progiem(self):
        price_min, price_max, new, note = ceny.price_rules(500, 1600, 10)
        self.assertIsNone(new)
        self.assertEqual(price_max, 350)  # 70% typowej używanej
        self.assertIn("ponad", note)

    def test_nowy_tanszy_od_uzywanego_jest_podejrzany(self):
        price_min, price_max, new, note = ceny.price_rules(1640, 530, 8)
        self.assertIsNone(new)
        self.assertEqual(price_max, 1150)
        self.assertIn("niższa", note)
        # przy kilku ogłoszeniach typowa cena jest niepewna - cena sklepu zostaje progiem
        self.assertEqual(ceny.price_rules(1640, 530, 2)[2], 530)
        self.assertEqual(ceny.price_rules(1000, 850, 3)[2], 850)
        # ale cena ponad 40% niższa od używanej przy 3 ogłoszeniach to błąd (RTX 5080 „nowa” za 2899 zł)
        self.assertIsNone(ceny.price_rules(6500, 2899, 3)[2])


class UczenieSie(unittest.TestCase):
    def setUp(self):
        clear_history()

    def tearDown(self):
        clear_history()

    def test_bez_historii_cena_z_pliku(self):
        card = row("gpu", "3060", name="RTX 3060 12GB", estimated_price=1400)
        self.assertEqual(ceny.estimate(card, NOW), (1400, "z pliku kategorii", 0))

    def test_oferty_przesuwaja_cene_z_pliku(self):
        card = row("gpu", "3060", name="RTX 3060 12GB", estimated_price=1400)
        for _ in range(10):
            add(card, 1000)
        value, info, count = ceny.estimate(card, NOW)
        self.assertAlmostEqual(value, (10 * 1000 + 5 * 1400) / 15)
        self.assertEqual(count, 10)
        self.assertIn("z 10 ofert", info)

    def test_starsze_oferty_waza_mniej_a_skrajne_odpadaja(self):
        card = row("gpu", "3060", name="RTX 3060 12GB")
        for price in (900, 950, 1000, 1050, 100, 9000):
            add(card, price)
        for _ in range(3):
            add(card, 2000, days_ago=200)  # starsze niż 90 dni - nie liczą się
        self.assertEqual(ceny.estimate(card, NOW)[0], 950)

    def test_nowe_ze_sklepow_nie_licza_sie_do_uzywanych(self):
        card = row("gpu", "3060", name="RTX 3060 12GB", estimated_price=1000)
        for _ in range(5):
            add(card, 1600, condition="new")
        self.assertEqual(ceny.estimate(card, NOW)[0], 1000)

    def test_grupa_pomaga_wierszowi_bez_ofert(self):
        fury = row("ram", "fury,ddr4,16gb", name="Kingston Fury Beast DDR4 16GB 3200", estimated_price=500)
        other = row("ram", "vengeance,ddr4,16gb", name="Corsair Vengeance DDR4 16GB 3200")
        for _ in range(5):
            add(other, 300)
        value, info, count = ceny.estimate(fury, NOW)
        self.assertAlmostEqual(value, (5 * 300 + 5 * 500) / 10)
        self.assertEqual(count, 0)

    def test_zapis_pomija_powtorki_i_skrajne_ceny(self):
        card = row("gpu", "3060", name="RTX 3060 12GB", estimated_price=1000)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(ceny, "HISTORY_PATH", Path(tmp) / "historia.csv"):
            self.assertTrue(ceny.record(card, offer("RTX 3060", 1000, id="a", seller="s1"), NOW))
            self.assertFalse(ceny.record(card, offer("RTX 3060", 1000, id="a", seller="s1"), NOW))  # ta sama oferta
            self.assertFalse(ceny.record(card, offer("RTX 3060", 1000, id="b", seller="s1"), NOW))  # seria sprzedawcy
            self.assertFalse(ceny.record(card, offer("RTX 3060", 100, id="c", seller="s2"), NOW))  # pudełko
            self.assertFalse(ceny.record(card, offer("RTX 3060", 900, id="d", condition="damaged"), NOW))
            self.assertEqual(len((Path(tmp) / "historia.csv").read_text(encoding="utf-8-sig").splitlines()), 2)


class EbayKoszt(unittest.TestCase):
    def setUp(self):
        rates = {"PLN": 1.0, "GBP": 5.0, "EUR": 4.3}
        self.patch = mock.patch.object(ebay, "pln_rate", side_effect=rates.get)
        self.patch.start()
        ebay.settings.update(import_vat=0.23, customs_fee=30.0, fx_margin=0.02)

    def tearDown(self):
        self.patch.stop()

    def test_z_unii_bez_vat(self):
        total, text = ebay.landed_price((100.0, "GBP"), (10.0, "GBP"), "DE")
        self.assertAlmostEqual(total, 110 * 5 * 1.02)
        self.assertNotIn("VAT", text)

    def test_spoza_unii_vat_importowy(self):
        total, text = ebay.landed_price((100.0, "GBP"), (10.0, "GBP"), "GB")
        self.assertAlmostEqual(total, round(110 * 5 * 1.02 * 1.23, 2))
        self.assertIn("23% VAT", text)

    def test_drogie_spoza_unii_z_oplata_za_odprawe(self):
        total, text = ebay.landed_price((300.0, "GBP"), (10.0, "GBP"), "GB")
        self.assertAlmostEqual(total, round(310 * 5 * 1.02 * 1.23 + 30, 2))
        self.assertIn("odprawa", text)


if __name__ == "__main__":
    unittest.main()
