# Instanotificator

Co jakiś czas sprawdza nowe oferty na **OLX**, **Allegro Lokalnie** i (opcjonalnie) **eBay** z całej Europy z dostawą do Polski. Jeśli pojawi się oferta tańsza niż nowa sztuka w sklepie (albo, dla modeli wycofanych, w Twoich widełkach cenowych), wysyła powiadomienie na Discorda z oznaczeniem **@everyone** i linkiem do oferty. Powiadomienie pokazuje dużą czcionką, o ile taniej wystawiono przedmiot, a Ty sam oceniasz, czy warto go kupić.

Potrzebny jest Python 3.10 lub nowszy (Windows).

## Pierwsze uruchomienie

1. Pobierz repozytorium (`git clone` albo **Code → Download ZIP**).
2. Uruchom `start.bat`. Za pierwszym razem utworzy plik `config.ini` i otworzy go w Notatniku.
3. W `config.ini` wpisz:
   - `webhook_url`: na swoim serwerze Discord wejdź w **Ustawienia kanału → Integracje → Webhooki → Nowy webhook → Kopiuj URL webhooka**.
   - żeby @everyone faktycznie powiadamiało, webhook musi mieć na kanale uprawnienie **„Wspominanie @everyone, @here i wszystkich ról”** (**Ustawienia kanału → Uprawnienia**). Bez niego na Discordzie pojawi się tylko zwykły tekst „@everyone”.
4. Uzupełnij pliki w folderze `kategorie/`.
5. Uruchom `start.bat` jeszcze raz. Program działa, dopóki nie zamkniesz okna (albo nie naciśniesz Ctrl+C).

`config.ini` nie trafia do repozytorium, bo zawiera link do Twojego webhooka. Każdy wpisuje tam własne dane.


## Kategorie

Każda kategoria to osobny plik w folderze `kategorie/`:

`procesor.csv`, `plytaglowna.csv`, `ram.csv`, `gpu.csv`, `dyski.csv`, `zasilacze.csv`, `obudowa.csv`, `chlodzenie.csv`

W każdym pliku jest 120 popularnych przedmiotów (każda pojemność RAM-u i dysku to osobny przedmiot). W `gpu.csv` jest 20 modeli kart (podkategorie, np. „RTX 2080 Ti”), a każdy w 6 wersjach od różnych producentów.
**Wszystkie przedmioty są domyślnie włączone** (`aktywny = tak`), więc nic nie trzeba konfigurować. Przedmiot, o którym nie chcesz powiadomień, wyłączysz wpisując `nie`.

### Jak działa sprawdzanie

Kategorie są sprawdzane po kolei: **gotowe komputery** → gpu → procesor → ram → płyty główne → dyski → zasilacze → obudowy → chłodzenie, a potem od początku. Kolejna kategoria co 30 sekund (`co_ile_sekund_kolejna_kategoria`), więc cały obieg trwa około 4,5 minuty.

Dla każdej kategorii program pobiera **jedną stronę najnowszych ogłoszeń z całej kategorii** serwisu (np. OLX → Karty graficzne) i sam sprawdza, do których przedmiotów pasuje każde ogłoszenie. Dzięki temu na kategorię idą tylko 2 zapytania (OLX i Allegro Lokalnie), niezależnie od liczby przedmiotów. Dyski nie mają osobnej kategorii na Allegro Lokalnie, więc tam brane są wszystkie podzespoły.

Wiersz z **linkiem** w kolumnie `szukaj` jest pobierany osobno, tym linkiem.

Pomijane są oferty w stanie **uszkodzonym** (oba serwisy podają stan: nowy, używany, uszkodzony) oraz tytuły ze słowami typu „nie działa”, „nie reaguje”, „niesprawny”, „samo pudełko” (dopisane do `wykluczone_slowa` każdego wiersza).

Na OLX pomijane są ogłoszenia dodane ponad 2 godziny temu (`olx_max_wiek_oferty_minut`), np. odświeżone i promowane stare oferty. Allegro Lokalnie nie podaje daty dodania, ale tam powiadomienie dotyczy tylko ofert, których program wcześniej nie widział.

Nowa kategoria to po prostu nowy plik `.csv` z tymi samymi nagłówkami.
Separator to średnik `;`. Pliki można edytować w Excelu i zapisać jako „CSV UTF-8” albo zwykły „CSV”.
Zmiany są wczytywane przy każdym sprawdzeniu, więc nie trzeba restartować programu.

| kolumna | opis |
|---|---|
| `aktywny` | `tak` / `nie`: pozwala wyłączyć wiersz bez usuwania |
| `podkategoria` | tylko `gpu.csv`: model karty, np. „RTX 3060”. Widoczna w powiadomieniu |
| `nazwa` | Twoja nazwa, widoczna w powiadomieniu |
| `serwis` | `olx`, `allegro`, `ebay` albo `oba` (= wszystkie serwisy; eBay tylko z kluczami w `config.ini`). Wypełniasz tylko wtedy, gdy w `szukaj` jest fraza. Przy linku serwis rozpoznawany jest sam (OLX, Allegro Lokalnie) |
| `szukaj` | fraza (np. `rtx 3060`) **albo** link do wyszukiwania z OLX/Allegro Lokalnie. Fraza jest szukana tylko w odpowiedniej kategorii serwisu (np. OLX → Podzespoły → Procesory), więc w wynikach nie ma laptopów i zestawów. Sortowanie od najnowszych program dodaje sam |
| `cena_min`, `cena_max` | widełki cenowe w zł. Skrypt cen ustawia `cena_min` = 25% szacowanej ceny (odcina pudełka, licytacje od 1 zł i fałszywe ceny; `minimalna_cena_procent` w `config.ini`) i `cena_max`: **cena nowej sztuki w sklepie** (powiadomienie o każdej tańszej ofercie), a dla modeli wycofanych szacowana − 30% |
| `wymagane_slowa` | słowa po przecinku. Tytuł musi zawierać **wszystkie** (dla kart: producent + model) |
| `wykluczone_slowa` | słowa po przecinku. Tytuł z **którymkolwiek** z nich jest pomijany |
| `cena_nowego`, `zrodlo_ceny_nowego` | najtańsza nowa sztuka w sklepie i nazwa sklepu (puste = model wycofany). Pochodzi z `kategorie_test`, odświeża ją `aktualizuj_ceny_test.bat`. Cena ponad 3 razy wyższa niż `szacowana_cena` jest odrzucana jako niewiarygodna (zestaw kilku sztuk, złe dopasowanie w sklepie, resztki po absurdalnej cenie) - wtedy `zrodlo_ceny_nowego` = „odrzucona: …”, a przedmiot liczy się jak wycofany |
| `szacowana_cena` | ile przedmiot jest wart jako używany (za tyle go sprzedasz) |
| `marza` | (szacowana_cena − cena_max) / szacowana_cena, czyli jaką część ceny sprzedaży zarobisz przy zakupie za cenę maksymalną (ujemna = przy cenie maksymalnej stracisz) |

Słowa są dopasowywane do **początku słowa** w tytule, bez względu na wielkość liter i polskie znaki. Na przykład `12` pasuje do „12GB”, a `uszkodzon` do „Uszkodzona”. Inne słowa w tytule nie przeszkadzają.

Dopasowanie jest odporne na zapis (regex w `items.py`, funkcja `keyword_regex`):

- spacje, myślniki i kropki między częściami są dowolne: `nh-d15` pasuje do „NH-D15”, „NHD15” i „NH D15”, a `b550m-a` do „B550MA”
- numer modelu (min. 3 cyfry) może być sklejony z serią: `3060` pasuje do „RTX3060”, `580` do „RX580”
- dopisek może być sklejony z numerem: wykluczone `ti` łapie „3060Ti”
- `16gb` **nie** pasuje do „2x16GB” (to inny zestaw kości), a `x570-a` nie pasuje do „X570 Aorus”

### Zestawy

Gdy tytuł wygląda na kilka rzeczy naraz (np. „Ryzen 5 3600 + B450 Tomahawk + 16GB”, „zestaw…”, „… z płytą …”) i program rozpozna przedmioty z **co najmniej 2 kategorii**, liczy je razem:

- powiadomienie przychodzi, gdy cena zestawu jest niższa niż **suma progów części** (`cena_max` każdej części: cena nowej w sklepie albo, dla wycofanych, 70% ceny używanej) i wyższa niż suma ich `cena_min`
- na górze: o ile zestaw jest tańszy niż części kupione osobno; niżej lista rozpoznanych części i porównanie z sumą cen używanych (kolor ramki jak wyżej)
- części, których program nie rozpozna (np. „16GB DDR4” bez marki), nie są wliczane, więc zestaw jest w rzeczywistości jeszcze tańszy
- tytuły, w których druga rzecz jest tylko wspomniana („chłodzenie **do** Ryzen 5 3600”, „płyta **obsługuje** Ryzen 5000”), nie są traktowane jako zestaw

Powiadomienie na Discordzie:

- na górze dużą czcionką: **o ile taniej niż nowy**, np. „540 zł taniej (−45%) niż nowy” (dla modeli wycofanych: niż typowy używany)
- cena oferty, cena nowej sztuki w sklepie, typowa cena używanego (`szacowana_cena`) i różnica względem niej
- kolor ramki: **zielony** = oferta tańsza niż typowy używany (okazja), **szary** = droższa (zwykła lub zawyżona cena)

Uwaga: przy starych modelach, które leżą jeszcze w sklepach po zawyżonej cenie, „taniej niż nowy” nic nie znaczy (np. płyta za 1300 zł w sklepie, a używana chodzi po 200 zł). Wtedy patrz na kolor ramki i różnicę względem używanego.

### Gotowe komputery

Pierwszy krok obiegu to kategoria „Komputery stacjonarne” (OLX, Allegro Lokalnie, eBay). Komputer nie ma własnego pliku CSV: program szuka w **tytule i opisie** (opis podaje tylko OLX) części ze wszystkich kategorii i sumuje ich wartość, tak jak przy zestawach:

- powiadomienie, gdy cena komputera < **suma progów rozpoznanych części** (i ≥ suma ich `cena_min`)
- wymagane są co najmniej 2 części, w tym procesor albo karta graficzna
- w ogłoszeniach komputerów rzadko pada marka części, więc oprócz wierszy z CSV są **części ogólne**:
  - karta bez producenta („RTX 3060”) = cały model, mediana 6 wersji
  - RAM bez marki („16GB DDR4”, „16GB RAM”) = mediana wierszy tej pojemności i typu (bez typu liczony jak DDR4)
  - dysk bez marki („SSD 1TB”, „512GB NVMe”, „HDD 1TB”) = mediana wierszy tej pojemności i typu
  - konkretny wiersz (np. „MSI RTX 3060”) wygrywa z ogólnym
- procesor może być podany samym modelem („5800X3D”, „12400F”); sam numer („3600”) musi iść z „Ryzen”, bo inaczej łapałby RAM 3600 MHz
- rozdzielczości w opisie („1600x900”) są pomijane, żeby nie udawały procesorów
- obudowa, zasilacz czy chłodzenie bez konkretnego modelu nie są liczone, więc komputer jest w praktyce jeszcze tańszy
- uwaga: opis bywa mylący („możliwa wymiana na RTX 4070”) - sprawdź specyfikację w ogłoszeniu

## Szacowane ceny

| plik | co robi |
|---|---|
| `aktualizuj_ceny.bat` | liczy **medianę cen z obecnych ogłoszeń** na OLX i Allegro Lokalnie (folder `kategorie`). Odrzuca ceny skrajne (poniżej 50% i powyżej 200% mediany). Przelicza `szacowana_cena`, `cena_max` i `marza`, a cenę nowej sztuki kopiuje z `kategorie_test`. Pełne przeliczenie trwa około pół godziny. Jedna kategoria: `aktualizuj_ceny.bat --kategoria gpu`. Tylko OLX (Allegro Lokalnie często blokuje i przeliczanie trwa wtedy wiele godzin): `aktualizuj_ceny.bat --serwis olx` |
| `aktualizuj_ceny_test.bat` | to samo dla folderu testowego `kategorie_test`, ale **ze wzoru** (opis niżej) |
| `przelicz_marze.bat` | po ręcznej zmianie `cena_max` lub `szacowana_cena` przelicza tylko kolumnę `marza` |

Jeśli ogłoszeń jest za mało (poniżej 3): karta graficzna dostaje medianę całego modelu (np. wszystkie RTX 3060), a inne przedmioty cenę ze wzoru z folderu `kategorie_test`. Ta cena jest mnożona przez poprawkę dla kategorii, czyli o ile ceny z ogłoszeń są średnio wyższe lub niższe od wzoru (liczone na przedmiotach, które mają obie ceny; wzór nie zna obecnych cen rynkowych, np. drożejącego RAM-u). Źródło ceny widać w kolumnie `zrodlo_szacunku`. Przed uruchomieniem zamknij pliki CSV w Excelu, bo inaczej nie da się ich zapisać.

### Folder testowy `kategorie_test`

Te same przedmioty, ale szacowana cena pochodzi ze wzoru, a nie z ogłoszeń:

- model nadal w sklepach: niższa z dwóch wartości:
  - `cena_nowego`, czyli najtańsza oferta z **morele.net** albo **skapiec.pl** (porównywarka, obejmuje też x-kom i wiele innych sklepów)
  - `cena_premierowa` × (1 − spadek_roczny) ^ lata od premiery, ale za co najwyżej 4 lata

  Wynik mnoży się przez (1 − spadek_na_start). Niższa z dwóch chroni przed zawyżonymi cenami starych modeli, które jeszcze leżą w sklepach.
- model wycofany: `cena_premierowa` × (1 − spadek_na_start) × (1 − spadek_roczny) ^ lata od premiery

Jeśli któryś sklep zablokuje zapytania, skrypt go pomija i bierze cenę z drugiego. Oferty dużo tańsze niż 40% ceny premierowej są odrzucane, bo to zwykle akcesoria.
Ceneo, x-kom (bezpośrednio), Media Expert, Komputronik i RTV Euro AGD blokują automatyczne zapytania albo ładują ceny dopiero w przeglądarce, więc nie są używane.

Każda kategoria ma własne tempo utraty wartości, zapisane w `wzory_test.ini` (np. procesory tracą wolniej niż dyski i zasilacze).
Dodatkowe kolumny: `rok_premiery`, `cena_premierowa`, `cena_nowego`, `zrodlo_ceny_nowego`.
Żeby program sprawdzał oferty według tych cen, ustaw w `config.ini`: `folder_kategorii = kategorie_test`.

## eBay

eBay jest sprawdzany przez **oficjalne API** (Browse API), więc potrzebne są darmowe klucze:

1. Załóż konto na [developer.ebay.com](https://developer.ebay.com) (możesz zalogować się zwykłym kontem eBay).
2. **Application Keys** → utwórz klucze **Production**.
3. Do `config.ini`, sekcja `[ebay]`, wpisz `client_id` (App ID) i `client_secret` (Cert ID). Klucze, tak jak webhook, nie trafiają do repozytorium.

Jak to działa:

- w każdym kroku pobierana jest jedna strona (200) najnowszych ofert kategorii eBay, z dostawą do Polski, nowych i używanych, tylko „Kup teraz” (licytacje mają zaniżoną cenę). Dyski to dwie kategorie (SSD i HDD)
- z obiegu na obieg zmienia się rynek: EBAY_DE → EBAY_GB → EBAY_FR → … (`rynki` w `config.ini`). Ta sama oferta widoczna na kilku rynkach przychodzi tylko raz
- brane są tylko oferty wystawione w krajach europejskich
- **cena = przedmiot + najtańsza wysyłka do Polski**, przeliczone na zł po średnim kursie NBP z danego dnia. Oferty bez podanego kosztu wysyłki są pomijane. W powiadomieniu widać też kwotę w walucie sprzedawcy
- tytuły są po niemiecku, angielsku itd., więc dodatkowo odrzucane są m.in. „defekt”, „for parts”, „broken”, „box only”, „leerkarton”
- oferty starsze niż 2 godziny są pomijane, tak jak na OLX
- zużycie: około 10 zapytań na obieg (co 4,5 minuty, z komputerami), czyli około 3200 dziennie przy pracy 24/7. eBay pozwala na 5000; przy `limit_dzienny` (4500) program wstrzymuje eBay do północy

Ceny w `szacowana_cena` nadal pochodzą z OLX i Allegro Lokalnie (polski rynek), więc oferty z eBay są porównywane z tym, za ile przedmiot sprzedasz w Polsce.

## Ochrona przed blokadą

- **Mało zapytań:** jedna strona kategorii na serwis co 30 s, czyli około 2 zapytań na minutę do każdego serwisu.
- **Losowe przerwy:** 2–5 s między zapytaniami do tego samego serwisu (`przerwa_min_sekund`, `przerwa_max_sekund`).
- **Osobny limit na serwis:** każdy serwis ma własny licznik i jest sprawdzany równolegle.
- **Hamulec:** po błędzie 429/403 serwis jest odpuszczany na 5 min, przy kolejnych blokadach na 10, 20 min… (maks. 2 h).
- **Tryb nocny:** w godzinach 1:00–7:00 kolejna kategoria co 2 min (`tryb_nocny_od`, `tryb_nocny_do`, `co_ile_sekund_kolejna_kategoria_w_nocy`).

Nie schodź z `co_ile_sekund_kolejna_kategoria` poniżej 15.

## config.ini

- `folder_kategorii`: `kategorie` (domyślny) albo `kategorie_test`.
- `co_ile_sekund_kolejna_kategoria`: co ile sekund sprawdzać kolejną kategorię (domyślnie 30).
- `powiadamiaj_o_istniejacych_na_starcie`: `nie` oznacza, że przy pierwszym sprawdzeniu program powiadamia o ofertach z OLX i eBay dodanych w ciągu ostatnich 2 godzin (`olx_max_wiek_oferty_minut`), a na Allegro Lokalnie (bez daty dodania) tylko zapamiętuje obecne oferty. `tak` oznacza, że na Allegro Lokalnie wysyła powiadomienia o wszystkich pasujących z pierwszej strony.
- `olx_max_wiek_oferty_minut`: OLX wypycha odświeżone i promowane stare ogłoszenia na górę listy. Oferty dodane wcześniej niż tyle minut temu są pomijane (domyślnie 120, czyli 2 godziny).
- `[ceny] docelowa_marza_procent`: o ile procent `cena_max` ma być niższa od szacowanej (domyślnie 30).
- `[ceny] strony_ogloszen`: ile stron ogłoszeń na serwis brać do mediany.

## Pliki

- `widziane.json`: ID ofert, które program już widział (każdy ma własny, nie trafia do repo). Usuń ten plik, jeśli chcesz zacząć od nowa.
