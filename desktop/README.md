# UniBook Desktop — obsługa wydań i zwrotów sprzętu

Aplikacja PyQt6 dla pracownika obsługi wypożyczalni. Korzysta wyłącznie z REST API UniBook, bez połączenia z PostgreSQL. Autor modułu: Mikołaj Malinowski.

Stan na 9 grudnia 2026 roku: klient jest dopasowany do rzeczywistego kontraktu `/api/v1/` (`kontekst/KONTRAKT_API.md` — logowanie tokenem, weryfikacja ról `obsluga`/`administrator`, lista zatwierdzonych rezerwacji sprzętu `GET /api/v1/obsluga/rezerwacje/`, szczegóły `GET /api/v1/rezerwacje/{id}/` oraz historia `GET /api/v1/historia/`). Operacje zapisu wypożyczeń (`POST /api/v1/rezerwacje/{id}/wydaj/`, `GET /api/v1/wypozyczenia/`, `POST /api/v1/wypozyczenia/{id}/zwrot/`) czekają na scalenie modułu wypożyczeń Mateusza Perkowskiego (do tego czasu backend zwraca czytelny status `501`, a do prezentacji pełnego obiegu służy wyraźnie oznaczony serwer `desktop/mock_api`).

## Funkcje

- Logowanie z konfigurowalnym adresem serwera, wylogowanie i obsługa wygaśnięcia sesji. Do programu wchodzą tylko konta z rolą obsługi lub administratora.
- **Do wydania:** zatwierdzone rezerwacje sprzętu z terminem i egzemplarzem, wyszukiwanie, filtr terminu, paginacja i odświeżanie (F5).
- **Wydanie:** szczegóły pobierane z serwera, uwagi, potwierdzenie i komunikat z czasem zapisanym przez serwer.
- **Wypożyczenia:** otwarte, opóźnione (na czerwono), zwrócone. Zwrot wymaga wpisania numeru inwentarzowego i wyboru stanu technicznego; przy usterce wymagane są uwagi.
- **Historia:** wydania i zwroty z wykonawcą i czasem w strefie Europe/Warsaw.
- Żądania działają w tle, więc okno nie zamarza. Pusta lista i błąd pobierania wyglądają inaczej, a przy błędzie jest przycisk ponowienia.
- Utrata odpowiedzi na zapis: program sprawdza stan na serwerze, zanim cokolwiek ponowi. Ponowienie używa tego samego klucza `Idempotency-Key`, więc nie powstanie drugie wydanie.

## Wymagania

- Windows 10 lub 11 (działa też na Linuksie i macOS)
- Python 3.11 lub 3.12 z [python.org](https://www.python.org/downloads/) z opcją „Add python.exe to PATH”

## Instalacja (Windows, PowerShell)

W katalogu `desktop` repozytorium:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
```

Jeżeli PowerShell blokuje skrypt aktywacji, wykonaj raz `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

## Uruchomienie z serwerem testowym (pokaz bez API)

Pierwsze okno PowerShell:

```powershell
.\.venv\Scripts\Activate.ps1
python -m mock_api.serwer --port 8765
```

Drugie okno PowerShell:

```powershell
.\.venv\Scripts\Activate.ps1
python -m unibook_desktop
```

W oknie logowania wpisz adres `http://127.0.0.1:8765/api/v1/`. Konta testowe mają hasło `demo` (inne hasło ustawia zmienna `UNIBOOK_MOCK_HASLO` przed startem serwera):

| Login | Przeznaczenie |
|---|---|
| `obsluga_demo` | rola obsługi |
| `admin_demo` | administrator, np. drugi klient do pokazu konfliktu |
| `student_demo` | brak dostępu do desktopu |
| `nieaktywny_demo` | konto nieaktywne |

Przy połączeniu z serwerem testowym program pokazuje czerwony pasek „SERWER TESTOWY — dane przykładowe”. Dane żyją w pamięci i znikają po zatrzymaniu serwera (Ctrl+C).

Dane przykładowe zawierają: projektor do wydania teraz, laptop do wydania za 20 minut, mikrofon na jutro (wydanie zablokowane czasem odbioru), salę i rezerwację oczekującą (niewidoczne w desktopie), zaległe wypożyczenie laptopa L02 blokujące kolejne wydanie tego egzemplarza oraz 22 kamery do sprawdzenia paginacji.

Opcje serwera do pokazu awarii:

```powershell
python -m mock_api.serwer --zerwij-po-zapisie 1      # zapis wykonany, odpowiedź zaginie
python -m mock_api.serwer --zerwij-przed-zapisem 1   # zapis nie dotrze do serwera
python -m mock_api.serwer --opoznienie-odczytu 20    # timeout list
python -m mock_api.serwer --czas-sesji 60            # sesja wygasa po minucie
```

## Uruchomienie z rzeczywistym API

Po wdrożeniu API przez Mateusza Drewnowskiego wpisz w oknie logowania adres backendu, np. `http://localhost:8000/api/v1/`. Adres można też ustawić zmienną środowiskową:

```powershell
$env:UNIBOOK_API_URL = "http://localhost:8000/api/v1/"
python -m unibook_desktop
```

## Konfiguracja

Plik `%APPDATA%\UniBook\desktop.json` zawiera adres API, ostatni login i limity czasu (`limit_polaczenia` 5 s, `limit_odpowiedzi` 15 s). Hasło i token nie są zapisywane na dysku. Token istnieje tylko w pamięci i jest unieważniany na serwerze przy wylogowaniu i zamknięciu programu.

## Skróty klawiszowe

| Skrót | Działanie |
|---|---|
| F5 | odśwież bieżącą listę |
| Ctrl+1 / Ctrl+2 / Ctrl+3 | zakładki Do wydania / Wypożyczenia / Historia |
| Enter na wierszu | otwarcie wydania lub zwrotu |
| Alt+Lewo / Alt+Prawo | poprzednia / następna strona |
| Alt+podkreślona litera | przejście do pola lub przycisku |
| Ctrl+Shift+L | wylogowanie |
| Ctrl+Q | zakończenie programu |

## Testy

```powershell
python -m pytest
```

38 testów automatycznych sprawdza klienta API, konfigurację i obsługę błędów na serwerze testowym: logowanie (poprawne, błędne hasło, konto nieaktywne, brak roli), wylogowanie z unieważnieniem tokenu, wygaśnięcie sesji, listę tylko zatwierdzonego sprzętu, paginację i wyszukiwanie, pełny obieg wydanie–zwrot–historia, podwójne wysłanie z tym samym kluczem, konflikt po zmianie przez innego klienta, powtórny zwrot, utratę odpowiedzi przed i po zapisie, timeout, niedostępny serwer, odpowiedź niebędącą JSON oraz daty w strefie Europe/Warsaw (zima i lato). Testy nie wymagają PyQt6.

**Ograniczenia testów:** wynik na serwerze testowym nie potwierdza integracji. Odbiór MM-09 wymaga powtórzenia scenariuszy na rzeczywistym API. Interfejs PyQt6 nie ma testów automatycznych i trzeba go sprawdzić ręcznie według listy poniżej.

## Lista kontrolna przed pokazem 09.12

- [ ] Instalacja według instrukcji na komputerze z Windows.
- [ ] Logowanie `obsluga_demo`; błędne hasło; `student_demo` odrzucony.
- [ ] Projektor P01: Enter → uwagi → Wydaj → komunikat z czasem serwera; rezerwacja znika z listy.
- [ ] Mikrofon M02 i Laptop L02: wydanie zablokowane z powodem.
- [ ] Wypożyczenia: Laptop L02 opóźniony; zwrot projektora po wpisaniu numeru INW-2024-0001.
- [ ] Historia pokazuje wydanie i zwrot.
- [ ] Konflikt: wydanie tej samej rezerwacji przez `admin_demo` w drugim oknie programu.
- [ ] Zatrzymanie serwera → czytelny błąd i przycisk „Spróbuj ponownie”, okno nie zamarza.
- [ ] Wylogowanie czyści listy.
- [ ] Zrzuty ekranu bez haseł i tokenów.

## Struktura

```
desktop/
├── unibook_desktop/
│   ├── api/            klient HTTP, modele danych, wyjątki (bez Qt)
│   ├── ui/             okna PyQt6 i wątki robocze
│   ├── operacje.py     wydanie i zwrot z kontrolą utraconej odpowiedzi
│   ├── komunikaty.py   komunikaty błędów dla obsługi
│   └── konfiguracja.py adres API i limity czasu
├── mock_api/serwer.py  SERWER TESTOWY z danymi przykładowymi
├── tests/              testy pytest
└── KONTRAKT_API_DESKTOP.md
```

Nazwy pól API są zebrane w `unibook_desktop/api/modele.py`, a adresy w `unibook_desktop/api/klient.py`. Po zatwierdzeniu kontraktu zmiany wprowadza się w tych dwóch plikach i w serwerze testowym.
