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

Każdy wiersz w pliku to jeden przedmiot. Nazwa kategorii (nazwa pliku) jest widoczna w powiadomieniu.
Nowa kategoria to po prostu nowy plik `.csv` z tymi samymi nagłówkami.

Separator to średnik `;`. Pliki można edytować w Excelu i zapisać jako „CSV UTF-8” albo zwykły „CSV”.
Zmiany są wczytywane przy każdym sprawdzeniu, więc nie trzeba restartować programu.

| kolumna | opis |
|---|---|
| `aktywny` | `tak` / `nie`: pozwala wyłączyć wiersz bez usuwania |
| `nazwa` | Twoja nazwa, widoczna w powiadomieniu |
| `serwis` | `olx`, `allegro` albo `oba`. Wypełniasz tylko wtedy, gdy w `szukaj` jest fraza. Przy linku serwis rozpoznawany jest sam |
| `szukaj` | fraza (np. `rtx 3060`) **albo** link do wyszukiwania z OLX/Allegro Lokalnie z ustawionymi filtrami, np. kategorią czy lokalizacją. Sortowanie od najnowszych program dodaje sam |
| `cena_min`, `cena_max` | widełki cenowe w zł (puste = brak limitu) |
| `wymagane_slowa` | słowa po przecinku. Tytuł musi zawierać **wszystkie** |
| `wykluczone_slowa` | słowa po przecinku. Tytuł z **którymkolwiek** z nich jest pomijany |

Słowa są dopasowywane do **początku słowa** w tytule, bez względu na wielkość liter i polskie znaki. Na przykład `12` pasuje do „12GB”, a `uszkodzon` do „Uszkodzona”.

Przykład (`kategorie/gpu.csv`):

```
aktywny;nazwa;serwis;szukaj;cena_min;cena_max;wymagane_slowa;wykluczone_slowa
tak;RTX 3060 12GB;oba;rtx 3060;600;900;12;laptop,uszkodzon,ti
```

## config.ini

- `interwal_sekund`: co ile sekund sprawdzać.
- `powiadamiaj_o_istniejacych_na_starcie`: `nie` oznacza, że przy pierwszym sprawdzeniu przedmiotu program tylko zapamiętuje obecne oferty. `tak` oznacza, że wysyła powiadomienia o wszystkich pasujących.
- `olx_max_wiek_oferty_minut`: OLX wypycha odświeżone stare ogłoszenia na górę listy. Oferty dodane wcześniej niż tyle minut temu są pomijane.

## Pliki

- `widziane.json`: ID ofert, które program już widział (każdy ma własny, nie trafia do repo). Usuń ten plik, jeśli chcesz zacząć od nowa.
