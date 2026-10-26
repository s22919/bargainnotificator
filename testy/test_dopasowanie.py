"""Dopasowanie ofert do wierszy: słowa kluczowe, zestawy RAM, parametry z OLX."""
import unittest

from items import normalize, ram_capacity, starts_word
from testy.pomocnicze import offer, row


class SlowaKluczowe(unittest.TestCase):
    def pasuje(self, word: str, title: str) -> None:
        self.assertTrue(starts_word(word, normalize(title)), f"„{word}” powinno pasować do „{title}”")

    def nie_pasuje(self, word: str, title: str) -> None:
        self.assertFalse(starts_word(word, normalize(title)), f"„{word}” nie powinno pasować do „{title}”")

    def test_spacje_myslniki_i_sklejenia(self):
        self.pasuje("nh-d15", "Noctua NHD15")
        self.pasuje("nh-d15", "noctua nh d15 chromax")
        self.pasuje("3060", "Gigabyte RTX3060 Eagle")
        self.pasuje("16gb", "Kingston 16 GB DDR4")
        self.pasuje("ti", "RTX 3060Ti")
        self.pasuje("12700k", "i7-12700KF")

    def test_litera_na_koncu_modelu(self):
        self.nie_pasuje("x570-a", "MSI X570 Aorus Elite")
        self.pasuje("x570-a", "MSI X570-A PRO")

    def test_pojemnosc_po_x_to_zestaw(self):
        self.nie_pasuje("16gb", "Corsair 2x16GB DDR5")

    def test_krotkie_slowa_tylko_w_calosci(self):
        self.nie_pasuje("pc", "Zasilacz MSI 750W PCIe 5.0")
        self.pasuje("pc", "Komputer PC do gier")
        self.nie_pasuje("ti", "Corsair Dominator Titanium")
        self.nie_pasuje("pro", "procesor Ryzen 5 5600")
        self.nie_pasuje("ii", "Arctic Liquid Freezer III 240")
        self.pasuje("ii", "Arctic Liquid Freezer II 240")
        self.nie_pasuje("xt", "Sapphire RX 7900 XTX")
        self.pasuje("rx", "Radeon RX580 8GB")

    def test_wykrzyknik_oznacza_cale_slowo(self):
        self.pasuje("komputer!", "Komputer gamingowy RTX 3060")
        self.nie_pasuje("komputer!", "Obudowa komputerowa be quiet!")
        self.nie_pasuje("zestaw!", "Zasilacz Corsair, kable w zestawie")
        self.pasuje("zestaw!", "Zestaw Ryzen 5 5600 + B550")


class ZestawyRam(unittest.TestCase):
    def test_laczna_pojemnosc(self):
        self.assertEqual(ram_capacity(normalize("Kingston Fury 32GB (2x16GB) DDR5")), 32)
        self.assertEqual(ram_capacity(normalize("Fury Beast 64GB RAM (2 x 32GB) 5600")), 64)
        self.assertEqual(ram_capacity(normalize("Pamięć DDR4 16GB 3200MHz")), 16)

    def test_zestaw_2x32_to_nie_wiersz_32gb(self):
        kit = offer("Kingston FURY Beast RGB DDR5 64GB RAM (2 x 32GB) 5600 CL36")
        self.assertFalse(row("ram", "fury,ddr5,32gb", name="Fury Beast DDR5 32GB").describes(kit))
        self.assertTrue(row("ram", "fury,ddr5,64gb", name="Fury Beast DDR5 64GB").describes(kit))

    def test_zestaw_bez_lacznej_pojemnosci_w_tytule(self):
        self.assertTrue(row("ram", "vengeance,ddr5,32gb", name="Vengeance DDR5 32GB")
                        .describes(offer("Corsair Vengeance 2x16GB DDR5 6000")))

    def test_skrot_g_to_gb(self):
        card16 = row("gpu", "5060,ti,16gb", name="RTX 5060 Ti 16GB")
        card8 = row("gpu", "5060,ti", "16gb", name="RTX 5060 Ti 8GB")
        title = offer("GigaByte GeForce RTX 5060 Ti Gaming OC 16G")
        self.assertTrue(card16.describes(title))
        self.assertFalse(card8.describes(title))

    def test_parametry_olx(self):
        ram = row("ram", "fury,ddr4,16gb", name="Fury Beast DDR4 16GB")
        self.assertFalse(ram.describes(offer("Kingston Fury DDR4 16GB", params={"form_memory": "so_dimm"})))
        self.assertFalse(ram.describes(offer("Kingston Fury DDR4 16GB", params={"typeofmemory": "ddr5"})))
        self.assertFalse(ram.describes(offer("Kingston Fury DDR4 16GB", params={"totalcapacity": "24gb-32gb"})))
        self.assertTrue(ram.describes(offer("Kingston Fury DDR4 16GB", params={"totalcapacity": "12gb-16gb"})))


class KartyIDyski(unittest.TestCase):
    def test_pamiec_karty_z_parametru_gdy_brak_w_tytule(self):
        card = row("gpu", "3060", "ti,8gb", name="RTX 3060 12GB")
        self.assertFalse(card.describes(offer("MSI RTX 3060 Ventus", params={"graphicscardmemory": "6gb-8gb"})))
        self.assertTrue(card.describes(offer("MSI RTX 3060 Ventus", params={"graphicscardmemory": "10gb-12gb"})))
        # tytuł ma pierwszeństwo przed parametrem
        self.assertTrue(card.describes(offer("MSI RTX 3060 12GB", params={"graphicscardmemory": "6gb-8gb"})))

    def test_dysk_zewnetrzny_i_zly_rodzaj(self):
        ssd = row("dyski", "870,evo,1tb", name="Samsung 870 EVO 1TB")
        self.assertFalse(ssd.describes(offer("Samsung 870 EVO 1TB", params={"disktype_components_and_parts": "external-ssd"})))
        self.assertFalse(ssd.describes(offer("Samsung 870 EVO 1TB", params={"disktype_components_and_parts": "hdd"})))
        self.assertTrue(ssd.describes(offer("Samsung 870 EVO 1TB", params={"diskcapacity_components_and_parts": "1tb-and-more"})))


class Progi(unittest.TestCase):
    def test_tylko_taniej_niz_nowy(self):
        card = row("gpu", "3060", price_min=300, price_max=1500, new_price=1500)
        self.assertTrue(card.matches(offer("RTX 3060", 1499)))
        self.assertFalse(card.matches(offer("RTX 3060", 1500)))
        self.assertFalse(card.matches(offer("RTX 3060", 200)))  # pudełko albo fałszywa cena

    def test_wiersz_bez_cen_tylko_sie_uczy(self):
        self.assertFalse(row("gpu", "5070", learning_only=True).matches(offer("RTX 5070", 100)))

    def test_uszkodzone_odrzucone(self):
        self.assertFalse(row("gpu", "3060").matches(offer("RTX 3060", 500, condition="damaged")))


if __name__ == "__main__":
    unittest.main()
