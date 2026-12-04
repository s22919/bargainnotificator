"""Matching offers to rows: keywords, RAM kits, OLX attributes."""
import unittest

from items import normalize, ram_capacity, starts_word
from tests.helpers import offer, row


class Keywords(unittest.TestCase):
    def assert_matches(self, word: str, title: str) -> None:
        self.assertTrue(starts_word(word, normalize(title)), f'"{word}" should match "{title}"')

    def assert_no_match(self, word: str, title: str) -> None:
        self.assertFalse(starts_word(word, normalize(title)), f'"{word}" should not match "{title}"')

    def test_spaces_hyphens_and_glued_parts(self):
        self.assert_matches("nh-d15", "Noctua NHD15")
        self.assert_matches("nh-d15", "noctua nh d15 chromax")
        self.assert_matches("3060", "Gigabyte RTX3060 Eagle")
        self.assert_matches("16gb", "Kingston 16 GB DDR4")
        self.assert_matches("ti", "RTX 3060Ti")
        self.assert_matches("12700k", "i7-12700KF")

    def test_letter_at_end_of_model(self):
        self.assert_no_match("x570-a", "MSI X570 Aorus Elite")
        self.assert_matches("x570-a", "MSI X570-A PRO")

    def test_capacity_after_x_is_a_kit(self):
        self.assert_no_match("16gb", "Corsair 2x16GB DDR5")

    def test_short_words_only_whole(self):
        self.assert_no_match("pc", "Zasilacz MSI 750W PCIe 5.0")
        self.assert_matches("pc", "Komputer PC do gier")
        self.assert_no_match("ti", "Corsair Dominator Titanium")
        self.assert_no_match("pro", "procesor Ryzen 5 5600")
        self.assert_no_match("ii", "Arctic Liquid Freezer III 240")
        self.assert_matches("ii", "Arctic Liquid Freezer II 240")
        self.assert_no_match("xt", "Sapphire RX 7900 XTX")
        self.assert_matches("rx", "Radeon RX580 8GB")

    def test_exclamation_mark_means_whole_word(self):
        self.assert_matches("komputer!", "Komputer gamingowy RTX 3060")
        self.assert_no_match("komputer!", "Obudowa komputerowa be quiet!")
        self.assert_no_match("zestaw!", "Zasilacz Corsair, kable w zestawie")
        self.assert_matches("zestaw!", "Zestaw Ryzen 5 5600 + B550")


class RamKits(unittest.TestCase):
    def test_total_capacity(self):
        self.assertEqual(ram_capacity(normalize("Kingston Fury 32GB (2x16GB) DDR5")), 32)
        self.assertEqual(ram_capacity(normalize("Fury Beast 64GB RAM (2 x 32GB) 5600")), 64)
        self.assertEqual(ram_capacity(normalize("Pamięć DDR4 16GB 3200MHz")), 16)

    def test_2x32_kit_is_not_a_32gb_row(self):
        kit = offer("Kingston FURY Beast RGB DDR5 64GB RAM (2 x 32GB) 5600 CL36")
        self.assertFalse(row("ram", "fury,ddr5,32gb", name="Fury Beast DDR5 32GB").describes(kit))
        self.assertTrue(row("ram", "fury,ddr5,64gb", name="Fury Beast DDR5 64GB").describes(kit))

    def test_kit_without_total_capacity_in_title(self):
        self.assertTrue(row("ram", "vengeance,ddr5,32gb", name="Vengeance DDR5 32GB")
                        .describes(offer("Corsair Vengeance 2x16GB DDR5 6000")))

    def test_g_shorthand_means_gb(self):
        card16 = row("gpu", "5060,ti,16gb", name="RTX 5060 Ti 16GB")
        card8 = row("gpu", "5060,ti", "16gb", name="RTX 5060 Ti 8GB")
        title = offer("GigaByte GeForce RTX 5060 Ti Gaming OC 16G")
        self.assertTrue(card16.describes(title))
        self.assertFalse(card8.describes(title))

    def test_olx_attributes(self):
        ram = row("ram", "fury,ddr4,16gb", name="Fury Beast DDR4 16GB")
        self.assertFalse(ram.describes(offer("Kingston Fury DDR4 16GB", params={"form_memory": "so_dimm"})))
        self.assertFalse(ram.describes(offer("Kingston Fury DDR4 16GB", params={"typeofmemory": "ddr5"})))
        self.assertFalse(ram.describes(offer("Kingston Fury DDR4 16GB", params={"totalcapacity": "24gb-32gb"})))
        self.assertTrue(ram.describes(offer("Kingston Fury DDR4 16GB", params={"totalcapacity": "12gb-16gb"})))


class GpusAndDrives(unittest.TestCase):
    def test_gpu_memory_from_attribute_when_missing_in_title(self):
        card = row("gpu", "3060", "ti,8gb", name="RTX 3060 12GB")
        self.assertFalse(card.describes(offer("MSI RTX 3060 Ventus", params={"graphicscardmemory": "6gb-8gb"})))
        self.assertTrue(card.describes(offer("MSI RTX 3060 Ventus", params={"graphicscardmemory": "10gb-12gb"})))
        # the title takes precedence over the attribute
        self.assertTrue(card.describes(offer("MSI RTX 3060 12GB", params={"graphicscardmemory": "6gb-8gb"})))

    def test_external_drive_and_wrong_kind(self):
        ssd = row("drives", "870,evo,1tb", name="Samsung 870 EVO 1TB")
        self.assertFalse(ssd.describes(offer("Samsung 870 EVO 1TB", params={"disktype_components_and_parts": "external-ssd"})))
        self.assertFalse(ssd.describes(offer("Samsung 870 EVO 1TB", params={"disktype_components_and_parts": "hdd"})))
        self.assertTrue(ssd.describes(offer("Samsung 870 EVO 1TB", params={"diskcapacity_components_and_parts": "1tb-and-more"})))


class PriceBand(unittest.TestCase):
    def test_only_cheaper_than_new(self):
        card = row("gpu", "3060", price_min=300, price_max=1500, new_price=1500)
        self.assertTrue(card.matches(offer("RTX 3060", 1499)))
        self.assertFalse(card.matches(offer("RTX 3060", 1500)))
        self.assertFalse(card.matches(offer("RTX 3060", 200)))  # empty box or fake price

    def test_row_without_prices_only_learns(self):
        self.assertFalse(row("gpu", "5070", learning_only=True).matches(offer("RTX 5070", 100)))

    def test_damaged_rejected(self):
        self.assertFalse(row("gpu", "3060").matches(offer("RTX 3060", 500, condition="damaged")))


if __name__ == "__main__":
    unittest.main()
