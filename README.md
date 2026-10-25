# Instanotificator

Co jakiś czas sprawdza nowe oferty na **OLX** i **Allegro Lokalnie**. Jeśli pojawi się oferta w Twoich widełkach cenowych, wysyła powiadomienie na Discorda z oznaczeniem Ciebie i linkiem do oferty.

Potrzebny jest Python 3.10 lub nowszy (Windows).

## Pierwsze uruchomienie

1. Pobierz repozytorium (`git clone` albo **Code → Download ZIP**).
2. Uruchom `start.bat`. Za pierwszym razem utworzy plik `config.ini` i otworzy go w Notatniku.
3. W `config.ini` wpisz:
   - `webhook_url`: na swoim serwerze Discord wejdź w **Ustawienia kanału → Integracje → Webhooki → Nowy webhook → Kopiuj URL webhooka**.
   - `user_id`: w Discordzie włącz **Ustawienia → Zaawansowane → Tryb dewelopera**, potem kliknij prawym przyciskiem na swój nick i wybierz **Kopiuj ID użytkownika**.
4. Uzupełnij pliki w folderze `kategorie/`.
5. Uruchom `start.bat` jeszcze raz. Program działa, dopóki nie zamkniesz okna (albo nie naciśniesz Ctrl+C).

`config.ini` nie trafia do repozytorium, bo zawiera link do Twojego webhooka. Każdy wpisuje tam własne dane.


## Kategorie

Każda kategoria to osobny plik w folderze `kategorie/`:

`procesor.csv`, `plytaglowna.csv`, `ram.csv`, `gpu.csv`, `dyski.csv`, `zasilacze.csv`, `obudowa.csv`, `chlodzenie.csv`

W każdym pliku jest 20 popularnych modeli. W `gpu.csv` jest 20 modeli kart (podkategorie, np. „RTX 2080 Ti”), a każdy w 6 wersjach od różnych producentów. Daje to 120 wierszy.
**Wszystkie przedmioty są domyślnie wyłączone** (`aktywny = nie`). Włącz tylko te, które Cię interesują: każdy włączony przedmiot wydłuża obieg sprawdzania o kilka sekund.

Nowa kategoria to po prostu nowy plik `.csv` z tymi samymi nagłówkami.
Separator to średnik `;`. Pliki można edytować w Excelu i zapisać jako „CSV UTF-8” albo zwykły „CSV”.
Zmiany są wczytywane przy każdym sprawdzeniu, więc nie trzeba restartować programu.

| kolumna | opis |
|---|---|
| `aktywny` | `tak` / `nie`: pozwala wyłączyć wiersz bez usuwania |
| `podkategoria` | tylko `gpu.csv`: model karty, np. „RTX 3060”. Widoczna w powiadomieniu |
| `nazwa` | Twoja nazwa, widoczna w powiadomieniu |
| `serwis` | `olx`, `allegro` albo `oba`. Wypełniasz tylko wtedy, gdy w `szukaj` jest fraza. Przy linku serwis rozpoznawany jest sam |
| `szukaj` | fraza (np. `rtx 3060`) **albo** link do wyszukiwania z OLX/Allegro Lokalnie. Fraza jest szukana tylko w odpowiedniej kategorii serwisu (np. OLX → Podzespoły → Procesory), więc w wynikach nie ma laptopów i zestawów. Sortowanie od najnowszych program dodaje sam |
| `cena_min`, `cena_max` | widełki cenowe w zł. Domyślnie `cena_min = 0`, a `cena_max` ustawia skrypt cen (szacowana − 30%) |
| `wymagane_slowa` | słowa po przecinku. Tytuł musi zawierać **wszystkie** (dla kart: producent + model) |
| `wykluczone_slowa` | słowa po przecinku. Tytuł z **którymkolwiek** z nich jest pomijany |
| `szacowana_cena` | ile przedmiot jest wart jako używany (za tyle go sprzedasz) |
| `marza` | (szacowana_cena − cena_max) / szacowana_cena, czyli jaką część ceny sprzedaży zarobisz przy zakupie za cenę maksymalną |

Słowa są dopasowywane do **początku słowa** w tytule, bez względu na wielkość liter i polskie znaki. Na przykład `12` pasuje do „12GB”, a `uszkodzon` do „Uszkodzona”.

Powiadomienie na Discordzie pokazuje też szacowaną cenę i marżę dla ceny tej konkretnej oferty.

## Szacowane ceny

| plik | co robi |
|---|---|
| `aktualizuj_ceny.bat` | liczy **medianę cen z obecnych ogłoszeń** na OLX i Allegro Lokalnie (folder `kategorie`). Odrzuca ceny skrajne (poniżej 50% i powyżej 200% mediany). Przelicza `szacowana_cena`, `cena_max` i `marza`. Pełne przeliczenie trwa około pół godziny. Jedna kategoria: `aktualizuj_ceny.bat --kategoria gpu`. Tylko OLX (Allegro Lokalnie często blokuje i przeliczanie trwa wtedy wiele godzin): `aktualizuj_ceny.bat --serwis olx` |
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

## Ochrona przed blokadą

- **Losowe przerwy:** 2–5 s między zapytaniami do tego samego serwisu (`przerwa_min_sekund`, `przerwa_max_sekund`). Kolejność przedmiotów w każdym obiegu jest losowa.
- **Osobny limit na serwis:** każdy serwis ma własny licznik i jest sprawdzany równolegle.
- **Hamulec:** po błędzie 429/403 serwis jest odpuszczany na 5 min, przy kolejnych blokadach na 10, 20 min… (maks. 2 h).
- **Tryb nocny:** w godzinach 1:00–7:00 sprawdzanie co 10 min (`tryb_nocny_od`, `tryb_nocny_do`, `interwal_nocny_sekund`).

Najbezpieczniej mieć włączone tylko te przedmioty, które Cię naprawdę interesują, i nie schodzić z `interwal_sekund` poniżej 60.

## config.ini

- `folder_kategorii`: `kategorie` (domyślny) albo `kategorie_test`.
- `interwal_sekund`: co ile sekund sprawdzać.
- `powiadamiaj_o_istniejacych_na_starcie`: `nie` oznacza, że przy pierwszym sprawdzeniu przedmiotu program tylko zapamiętuje obecne oferty. `tak` oznacza, że wysyła powiadomienia o wszystkich pasujących.
- `olx_max_wiek_oferty_minut`: OLX wypycha odświeżone stare ogłoszenia na górę listy. Oferty dodane wcześniej niż tyle minut temu są pomijane.
- `[ceny] docelowa_marza_procent`: o ile procent `cena_max` ma być niższa od szacowanej (domyślnie 30).
- `[ceny] strony_ogloszen`: ile stron ogłoszeń na serwis brać do mediany.

## Pliki

- `widziane.json`: ID ofert, które program już widział (każdy ma własny, nie trafia do repo). Usuń ten plik, jeśli chcesz zacząć od nowa.
