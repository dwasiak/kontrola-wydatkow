# Kontrola wydatkow

Lokalna aplikacja do kontroli wydatkow na podstawie wyciagow bankowych.
Stos taki sam jak w P123: Python + Streamlit + pandas, baza w lokalnym
SQL Server Express, analiza w aplikacji i w Power BI Desktop.

## Co robi

- **Import wyciagow** - kolejne pliki mozna wgrywac wielokrotnie i z nakladajacymi
  sie okresami; transakcje juz zapisane w bazie sa pomijane.
- **Kategoryzacja** - konfigurowalne reguly (IBAN kontrahenta, slowa kluczowe w nazwie
  kontrahenta i opisie, typ operacji, znak i zakres kwoty) z priorytetami. Po kazdym
  imporcie i zmianie regul wszystkie transakcje sa kategoryzowane od nowa. Pojedyncza
  transakcje mozna tez skategoryzowac recznie (ma pierwszenstwo przed regulami).
- **Transakcje zgrupowane** - grupowanie po koncie kontrahenta (IBAN), nazwie kontrahenta
  i opisie (dowolne polaczenie, wybor zapamietywany). Dla kazdej grupy: suma, liczba
  transakcji, data pierwszej i ostatniej, liczba regul i kategorii oraz kategoria i grupa,
  gdy jest jedna. Filtr grup z nieskategoryzowanymi transakcjami. Po zaznaczeniu grupy
  otwiera sie okno z jej transakcjami (z kategoria kazdej z nich), w ktorym tworzysz nowa
  regule albo edytujesz istniejaca - dla calej grupy lub jednej transakcji.
  Przelacznik **Drzewo kategorii** dodaje rozwijane poziomy: grupa kategorii -> kategoria ->
  grupy transakcji (wedlug tego samego grupowania). Galezie rozwija sie strzalka; ich stan
  i wybrane sortowanie grup sa zapamietywane. Rozwinieta kategoria ma zakladki
  **Grupy transakcji** i **Reguly** (reguly uzyte w tej kategorii; klikniecie otwiera edycje).
- Pole **Kategoria** w formularzu reguly otwiera wyskakujaca liste kategorii z wyszukiwaniem
  i dodawaniem nowej kategorii (Streamlit nie pozwala otworzyc okna z innego okna).
  Pole **Grupa** przy dodawaniu kategorii: wpisz fragment, kliknij pasujaca grupe albo zostaw nowa nazwe.
- **Transakcje** - lista z reczna kategoria i notatka; pole "Regula ›" otwiera okno reguly
  dla pojedynczej transakcji.
- **Analiza** - wydatki i wplywy miesiecznie, struktura wydatkow wedlug grup i kategorii,
  najwieksi kontrahenci. Transfery (przelewy wlasne, inwestycje, splata karty) sa
  domyslnie wylaczone z analizy.
- **Power BI** - widoki SQL `dbo.v_transakcje`, `dbo.v_miesieczne_kategorie`, `dbo.v_kategorie`.

## Format kwot

Wszystkie kwoty sa pokazywane z kropka jako separatorem tysiecy i przecinkiem
dziesietnym, z waluta konta za kwota, np. `-1.234,56 €`. W polach kwot mozna wpisac
`1.234,56`, `1234,56` albo `1234.56`.

## Wymagania

- Windows z SQL Server Express (np. `localhost\SQLEXPRESS`) i logowaniem Windows
- ODBC Driver 17 (lub 18) for SQL Server
- Python 3.11+

## Uruchomienie

Dwuklik na `Uruchom_Kontrola_wydatkow.bat` (otworzy http://localhost:8501).
Plik uzywa tego samego srodowiska Python co P123
(`...\Interacive Brokers API\.venv`), ktore ma juz Streamlit, pandas, SQLAlchemy
i pyodbc. Jesli czegos brakuje:

```powershell
"C:\Users\User\OneDrive\Programing\Python\Interacive Brokers API\.venv\Scripts\python.exe" -m pip install -r requirements.txt
```

Przy pierwszym uruchomieniu aplikacja sama:
1. zaklada baze `KontrolaWydatkow` (jesli nie istnieje),
2. wykonuje migracje z `database/migrations`,
3. wpisuje kategorie i reguly startowe (`kontrola_wydatkow/defaults.py`).

Ustawienia polaczenia sa w pliku `.bat` (zmienne `KW_DB_SERVER`, `KW_DB_NAME`,
`KW_DB_DRIVER`); pelna lista w `kontrola_wydatkow/settings.py`.

## Jak dziala deduplikacja

Kazda transakcja dostaje odcisk SHA-256 z pol, ktore ja opisuja: konto, data ksiegowania
i waluty, kwota, waluta, typ operacji, opis, kontrahent, IBAN, referencje SEPA.
Identyczne transakcje w jednym pliku (np. dwa takie same przelewy tego samego dnia)
dostaja kolejne numery wystapienia. W bazie para (konto, odcisk, wystapienie) jest
unikalna, wiec ponowny import tego samego lub nakladajacego sie wyciagu dodaje tylko
nowe transakcje.

Transakcje oczekujace (`Umsatz vorgemerkt`) sa zapisywane z flaga `is_pending`. Przy
kolejnym imporcie, ktory obejmuje ich date, sa usuwane i zastepowane danymi z nowego
pliku (zwykle juz zaksiegowana wersja). W analizie sa domyslnie pomijane.

## Reguly kategorii

Regula pasuje, gdy spelnione sa **wszystkie** wypelnione warunki:

| Pole | Warunek |
|---|---|
| IBAN kontrahenta | IBAN jest na liscie |
| Slowa: kontrahent | nazwa kontrahenta zawiera jedno ze slow |
| Slowa: opis | opis (Verwendungszweck) zawiera jedno ze slow |
| Slowa: kontrahent lub opis | nazwa lub opis zawiera jedno ze slow |
| Typ operacji | np. `KARTENZAHLUNG`, `LASTSCHRIFT`, `LOHN` |
| Znak | `-` tylko obciazenia, `+` tylko uznania |
| Kwota od / do | zakres kwoty bez znaku |

Listy oddziela sie srednikiem i wystarczy jedna pasujaca wartosc. Wielkosc liter,
spacje i umlauty nie maja znaczenia (`München` = `Muenchen` = `Munchen`).
Wygrywa pierwsza pasujaca regula wedlug priorytetu (nizszy = wazniejszy).

Uwaga: przy platnosciach karta (`KARTENZAHLUNG`) IBAN nalezy do operatora platnosci,
a nie do sklepu (jeden IBAN obsluguje nawet ponad 100 roznych sprzedawcow). Dla kart
lepiej uzywac slow kluczowych w nazwie kontrahenta; IBAN sprawdza sie przy poleceniach
zaplaty i przelewach.

## Power BI Desktop

1. **Pobierz dane -> SQL Server**, serwer `localhost\SQLEXPRESS`, baza `KontrolaWydatkow`, tryb **Importuj**.
2. Wybierz widoki:
   - `dbo.v_transakcje` - kazda transakcja z kategoria, grupa, rodzajem (`wydatek`,
     `przychod`, `transfer`), miesiacem oraz kolumnami `wydatek` i `wplyw` (zawsze dodatnie),
   - `dbo.v_miesieczne_kategorie` - sumy miesieczne wedlug kategorii (bez oczekujacych),
   - `dbo.v_kategorie` - slownik kategorii.
3. Po imporcie nowego wyciagu w aplikacji kliknij w Power BI **Odswiez**.

## Kolejne banki

Kazdy bank ma wlasny parser w `kontrola_wydatkow/parsers/`. Parser zamienia plik na
liste `ParsedTransaction` (wspolny model), a reszta aplikacji nie zalezy od formatu banku.
Nowy bank:

1. dodaj klase dziedziczaca po `StatementParser` (`can_parse` i `parse`),
2. dopisz ja do `PARSERS` w `kontrola_wydatkow/parsers/__init__.py`,
3. dodaj przykladowy plik do `tests/fixtures` i test w `tests/test_parser.py`.

Obslugiwane formaty:

| Kod | Bank | Format |
|---|---|---|
| `sparkasse_camt52_csv` | Sparkasse | eksport CSV "CAMT52 v8" (`*-umsatz-camt52v8.CSV`) |

## Migracje bazy

Tak jak w P123: kazda zmiana struktury to nowy plik
`database/migrations/YYYYMMDD_NNN_opis.sql`. Zatwierdzonych plikow nie wolno edytowac
(checksum w `dbo.schema_migrations`). Brakujace migracje wykonuja sie przy starcie aplikacji.

## Testy

```powershell
.venv\Scripts\python -m pytest
```

Testy z baza danych uruchamiaja sie po ustawieniu `KW_TEST_DB_NAME` (nazwa musi zawierac
`test`; baza jest usuwana i tworzona od nowa):

```powershell
$env:KW_TEST_DB_NAME = "KontrolaWydatkowTest"
.venv\Scripts\python -m pytest
```

## Struktura

```text
app.py                          aplikacja Streamlit (strony)
kontrola_wydatkow/
  settings.py                   ustawienia polaczenia
  db.py                         zakladanie bazy i migracje
  parsers/                      parsery wyciagow (jeden plik na bank/format)
  importer.py                   import i deduplikacja
  categorization.py             silnik regul
  repository.py                 zapytania SQL
  defaults.py                   kategorie i reguly startowe
database/migrations/            skrypty SQL (tabele i widoki Power BI)
tests/                          testy pytest
```
