# Bargainnotificator

[English](REFERENCE.md) · **Polski** · [Powrót do README](../README.md)

Co chwilę sprawdza nowe oferty na **OLX**, **Allegro Lokalnie** i (opcjonalnie) **eBay** z całej Europy z dostawą do Polski. Jeśli pojawi się oferta tańsza niż nowa sztuka w sklepie (albo, gdy ceny nowego nie ma lub jest niepewna, tańsza niż typowa używana minus marża), wysyła powiadomienie na Discorda z linkiem do oferty. Powiadomienie pokazuje dużą czcionką, o ile taniej wystawiono przedmiot, a Ty sam oceniasz, czy warto go kupić. Dobre oferty (poniżej typowej ceny używanego) oznaczają **@everyone**, pozostałe przychodzą po cichu.

Typową cenę używanego bot **sam aktualizuje** na podstawie ofert, które widzi (opis w [Ceny uczące się z ofert](#ceny-uczące-się-z-ofert)).

Potrzebny jest Python 3.10 lub nowszy (Windows). Można go też uruchomić w kontenerze: przez Docker Compose albo w lokalnym klastrze Kubernetes (kind), a opcjonalnie w Azure (opis w [Docker, Kubernetes i Azure](#docker-kubernetes-i-azure)).

## Pierwsze uruchomienie

1. Pobierz repozytorium (`git clone` albo **Code → Download ZIP**).
2. Uruchom `start.bat`. Za pierwszym razem utworzy plik `config.ini` i otworzy go w Notatniku.
3. W `config.ini` wpisz:
   - `webhook_url`: na swoim serwerze Discord wejdź w **Ustawienia kanału → Integracje → Webhooki → Nowy webhook → Kopiuj URL webhooka**.
   - żeby @everyone faktycznie powiadamiało, webhook musi mieć na kanale uprawnienie **„Wspominanie @everyone, @here i wszystkich ról”** (**Ustawienia kanału → Uprawnienia**). Bez niego na Discordzie pojawi się tylko zwykły tekst „@everyone”.
4. (Opcjonalnie) dostosuj pliki w folderze `categories/`: są gotowe, z cenami, i od razu działają.
5. Uruchom `start.bat` jeszcze raz. Program działa, dopóki nie zamkniesz okna (albo nie naciśniesz Ctrl+C).

`config.ini` nie trafia do repozytorium, bo zawiera link do Twojego webhooka. Każdy wpisuje tam własne dane. Nowe opcje (opisane niżej) mają wartości domyślne, więc starego `config.ini` nie trzeba zmieniać. Pełny wzór jest w `config.example.ini`.

## Kategorie

Każda kategoria to osobny plik w folderze `categories/`:

`cpu.csv` (procesory), `motherboard.csv` (płyty główne), `ram.csv`, `gpu.csv` (karty graficzne), `drives.csv` (dyski), `psu.csv` (zasilacze), `case.csv` (obudowy), `cooling.csv` (chłodzenie)

Nazwy kategorii (np. w `czesciej_sprawdzane`) to nazwy plików bez `.csv`; gotowe komputery to `pcs`. Stare polskie nazwy (`procesor`, `dyski`, `komputery`, folder `kategorie`…) nadal działają.

- `gpu.csv`: 73 modele kart **dowolnego producenta** (GTX 16, RTX 20–50, RX 5000–9000, Intel Arc), z osobnymi wierszami dla wersji pamięci (np. RTX 3060 12GB / 8GB, RTX 4060 Ti 8GB / 16GB).
- pozostałe: ok. 110–130 popularnych przedmiotów (każda pojemność RAM-u i dysku to osobny przedmiot), do tego **wiersze ogólne** „RAM DDR4 16GB (dowolny)”, „SSD 1TB (dowolny)”, „HDD 2TB (dowolny)” dla ofert bez znanej marki.
- celowo **nie ma** starych części, których nie wypada montować do w miarę nowego komputera: procesorów Ryzen 1000/2000 i Intel 6.–8. generacji, kart starszych niż GTX 16 (GTX 9xx/10xx, RX 400/500), wolnego DDR4 (≤ 2666 MHz) i zasilaczy sprzed 2018 roku.

**Wszystkie przedmioty są domyślnie włączone** (`aktywny = tak`), więc nic nie trzeba konfigurować. Przedmiot, o którym nie chcesz powiadomień, wyłączysz wpisując `nie`.

### Jak działa sprawdzanie

W każdym kroku (co 30 sekund, `co_ile_sekund_kolejna_kategoria`) sprawdzana jest jedna kategoria. **Komputery, karty graficzne, procesory i RAM** są sprawdzane **3 razy częściej** niż każda z pozostałych kategorii (`czesciej_sprawdzane`, `ile_razy_czesciej`): każda z nich mniej więcej co 2,8 minuty. Spośród pozostałych kategorii najpierw idą te, w których przybywa najwięcej nowych ofert (program to mierzy), ale żadna nie czeka dłużej niż 15 minut (`max_przerwa_kategorii_minut`). Na start zawsze idą gotowe komputery.

Dla każdej kategorii program pobiera **jedną stronę najnowszych ogłoszeń z całej kategorii** serwisu (np. OLX → Karty graficzne) i sam sprawdza, do których przedmiotów pasuje każde ogłoszenie. Dzięki temu na kategorię idą tylko 2 zapytania (OLX i Allegro Lokalnie), niezależnie od liczby przedmiotów. Dyski nie mają osobnej kategorii na Allegro Lokalnie, więc tam brane są wszystkie podzespoły.

- Jedna oferta daje **jedno powiadomienie**: gdy pasuje do kilku wierszy (np. ogólny „RAM DDR5 32GB” i konkretny model), liczy się najdokładniejszy (najwięcej wymaganych słów).
- Ta sama oferta wystawiona przez jednego sprzedawcę kilka razy (np. firma z 8 identycznymi ogłoszeniami) daje jedno powiadomienie.
- Pomijane są oferty w stanie **uszkodzonym** (serwisy podają stan: nowy, używany, uszkodzony) oraz tytuły ze słowami typu „nie działa”, „nie reaguje”, „niesprawny”, „samo pudełko”.
- Na OLX i eBay pomijane są ogłoszenia dodane ponad 2 godziny temu (`olx_max_wiek_oferty_minut`), np. odświeżone i promowane stare oferty. Allegro Lokalnie nie podaje daty dodania, ale tam powiadomienie dotyczy tylko ofert, których program wcześniej nie widział.
- Wiersz z **linkiem** w kolumnie `szukaj` jest pobierany osobno, tym linkiem.

Nowa kategoria to po prostu nowy plik `.csv` z tymi samymi nagłówkami.
Separator to średnik `;`. Pliki można edytować w Excelu i zapisać jako „CSV UTF-8” albo zwykły „CSV”.
Zmiany są wczytywane automatycznie (program zauważa zapis pliku), więc nie trzeba restartować programu.

| kolumna | opis |
|---|---|
| `aktywny` | `tak` / `nie`: pozwala wyłączyć wiersz bez usuwania |
| `podkategoria` | tylko `gpu.csv`: model karty, np. „RTX 3060” (wspólny dla wersji pamięci). Widoczna w powiadomieniu |
| `nazwa` | Twoja nazwa, widoczna w powiadomieniu |
| `serwis` | `olx`, `allegro`, `ebay` albo `oba` (= wszystkie serwisy; eBay tylko z kluczami w `config.ini`). Wypełniasz tylko wtedy, gdy w `szukaj` jest fraza. Przy linku serwis rozpoznawany jest sam (OLX, Allegro Lokalnie) |
| `szukaj` | fraza (np. `rtx 3060`) **albo** link do wyszukiwania z OLX/Allegro Lokalnie. Fraza służy do liczenia cen w `update_prices` (szukana tylko w odpowiedniej kategorii serwisu). Sortowanie od najnowszych program dodaje sam |
| `cena_min`, `cena_max` | widełki cenowe w zł: `cena_min` = 25% typowej ceny używanego (odcina pudełka, licytacje od 1 zł i fałszywe ceny), `cena_max` = **cena nowej sztuki w sklepie** (powiadomienie o każdej tańszej ofercie), a gdy jej nie ma albo jest niepewna: typowa używana − 30%. Bot przelicza je sam, gdy nauczy się nowej ceny używanego |
| `wymagane_slowa` | słowa po przecinku. Tytuł musi zawierać **wszystkie** |
| `wykluczone_slowa` | słowa po przecinku. Tytuł z **którymkolwiek** z nich jest pomijany |
| `cena_nowego`, `zrodlo_ceny_nowego`, `data_ceny_nowego` | najtańsza nowa sztuka w sklepie, nazwa sklepu i data sprawdzenia (puste = model wycofany). Pochodzi z `categories_test`, odświeża ją `update_prices_test.bat`. Cena, która nie jest progiem (opis w [Kontrola ceny nowego](#kontrola-ceny-nowego)), ma w `zrodlo_ceny_nowego` dopisek „odrzucona: …” albo „podejrzana: …” |
| `zrodlo_szacunku` | skąd jest `szacowana_cena`, np. „ogłoszenia (12)” |
| `szacowana_cena` | ile przedmiot jest wart jako używany (za tyle go sprzedasz) - cena startowa, którą bot dalej poprawia na podstawie ofert |
| `marza` | (szacowana_cena − cena_max) / szacowana_cena, czyli jaką część ceny sprzedaży zarobisz przy zakupie za cenę maksymalną (ujemna = przy cenie maksymalnej stracisz) |

Wiersz bez żadnej ceny (np. świeżo dopisany model) nie daje powiadomień, ale bot zbiera ceny jego ofert i zaczyna powiadamiać po 3 ofertach. Szybciej: uruchom `update_prices_test.bat --only-new`, a potem `update_prices.bat --site olx --only-new`.

### Dopasowanie słów

Słowa są dopasowywane do **początku słowa** w tytule, bez względu na wielkość liter i polskie znaki. Na przykład `12` pasuje do „12GB”, a `uszkodzon` do „Uszkodzona”. Inne słowa w tytule nie przeszkadzają.

Dopasowanie jest odporne na zapis (regex w `items.py`, funkcja `keyword_regex`):

- spacje, myślniki i kropki między częściami są dowolne: `nh-d15` pasuje do „NH-D15”, „NHD15” i „NH D15”, a `b550m-a` do „B550MA”
- numer modelu (min. 3 cyfry) może być sklejony z serią: `3060` pasuje do „RTX3060”, `580` do „RX580”
- dopisek może być sklejony z numerem: wykluczone `ti` łapie „3060Ti”
- `16gb` **nie** pasuje do „2x16GB” (to inny zestaw kości), a `x570-a` nie pasuje do „X570 Aorus”
- **krótkie słowa z liter (do 3 liter) muszą być całym słowem**: `pc` nie pasuje do „PCIe”, `ti` do „Titanium”, `pro` do „procesor”, `ii` do „III”, `xt` do „XTX”
- **słowo zakończone `!` musi być całym słowem**: `komputer!` pasuje do „Komputer gamingowy”, ale nie do „obudowa komputerowa”; `zestaw!` nie pasuje do „kable w zestawie”

Oprócz słów sprawdzane są:

- **pojemność zestawów RAM**: „64GB (2 x 32GB)” to nie wiersz 32GB, a „2x16GB” pasuje do wiersza 32GB
- **parametry ogłoszenia z OLX** (gdy sprzedawca je podał): łączna pojemność i typ pamięci RAM, SO-DIMM (pamięć do laptopa), rodzaj i pojemność dysku (dyski zewnętrzne są pomijane), pamięć karty (gdy tytuł jej nie podaje)

### Zestawy

Gdy tytuł wygląda na kilka rzeczy naraz (np. „Ryzen 5 3600 + B450 Tomahawk + 16GB”, „zestaw…”, „… z płytą …”) i program rozpozna przedmioty z **co najmniej 2 kategorii**, liczy je razem:

- powiadomienie przychodzi, gdy cena zestawu jest niższa niż **suma progów części** (`cena_max` każdej części) i wyższa niż suma ich `cena_min`
- na górze: o ile zestaw jest tańszy niż części kupione osobno; niżej lista rozpoznanych części i porównanie z sumą cen używanych
- części, których program nie rozpozna, nie są wliczane, więc zestaw jest w rzeczywistości jeszcze tańszy
- tytuły, w których druga rzecz jest tylko wspomniana („chłodzenie **do** Ryzen 5 3600”, „płyta **obsługuje** Ryzen 5000”), nie są traktowane jako zestaw

### Gotowe komputery

Kategoria „Komputery stacjonarne” (OLX, Allegro Lokalnie, eBay) nie ma własnego pliku CSV: program szuka w ogłoszeniu części ze wszystkich kategorii i sumuje ich wartość, tak jak przy zestawach:

- powiadomienie, gdy cena komputera < **suma progów rozpoznanych części** (i ≥ suma ich `cena_min`)
- wymagane są co najmniej 2 części, w tym procesor albo karta graficzna
- najpierw liczy się **tytuł**. Z opisu (podaje go tylko OLX) brane są tylko **linie specyfikacji**, np. „Procesor: Ryzen 5 5600”, „- RTX 3060 12GB” albo krótkie „SSD 1TB”. Zdania w rodzaju „sprzedaję, bo kupiłem mocniejszy z RTX 2080 Ti” są pomijane
- karta i procesor z opisu liczą się tylko wtedy, gdy tytuł nie wymienia innych
- słowa nazwy części muszą stać **blisko siebie**: „Ryzen 7 7800 X3D / RX 9070 XT” to nie RX 7800 XT, a „SSD 256 GB + HDD 2TB” to nie SSD 2TB
- części są sprawdzane z **parametrami ogłoszenia OLX**: seria procesora (np. „Intel Core i5” wyklucza Ryzena), karta „zintegrowana”, typ i ilość RAM, rodzaj dysku
- w ogłoszeniach komputerów rzadko pada marka RAM-u i dysku, więc są też **części ogólne**: RAM („16GB DDR4”, „16GB RAM”, bez typu liczony jak DDR4) i dyski („SSD 1TB”, „512GB NVMe”, „HDD 1TB”) wyceniane medianą wierszy tej pojemności i typu
- procesor może być podany samym modelem („5800X3D”, „12400F”); sam numer („3600”) musi iść z „Ryzen”, bo inaczej łapałby RAM 3600 MHz
- obudowa, zasilacz czy chłodzenie bez konkretnego modelu nie są liczone, więc komputer jest w praktyce jeszcze tańszy

## Powiadomienia na Discordzie

- na górze dużą czcionką: **o ile taniej niż nowy**, np. „🟢 540 zł taniej (−45%) niż nowy” (gdy ceny nowego nie ma albo jest niepewna: niż typowy używany)
- poziom oferty względem typowej ceny używanego (znaczek i kolor ramki):
  - 🔥 **okazja**: do 80% typowej ceny używanego (`okazja_procent_uzywanej`)
  - 🟢 **dobra**: do typowej ceny używanego
  - ⚪ **zwykła**: taniej niż nowy, ale drożej niż typowy używany
- **@everyone** jest tylko przy 🔥 i 🟢. Nie ma go przy licytacjach (cena jeszcze wzrośnie) ani przy ofertach droższych od ceny ze sklepu (także gdy cena sklepu jest podejrzana). Pozostałe oferty pojawiają się na kanale po cichu
- cena oferty, cena nowej sztuki w sklepie (ze sklepem i datą sprawdzenia), typowa cena używanego (i skąd jest, np. „z 12 ofert z ostatnich 30 dni”), różnica względem niej
- sprzedawca: firma albo osoba prywatna i od kiedy ma konto (OLX), oceny sprzedawcy (eBay)
- Przesyłka OLX: czy można kupić z wysyłką i od ilu kosztuje; „do negocjacji”; licytacja (Allegro Lokalnie)
- 🚩 **uwaga**: prośba o kontakt poza serwisem (WhatsApp, Telegram, e-mail) albo przedpłatę, albo oferta ponad połowę tańsza niż typowo z konta założonego w ostatnich 30 dniach. To typowe oznaki oszustwa

Program wysyła też wiadomości bez @everyone:

- ⚠️ gdy któryś serwis nie odpowiada dłużej niż 15 minut (blokada, zmiana strony, limit eBay), i ✅ gdy znowu działa (`ostrzezenia_o_awariach`)
- 📋 raz w tygodniu (po 10:00) **raport brakujących modeli**: modele, które często były w ofertach, a nie pasuje do nich żaden wiersz (bez starych części). Szczegóły i przykładowe oferty: `raport_brakujacych.txt` (`raport_brakujacych_modeli`)

## Ceny uczące się z ofert

Bot zapisuje cenę każdej **świeżej oferty** dopasowanej do wiersza w pliku `historia_cen.csv`. Pomija uszkodzone, zestawy, komputery, oferty z eBay (porównujemy z rynkiem polskim) i powtórki (ta sama oferta albo seria jednego sprzedawcy). Pomija też ceny poniżej 30% albo powyżej 300% obecnej typowej ceny (pudełka, kilka sztuk, pomyłki).

Typowa cena używanego to:

1. **mediana cen używanych ofert z ostatnich 90 dni**, w której nowsze ważą więcej (oferta sprzed 30 dni waży połowę świeżej), bez skrajności (poniżej połowy i powyżej dwukrotności mediany). Oferty „nowe” (zwykle sklepy) się nie liczą
2. przy małej liczbie ofert wynik ciągnie w stronę ceny z pliku kategorii (`szacowana_cena` liczy się jak 5 ofert):
   `typowa = (suma wag ofert × mediana ofert + 5 × cena z pliku) / (suma wag ofert + 5)`
3. dla RAM-u i dysków cena z pliku jest dodatkowo poprawiana ofertami **podobnych przedmiotów** (RAM tego samego typu i pojemności, np. wszystkie DDR4 16GB; dysk tego samego rodzaju i pojemności)

Ceny są przeliczane co 5 minut, razem z progami (`cena_min`, `cena_max`). Plik kategorii zostaje nietknięty: bot zawsze liczy od niego, więc ceny nie „odpływają”. Raz na godzinę bot zapisuje `ceny_z_ofert.csv`, gdzie w Excelu widać, czego się nauczył (cena z pliku, cena teraz, z ilu ofert, progi).

### Kontrola ceny nowego

Cena ze sklepu **nie jest progiem**, gdy:

- jest **ponad 3 razy wyższa** od typowej ceny używanego (resztki po absurdalnej cenie, zestaw kilku sztuk, zły produkt w sklepie),
- jest **niższa od typowej ceny używanego** (o ponad 10% przy co najmniej 5 ogłoszeniach albo o ponad 40% przy co najmniej 3), czyli prawdopodobnie nieaktualna, błędna (np. RTX 5080 „nowa” za 2899 zł przy kolejnych ofertach od 5830 zł) albo dotyczy innego, tańszego produktu.

Wtedy próg to typowa cena używanego − 30%. Powiadomienie pokazuje cenę ze sklepu z wyjaśnieniem, a ofert droższych od niej nie oznacza @everyone.

Gdy sklep zablokuje zapytania w trakcie `update_prices_test.bat`, przedmiot zachowuje poprzednią cenę (z datą jej sprawdzenia), zamiast tracić ją na rzecz ceny z premiery.

## Ceny startowe (`update_prices`)

| plik | co robi |
|---|---|
| `update_prices.bat` | liczy **medianę cen z obecnych ogłoszeń** na OLX i Allegro Lokalnie (folder `categories`): tylko oferty używane, bez uszkodzonych, z tym samym dopasowaniem co bot. Odrzuca ceny skrajne (poniżej 50% i powyżej 200% mediany). Przelicza `szacowana_cena`, `cena_min`, `cena_max` i `marza`, a cenę nowej sztuki kopiuje z `categories_test`. Jedna kategoria: `--category gpu`. Tylko OLX (Allegro Lokalnie często blokuje): `--site olx`. Tylko nowe wiersze (bez ceny): `--only-new` |
| `update_prices_test.bat` | to samo dla folderu testowego `categories_test`, ale **ze wzoru** (opis niżej); pobiera też ceny nowych sztuk ze sklepów. Potem `update_prices.bat --new-prices` przepisuje te ceny do folderu `categories` i przelicza progi (w kilka sekund, bez pobierania ogłoszeń) |
| `recalc_margins.bat` | po ręcznej zmianie `cena_max` lub `szacowana_cena` przelicza tylko kolumnę `marza` |

Jeśli ogłoszeń jest za mało (poniżej 3), cena zapasowa jest brana po kolei z:

1. całego modelu (np. obie wersje RTX 3060),
2. podobnych przedmiotów: RAM tego samego typu i pojemności albo dysk tego samego rodzaju i pojemności, a gdy ich brak, z ceny za GB (RAM) albo TB (dyski),
3. ceny nowego × typowy procent wartości używanego w tej kategorii (mediana z przedmiotów, które mają obie ceny).

Źródło ceny widać w kolumnie `zrodlo_szacunku`. Przed uruchomieniem zamknij pliki CSV w Excelu, bo inaczej nie da się ich zapisać.

### Folder testowy `categories_test`

Te same przedmioty, ale szacowana cena pochodzi ze wzoru, a nie z ogłoszeń:

- model nadal w sklepach: niższa z dwóch wartości:
  - `cena_nowego`, czyli najtańsza oferta z **morele.net** albo **skapiec.pl** (porównywarka, obejmuje też x-kom i wiele innych sklepów)
  - `cena_premierowa` × (1 − spadek_roczny) ^ lata od premiery, ale za co najwyżej 4 lata

  Wynik mnoży się przez (1 − spadek_na_start). Niższa z dwóch chroni przed zawyżonymi cenami starych modeli, które jeszcze leżą w sklepach.
- model wycofany: `cena_premierowa` × (1 − spadek_na_start) × (1 − spadek_roczny) ^ lata od premiery

Jeśli któryś sklep zablokuje zapytania, skrypt go pomija i bierze cenę z drugiego. Oferty dużo tańsze niż 40% ceny premierowej są odrzucane, bo to zwykle akcesoria.
Ceneo, x-kom (bezpośrednio), Media Expert, Komputronik i RTV Euro AGD blokują automatyczne zapytania albo ładują ceny dopiero w przeglądarce, więc nie są używane.

Każda kategoria ma własne tempo utraty wartości, zapisane w [`depreciation.ini`](../depreciation.ini) (np. procesory tracą wolniej niż dyski i zasilacze).
Dodatkowe kolumny: `rok_premiery`, `cena_premierowa`.
Żeby program sprawdzał oferty według tych cen, ustaw w `config.ini`: `folder_kategorii = kategorie_test`.

## eBay

eBay jest sprawdzany przez **oficjalne API** (Browse API), więc potrzebne są darmowe klucze:

1. Załóż konto na [developer.ebay.com](https://developer.ebay.com) (możesz zalogować się zwykłym kontem eBay).
2. **Application Keys** → utwórz klucze **Production**.
3. Do `config.ini`, sekcja `[ebay]`, wpisz `client_id` (App ID) i `client_secret` (Cert ID). Klucze, tak jak webhook, nie trafiają do repozytorium.

Jak to działa:

- w każdym kroku pobierana jest jedna strona (200) najnowszych ofert kategorii eBay, z dostawą do Polski, nowych i używanych, tylko „Kup teraz” (licytacje mają zaniżoną cenę). Dyski to dwie kategorie (SSD i HDD)
- z kroku na krok zmienia się rynek: EBAY_DE → EBAY_GB → EBAY_FR → … (`rynki` w `config.ini`). Ta sama oferta widoczna na kilku rynkach przychodzi tylko raz
- brane są tylko oferty wystawione w krajach europejskich
- **cena = ile naprawdę zapłacisz**: przedmiot + najtańsza wysyłka do Polski, przeliczone na zł po średnim kursie NBP + 2% (bank albo eBay przelicza drożej, `marza_kursowa_procent`). Przy wysyłce **spoza UE** (np. Wielka Brytania, Szwajcaria, Norwegia) dochodzi **23% VAT importowego** (`vat_importowy_procent`), a przy paczkach powyżej 150 EUR także opłata przewoźnika za odprawę (`oplata_za_odprawe_zl`, domyślnie 30 zł). Oferty bez podanego kosztu wysyłki są pomijane. W powiadomieniu widać też kwotę w walucie sprzedawcy i doliczone opłaty
- tytuły są po niemiecku, angielsku itd., więc dodatkowo odrzucane są m.in. „defekt”, „for parts”, „broken”, „box only”, „leerkarton”
- oferty starsze niż 2 godziny są pomijane, tak jak na OLX
- zużycie: 1 zapytanie na krok (przy dyskach 2), czyli około 2500 dziennie przy pracy 24/7. eBay pozwala na 5000; przy `limit_dzienny` (4500) program wstrzymuje eBay do północy. Licznik zapytań z danego dnia jest zapisywany w `stan_ebay.json`, więc liczy się też po ponownym uruchomieniu

Ceny w `szacowana_cena` pochodzą z OLX i Allegro Lokalnie (polski rynek), więc oferty z eBay są porównywane z tym, za ile przedmiot sprzedasz w Polsce.

## Ochrona przed blokadą

- **Mało zapytań:** jedna strona kategorii na serwis co 30 s, czyli około 2 zapytań na minutę do każdego serwisu.
- **Losowe przerwy:** 2–5 s między zapytaniami do tego samego serwisu (`przerwa_min_sekund`, `przerwa_max_sekund`).
- **Osobny limit na serwis:** każdy serwis ma własny licznik i jest sprawdzany równolegle.
- **Hamulec:** po błędzie 429/403 serwis jest odpuszczany na 5 min, przy kolejnych blokadach na 10, 20 min… (maks. 2 h).
- **Tryb nocny:** w godzinach 1:00–7:00 kolejny krok co 2 min (`tryb_nocny_od`, `tryb_nocny_do`, `co_ile_sekund_kolejna_kategoria_w_nocy`).

Nie schodź z `co_ile_sekund_kolejna_kategoria` poniżej 15.

## config.ini

- `[discord] ostrzezenia_o_awariach`, `raport_brakujacych_modeli`: `tak` / `nie` (domyślnie `tak`).
- `folder_kategorii`: `categories` (domyślny) albo `categories_test`.
- `co_ile_sekund_kolejna_kategoria`: co ile sekund kolejny krok (domyślnie 30).
- `czesciej_sprawdzane`, `ile_razy_czesciej`, `max_przerwa_kategorii_minut`: kolejka kategorii (domyślnie pcs, gpu, cpu, ram; 3 razy częściej; pozostałe najpóźniej co 15 minut).
- `powiadamiaj_o_istniejacych_na_starcie`: `nie` oznacza, że przy pierwszym sprawdzeniu program powiadamia o ofertach z OLX i eBay dodanych w ciągu ostatnich 2 godzin (`olx_max_wiek_oferty_minut`), a na Allegro Lokalnie (bez daty dodania) tylko zapamiętuje obecne oferty. `tak` oznacza, że na Allegro Lokalnie wysyła powiadomienia o wszystkich pasujących z pierwszej strony.
- `olx_max_wiek_oferty_minut`: OLX wypycha odświeżone i promowane stare ogłoszenia na górę listy. Oferty dodane wcześniej niż tyle minut temu są pomijane (domyślnie 120, czyli 2 godziny).
- `[ceny] docelowa_marza_procent`: o ile procent `cena_max` ma być niższa od typowej ceny używanego, gdy cena nowego nie jest pewna (domyślnie 30).
- `[ceny] minimalna_cena_procent`: `cena_min` jako procent typowej ceny używanego (domyślnie 25).
- `[ceny] okazja_procent_uzywanej`: od jakiej ceny oferta jest 🔥 okazją (domyślnie 80% typowej ceny używanego).
- `[ceny] strony_ogloszen`: ile stron ogłoszeń na serwis brać do mediany w `update_prices`.
- `[ebay] vat_importowy_procent`, `oplata_za_odprawe_zl`, `marza_kursowa_procent`: koszty zakupu z eBay (domyślnie 23%, 30 zł, 2%).

## Testy

`run_tests.bat` uruchamia testy automatyczne (bez internetu): dopasowanie słów i zestawów RAM, parametry OLX, progi i ceny uczące się, koszt zakupu z eBay, wycenę komputerów (przypadki, które wcześniej dawały fałszywe alarmy), kolejkę kategorii i czytanie stron OLX i Allegro Lokalnie. Warto je uruchomić po każdej zmianie w kodzie.

## Pliki

Pliki tworzone przez program (każdy ma własne, nie trafiają do repozytorium):

- `widziane.json`: ID ofert, które program już widział. Usuń ten plik, jeśli chcesz zacząć od nowa. Zapis jest bezpieczny: zamknięcie okna w trakcie zapisu nie psuje pliku, a gdyby jednak był uszkodzony, program odkłada go jako `widziane.json.zepsuty` i działa dalej.
- `historia_cen.csv`: ceny świeżych ofert, z których bot uczy się typowej ceny używanego (oferty starsze niż 90 dni są usuwane). Usunięcie pliku = bot zaczyna naukę od cen z plików kategorii.
- `ceny_z_ofert.csv`: czego bot się nauczył (zapisywany co godzinę).
- `brakujace.json`, `raport_brakujacych.txt`: dane do raportu brakujących modeli.
- `stan_ebay.json`: licznik dzisiejszych zapytań do eBay.
- `bot.log`: to samo, co widać w oknie programu (do 4 plików po 5 MB, najstarsze są usuwane).

## Docker, Kubernetes i Azure

Szczegóły (lista metryk, alerty, koszty, CI/CD) są w [dokumentacji po angielsku](REFERENCE.md#running-in-docker).

**Lokalnie w Dockerze** (bot + Prometheus + Grafana):

```
copy config.example.ini config.ini      # wpisz webhook_url
docker compose up -d --build
```

- Grafana: http://localhost:3000. Login `admin` / `admin`, po zalogowaniu Grafana prosi o zmianę hasła. Od razu otwiera się dashboard Bargainnotificator.
- Prometheus: http://localhost:9090
- Stan bota jest zapisywany w folderze `./data`.

**Monitoring.** W kontenerze bot udostępnia metryki Prometheus (`/metrics`) i sprawdzenie stanu (`/healthz`) na porcie 9100. Dashboard Grafany pokazuje:

- powiadomienia według poziomu oferty
- nowe oferty według kategorii
- stan serwisów i błędy pobierania
- czas kroku
- zużycie limitu eBay

Reguły alertów zgłaszają:

- zawieszonego bota
- serwis, który nie działa od 30 minut
- kończący się limit eBay
- błędy wysyłania na Discorda

Na Windowsie (`start.bat`) żaden port nie jest otwierany.

**Kubernetes lokalnie (kind).** Klaster działa w Dockerze na Twoim komputerze, więc nic nie kosztuje. Potrzebny jest uruchomiony Docker Desktop (ok. 3 GB pamięci dla Dockera) oraz:

```
winget install Kubernetes.kind Kubernetes.kubectl Helm.Helm
```

Potem, z `config.ini` w folderze projektu:

```
powershell -ExecutionPolicy Bypass -File deploy\local\up.ps1
```

Skrypt zakłada klaster (tylko za pierwszym razem), buduje obraz, instaluje Prometheus i Grafanę, tworzy sekret z Twojego `config.ini` i uruchamia bota. Po zmianie kodu albo `config.ini` uruchom go ponownie. Grafana: `kubectl -n monitoring port-forward svc/monitoring-grafana 3000:80`, potem http://localhost:3000 (`admin` / `admin`). Logi bota: `kubectl -n bargainnotificator logs deploy/bargainnotificator -f`. Klaster usuwa `deploy\local\down.ps1`.

Bot w klastrze ma własny stan (widziane oferty, nauczone ceny). Nie uruchamiaj go równocześnie ze `start.bat` na tym samym webhooku, bo każde powiadomienie przyjdzie dwa razy.

**Azure (opcjonalnie).** Żeby bot działał przy wyłączonym komputerze, [deploy/azure/main.bicep](../deploy/azure/main.bicep) uruchamia ten sam obraz w Azure, bez klastra Kubernetes:

- Container Apps uruchamia kontener i restartuje go, gdy `/healthz` przestaje odpowiadać.
- Container Registry przechowuje prywatny obraz, budowany w Azure.
- Key Vault trzyma `config.ini`.
- Azure Files przechowuje stan bota.
- Log Analytics zbiera logi.
- Alert wysyła e-mail, gdy bot się restartuje, a budżet, gdy koszt przekroczy 80% limitu.

Razem około 10–20 USD miesięcznie.

```
az login
NAME_PREFIX=mojbot ALERT_EMAIL=ty@example.com ./deploy/azure/deploy.sh
```

Potrzebne są Azure CLI i Python 3; oba są w [Azure Cloud Shell](https://shell.azure.com). Studenci mogą skorzystać z [Azure for Students](https://azure.microsoft.com/free/students/) (kredyt bez karty). Na tej subskrypcji Azure nie zbuduje obrazu (ACR Tasks są zablokowane); skrypt wypisze wtedy, jak zbudować obraz lokalnie w Dockerze, wysłać go do rejestru i dokończyć wdrożenie z `IMAGE_TAG=v1`. Serwisy ogłoszeniowe chętniej blokują adresy IP z centrów danych niż domowe.

## Uwagi prawne

Projekt powstał w celach edukacyjnych i do prywatnego użytku. eBay jest odpytywany przez oficjalne API. OLX, Allegro Lokalnie, morele.net i skapiec.pl nie mają publicznego API do tego celu, a ich regulaminy mogą ograniczać automatyczne pobieranie treści: przed uruchomieniem sprawdź je samodzielnie. Odpowiadasz za to, jak używasz programu. Bot celowo wysyła mało zapytań (ok. 2 na minutę na serwis), robi losowe przerwy i wycofuje się na coraz dłużej, gdy serwis sygnalizuje przeciążenie. Nie publikuje ani nie udostępnia dalej pobranych danych.
