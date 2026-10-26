"""Wycena gotowych komputerów - przypadki, które wcześniej dawały fałszywe alarmy."""
import unittest

from bundles import find_pc, near_ok, pc_parts, spec_lines
from testy.pomocnicze import offer, row

COMMON = "kupie,zamienie,komputer!,zestaw!,pc,laptop"
ROWS = [
    row("gpu", "2080,ti", COMMON, name="RTX 2080 Ti", estimated_price=1500),
    row("gpu", "7800,xt", COMMON, name="RX 7800 XT", estimated_price=2100),
    row("gpu", "3060", "ti,8gb," + COMMON, name="RTX 3060 12GB", estimated_price=900),
    row("procesor", "11400f", COMMON + ",ryzen,amd", name="Intel Core i5-11400F", estimated_price=350),
    row("procesor", "ryzen,5600", "5600x,5600g," + COMMON, name="AMD Ryzen 5 5600", estimated_price=400),
    row("obudowa", "h510", COMMON, name="NZXT H510", estimated_price=200),
    row("obudowa", "pop,silent", COMMON, name="Fractal Design Pop Silent", estimated_price=250),
    row("ram", "fury,ddr4,16gb", COMMON, name="Kingston Fury Beast DDR4 16GB 3200", estimated_price=250),
    row("dyski", "870,evo,2tb", COMMON, name="Samsung 870 EVO 2TB", estimated_price=600),
    row("dyski", "barracuda,2tb", COMMON, name="Seagate Barracuda 2TB (HDD)", estimated_price=200),
]
PARTS = pc_parts(ROWS)


def names(bundle) -> set[str]:
    return {part.name for part in bundle.parts} if bundle else set()


class Komputery(unittest.TestCase):
    def test_czesci_z_opowiesci_w_opisie_sie_nie_licza(self):
        pc = offer("Pc Wi-Fi Intel i5 7400, RX580 8GB XFX, G.SKILL 16GB RAM 3200", 990, description=(
            "• Płyta główna: MSI H270 PC MATE\n• RAM: G.Skill 16GB DDR4\n"
            "Sprzedaję, bo kupiłem komputer mocniejszy bo i5 11400F, H510 i RTX2080Ti 11GB (wszystko na gwarancji)"))
        self.assertIsNone(find_pc(pc, PARTS))

    def test_procesor_i_karta_nie_mieszaja_sie(self):
        pc = offer("Komputer Gamingowy Ryzen 7 7800 X3D/RX 9070 XT/32GB", 6000)
        self.assertNotIn("RX 7800 XT", names(find_pc(pc, PARTS)))
        # numer karty bez serii to nie karta: „i5-6600K” to nie RX 6600
        parts = pc_parts([row("gpu", "6600", "xt," + COMMON, name="RX 6600", estimated_price=800)])
        self.assertEqual(names(find_pc(offer("Komputer i5-6600K, 16GB RAM, GTX 1060", 900), parts)), set())
        self.assertIn("RX 6600", names(find_pc(offer("Komputer Ryzen 5 5600 + Radeon RX6600 8GB", 1500),
                                               parts + PARTS)))

    def test_slowa_rozrzucone_po_opisie_to_nie_czesc(self):
        part = next(p for s, p in PARTS if s.name == "Fractal Design Pop Silent")
        self.assertFalse(near_ok(part, "dobra wydajnosc w wielu popularnych grach. chlodzenie: silentiumpc fera 5"))
        self.assertTrue(near_ok(part, "obudowa: fractal design pop silent"))

    def test_dysk_ogolny_wymaga_typu_obok_pojemnosci(self):
        pc = offer("Komputer i5 11400f + rtx 3060 + ssd 256 gb + hdd 2TB + 16gb ram ddr4", 2200)
        found = names(find_pc(pc, PARTS))
        self.assertNotIn("SSD 2TB (dowolny)", found)
        self.assertIn("HDD 2TB (dowolny)", found)

    def test_pojemnosc_ram_nie_wyklucza_karty(self):
        variants = PARTS + pc_parts([row("gpu", "3060,8gb", "ti," + COMMON, name="RTX 3060 8GB", estimated_price=800)])
        pc = offer("Komputer RTX 3060 12GB, Ryzen 5 5600, 8GB RAM", 1500)
        found = names(find_pc(pc, variants))
        self.assertIn("RTX 3060 12GB", found)
        self.assertNotIn("RTX 3060 8GB", found)

    def test_linie_specyfikacji_z_opisu(self):
        pc = offer("Komputer gamingowy do gier", 1500, description="Procesor: AMD Ryzen 5 5600\nKarta graficzna: RTX 3060 12GB\n"
                                                                  "Bardzo dobry stan, polecam do gier i nauki.")
        self.assertEqual(names(find_pc(pc, PARTS)), {"AMD Ryzen 5 5600", "RTX 3060 12GB"})
        self.assertEqual(spec_lines("Procesor: Ryzen 5 5600\n" + "Bardzo długie zdanie " * 10), ["procesor: ryzen 5 5600"])

    def test_parametry_olx_przecza_czesci(self):
        pc = offer("Komputer Ryzen 5 5600 RTX 3060", 1500, params={"processorseries_desktops": "intel-core-i5"})
        self.assertNotIn("AMD Ryzen 5 5600", names(find_pc(pc, PARTS)))
        pc = offer("Komputer Ryzen 5 5600, Fury 16GB DDR4", 1500, params={"graphicscard_desktops": "integrated",
                                                                            "ramtype_desktops": "ddr3"})
        self.assertIsNone(find_pc(pc, PARTS))


if __name__ == "__main__":
    unittest.main()
