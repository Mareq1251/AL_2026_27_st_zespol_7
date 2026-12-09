# UniBook — Kontrakt REST API (`/api/v1/`)

Autor modułu: Mateusz Drewnowski  
Gałąź robocza: `feature/api`  
Data ustalenia: 9 grudnia 2026  
Zakres zadania: `MD-01` – `MD-10`

Dokument stanowi uzgodniony kontrakt komunikacji HTTP/JSON dla backendu Django + Django REST Framework oraz klientów systemu UniBook, w szczególności aplikacji desktopowej PyQt oraz integracji z warstwą webową.

---

## 1. Adres bazowy, konwencje i nagłówki

- **Lokalny adres bazowy (Docker Compose):** `http://127.0.0.1:8000/api/v1/`
- **Format danych:** `application/json; charset=utf-8`
- **Wymagane nagłówki żądań modyfikujących dane:**
  - `Content-Type: application/json`
  - `Authorization: Token <TOKEN_UZYTKOWNIKA>` dla klientów tokenowych lub ważna sesja Django wraz z `X-CSRFToken` dla wywołań z przeglądarki.
- **Zachowanie istniejącego webu:** wszystkie dotychczasowe ścieżki aplikacji webowej (`/`, `/admin/`, `/accounts/...`, `/zasoby/`, `/moje-rezerwacje/`, `/rezerwacje/...`, `/decyzje/...`) pozostają bez zmian.

### 1.1. Obsługa dat i stref czasowych

- Wszystkie znaczniki czasu na wejściu i wyjściu mają format **ISO 8601 z jawnym przesunięciem strefowym**, np. `2026-12-15T10:00:00+01:00` lub `2026-12-15T09:00:00Z`.
- Baza PostgreSQL zapisuje terminy w UTC. API zwraca daty z przesunięciem strefy uczelni `Europe/Warsaw` (`+01:00` zimą, `+02:00` latem).
- Daty bez informacji o strefie czasowej (tzw. daty naiwne, np. `2026-12-15T10:00:00`) są odrzucane błędem `400 Bad Request`, aby wykluczyć niejednoznaczność w okolicach zmiany czasu.
- Przedziały rezerwacji są półotwarte `[poczatek, koniec)`: rezerwacje `10:00–11:00` oraz `11:00–12:00` nie kolidują.

### 1.2. Paginacja i sortowanie

Wszystkie listy zwracają standardową strukturę stronicowaną:

```json
{
  "count": 42,
  "next": "http://127.0.0.1:8000/api/v1/zasoby/?page=2&page_size=20",
  "previous": null,
  "results": []
}
```

- Parametr `page`: numer strony od `1`.
- Parametr `page_size`: domyślnie `20`, maksymalnie `100`.
- Parametr `ordering`: akceptuje wyłącznie jawną białą listę pól wskazaną przy danym endpoincie.

---

## 2. Uwierzytelnianie i role (`MD-02`)

### 2.1. Mechanizm poświadczeń

API obsługuje dwa mechanizmy oparte na istniejącym `AUTH_USER_MODEL` Django:
1. **`TokenAuthentication` (`rest_framework.authtoken`)** — mechanizm podstawowy dla aplikacji desktopowej PyQt. Token uzyskuje się przez `POST /api/v1/auth/login/` i przesyła w nagłówku `Authorization: Token <TOKEN_UZYTKOWNIKA>`.
2. **`SessionAuthentication`** — wsparcie dla zalogowanej sesji webowej Django.

Zasady bezpieczeństwa:
- Wylogowanie przez `POST /api/v1/auth/logout/` usuwa token z bazy po stronie serwera. Próba dalszego użycia usuniętego tokenu kończy się błędem `401`.
- Konto z ustawionym `is_active=False` nie może się zalogować i nie przechodzi weryfikacji istniejącego tokenu ani sesji.
- Serwer zawsze ustala tożsamość z `request.user`. Przesłanie `uzytkownik`, `uzytkownik_id`, `rola`, `groups`, `is_staff` lub `is_superuser` w żądaniach tworzenia lub edycji jest odrzucane.

### 2.2. Role biznesowe

Role pochodzą bezpośrednio ze wspólnego modułu `katalog/roles.py` i są przechowywane w grupach Django (`auth_group`):

| Kod roli | Etykieta | Zakres dostępu w API |
|---|---|---|
| `student` | Student | Katalog aktywnych zasobów, sprawdzanie dostępności, składanie, edycja i anulowanie własnych rezerwacji, własna historia |
| `pracownik` | Pracownik | Zakres rezerwacyjny analogiczny do studenta |
| `obsluga` | Obsługa | Podgląd zatwierdzonych rezerwacji sprzętu, rejestracja wydań i zwrotów, lista otwartych i opóźnionych wypożyczeń, historia sprzętu oraz własne rezerwacje |
| `administrator` | Administrator | Pełny dostęp: zarządzanie zasobami, kolejka i podejmowanie decyzji, podgląd wszystkich rezerwacji, wypożyczeń i historii |

Flaga `is_staff=True` bez przypisanej grupy `administrator` i bez `is_superuser=True` **nie nadaje** uprawnień administratora biznesowego.

---

## 3. Jednolity format błędów (`MD-07`)

Każda odpowiedź błędu zwracana przez `/api/v1/` ma stałą strukturę JSON:

```json
{
  "kod": "KOLIZJA_TERMINU",
  "komunikat": "Ten zasób jest już zarezerwowany w wybranym terminie. Wybierz inne godziny.",
  "bledy_pol": {}
}
```

Dla błędów walidacji pól słownik `bledy_pol` mapuje nazwę pola na listę komunikatów:

```json
{
  "kod": "BLAD_WALIDACJI",
  "komunikat": "Odrzucenie rezerwacji wymaga podania uzasadnienia.",
  "bledy_pol": {
    "uzasadnienie": [
      "Podaj uzasadnienie odrzucenia rezerwacji."
    ]
  }
}
```

### Mapa kodów HTTP i kodów maszynowych

| Status HTTP | Kod maszynowy | Źródło i znaczenie |
|---|---|---|
| `400` | `BLAD_WALIDACJI` | Niepoprawne pola wejściowe, naiwna data bez strefy, brak uzasadnienia, próba przesłania pola chronionego, `BladWalidacjiRezerwacji` |
| `401` | `BRAK_UWIERZYTELNIENIA` | Brak nagłówka `Authorization`, nieważny lub unieważniony token, wygasła sesja |
| `401` | `NIEPOPRAWNE_DANE_LOGOWANIA` | Błędny login lub hasło w `/api/v1/auth/login/` |
| `403` | `KONTO_NIEAKTYWNE` | Próba logowania lub operacji na zablokowanym koncie (`is_active=False`) |
| `403` | `BRAK_UPRAWNIEN` | Niewłaściwa rola lub próba dostępu do cudzej rezerwacji (`BladUprawnienRezerwacji`, `PermissionDenied`) |
| `404` | `NIE_ZNALEZIONO` | Wskazany zasób, rezerwacja lub wypożyczenie nie istnieje |
| `405` | `NIEDOZWOLONA_METODA` | Nieobsługiwana metoda HTTP dla danego adresu |
| `409` | `KOLIZJA_TERMINU` | Nakładający się termin w `Rezerwacja` lub naruszenie ograniczenia `rezerwacja_bez_kolizji` (`BladKolizjiTerminu`) |
| `409` | `KONFLIKT_STANU`, `POWTORZONA_DECYZJA`, `NIEPOPRAWNY_STATUS`, `REZERWACJA_ROZPOCZETA`, `REZERWACJA_WYDANA` | Operacja niedozwolona dla bieżącego stanu obiektu (`BladStanRezerwacji`) |
| `501` | `MODUL_WYPOZYCZEN_NIEDOSTEPNY` | Operacja wymagająca niescalonego jeszcze modułu wypożyczeń Mateusza Perkowskiego |
| `503` | `BLAD_WSPOLBIEZNOSCI` | Wyczerpanie ponowień po zakleszczeniu PostgreSQL `SQLSTATE 40P01` (`BladPrzejsciowyBazy`) |
| `500` | `BLAD_WEWNETRZNY` | Nieoczekiwany błąd serwera bez ujawniania tracebacków, zapytań SQL ani sekretów |

---

## 4. Katalog endpointów

### 4.1. Uwierzytelnianie i profil

#### `POST /api/v1/auth/rejestracja/`
- **Dostęp:** publiczny.
- **Zasady:** tworzy aktywne konto z domyślną rolą `student`, sprawdza unikalność adresu e-mail bez rozróżniania wielkości liter, rejestruje zdarzenie `ZMIANA_KONTA`. Przesłanie pól `rola`, `groups`, `is_staff`, `is_superuser`, `is_active` zwraca `400`.
- **Żądanie:**
  ```json
  {
    "username": "anna_nowak",
    "first_name": "Anna",
    "last_name": "Nowak",
    "email": "anna.nowak@uczelnia.pl",
    "password": "BezpieczneHaslo2026!",
    "password_confirm": "BezpieczneHaslo2026!"
  }
  ```
- **Odpowiedź `201 Created`:**
  ```json
  {
    "id": 7,
    "username": "anna_nowak",
    "first_name": "Anna",
    "last_name": "Nowak",
    "email": "anna.nowak@uczelnia.pl",
    "rola": "student",
    "rola_etykieta": "Student",
    "aktywny": true
  }
  ```

#### `POST /api/v1/auth/login/`
- **Dostęp:** publiczny.
- **Żądanie:**
  ```json
  {
    "username": "obsluga_demo",
    "password": "HASLO_UZYTKOWNIKA"
  }
  ```
- **Odpowiedź `200 OK`:**
  ```json
  {
    "token": "<TOKEN_UZYTKOWNIKA>",
    "uzytkownik": {
      "id": 4,
      "username": "obsluga_demo",
      "first_name": "Piotr",
      "last_name": "Techniczny",
      "email": "obsluga@uczelnia.pl",
      "rola": "obsluga",
      "rola_etykieta": "Obsługa",
      "aktywny": true
    }
  }
  ```
- **Błędy:** `401 NIEPOPRAWNE_DANE_LOGOWANIA`, `403 KONTO_NIEAKTYWNE`.

#### `POST /api/v1/auth/logout/`
- **Dostęp:** zalogowany użytkownik.
- **Działanie:** przy uwierzytelnieniu tokenem usuwa bieżący token z tabeli `authtoken_token` bez naruszania sesji przeglądarki; przy uwierzytelnieniu sesją Django (`SessionAuthentication`) zamyka sesję webową.
- **Odpowiedź:** `204 No Content`.

#### `GET /api/v1/auth/me/`
- **Dostęp:** zalogowany użytkownik.
- **Odpowiedź `200 OK`:** obiekt `uzytkownik` jak w odpowiedzi logowania.

---

### 4.2. Katalog zasobów i dostępność (`MD-04`, `F03`–`F05`)

#### `GET /api/v1/zasoby/`
- **Dostęp:** zalogowany użytkownik.
- **Logika:** wywołuje `katalog.services.filtruj_zasoby`.
- **Parametry query:**
  - `typ`: `SALA` lub `SPRZET`
  - `lokalizacja`: fragment lokalizacji
  - `fraza`: fragment nazwy, opisu lub pól szczegółowych zasobu
  - `stan_aktywnosci`: `aktywne` | `nieaktywne` | `wszystkie` (parametr działa wyłącznie dla administratora; pozostali użytkownicy widzą wyłącznie aktywne zasoby)
  - `dostepny_od`, `dostepny_do`: daty ISO 8601 ze strefą czasową (należy podać obie jednocześnie, `dostepny_od < dostepny_do`)
  - `tylko_wolne`: `true` | `false` (dla `true` wymagane jest jednoczesne podanie `dostepny_od` i `dostepny_do`)
  - `ordering`: `nazwa`, `-nazwa`, `lokalizacja`, `-lokalizacja`, `typ`, `-typ`
  - `page`, `page_size`
- **Przykład elementu w `results`:**
  ```json
  {
    "id": 1,
    "nazwa": "Projektor P01",
    "typ": "SPRZET",
    "typ_etykieta": "Sprzęt",
    "lokalizacja": "Magazyn A",
    "opis": "Projektor Full HD z kablem HDMI",
    "aktywny": true,
    "dostepny_w_przedziale": true,
    "szczegoly": null
  }
  ```

#### `GET /api/v1/zasoby/<id>/`
- **Dostęp:** zalogowany użytkownik (nieaktywny zasób widoczny tylko dla administratora; dla pozostałych `404`).
- **Odpowiedź `200 OK`:** pola zasobu oraz pole `nadchodzace_zajete_przedzialy` zawierające listę przyszłych zajętych okien (`poczatek`, `koniec`, `status` — bez danych osobowych autorów dla ról innych niż administrator).

#### `GET /api/v1/zasoby/<id>/dostepnosc/?od=<ISO>&do=<ISO>`
- **Dostęp:** zalogowany użytkownik.
- **Logika:** wywołuje `katalog.services.znajdz_kolidujace_rezerwacje`.
- **Odpowiedź `200 OK`:**
  ```json
  {
    "zasob_id": 1,
    "zasob_nazwa": "Projektor P01",
    "zasob_aktywny": true,
    "od": "2026-12-15T10:00:00+01:00",
    "do": "2026-12-15T12:00:00+01:00",
    "dostepny": true,
    "charakter_orientacyjny": true,
    "komunikat": "Wynik ma charakter orientacyjny. Ostateczna weryfikacja kolizji następuje w bazie PostgreSQL podczas zapisu.",
    "kolidujace_przedzialy": []
  }
  ```

#### `POST /api/v1/zasoby/` oraz `PATCH /api/v1/zasoby/<id>/` (`F03`)
- **Dostęp:** wyłącznie `administrator`.
- **Działanie:** tworzy, edytuje lub dezaktywuje zasób w transakcji wraz z wpisem `ZMIANA_ZASOBU` w `ZdarzenieHistorii`.
- **Przy dezaktywacji (`aktywny: false`):** zachowuje historię oraz zwraca w odpowiedzi pole `ostrzezenie_przyszle_rezerwacje` z liczbą przyszłych rezerwacji blokujących wymagających rozstrzygnięcia i komunikatem dla administratora.

---

### 4.3. Rezerwacje (`MD-04`, `F06`–`F08`, `F11`)

#### `GET /api/v1/rezerwacje/`
- **Dostęp:** zalogowany użytkownik.
- **Widoczność:**
  - `student`, `pracownik`, `obsluga`: wyłącznie własne rezerwacje (`uzytkownik=request.user`). Dla obsługi lista zatwierdzonych rezerwacji sprzętu innych osób znajduje się pod osobnym endpointem `/api/v1/obsluga/rezerwacje/`.
  - `administrator`: wszystkie rezerwacje; opcjonalny filtr `?tylko_moje=true`.
- **Parametry query:** `status`, `zasob_id`, `od`, `do`, `uzytkownik_id` (tylko administrator), `ordering` (`poczatek`, `-poczatek`, `utworzono`, `-utworzono`), `page`, `page_size`.

#### `POST /api/v1/rezerwacje/`
- **Dostęp:** zalogowany użytkownik.
- **Logika:** wywołuje `katalog.services.utworz_rezerwacje`. Właściciel pochodzi wyłącznie z `request.user`, status początkowy to zawsze `OCZEKUJACA`.
- **Żądanie:**
  ```json
  {
    "zasob_id": 1,
    "poczatek": "2026-12-15T10:00:00+01:00",
    "koniec": "2026-12-15T12:00:00+01:00",
    "cel": "Prezentacja projektu zespołowego"
  }
  ```
- **Odpowiedź `201 Created`:**
  ```json
  {
    "id": 15,
    "zasob": {
      "id": 1,
      "nazwa": "Projektor P01",
      "typ": "SPRZET",
      "typ_etykieta": "Sprzęt",
      "lokalizacja": "Magazyn A",
      "aktywny": true
    },
    "uzytkownik": {
      "id": 2,
      "username": "student_demo",
      "first_name": "Jan",
      "last_name": "Kowalski",
      "email": "student@uczelnia.pl",
      "rola": "student",
      "rola_etykieta": "Student"
    },
    "poczatek": "2026-12-15T10:00:00+01:00",
    "koniec": "2026-12-15T12:00:00+01:00",
    "cel": "Prezentacja projektu zespołowego",
    "status": "OCZEKUJACA",
    "status_etykieta": "Oczekująca",
    "decydent": null,
    "data_decyzji": null,
    "uzasadnienie_odrzucenia": "",
    "utworzono": "2026-12-09T10:15:00+01:00",
    "mozna_modyfikowac": true,
    "sprzet_wydany": false
  }
  ```
- **Typowe błędy:** `400 BLAD_WALIDACJI`, `409 KOLIZJA_TERMINU`, `503 BLAD_WSPOLBIEZNOSCI`.

#### `GET /api/v1/rezerwacje/<id>/`
- **Dostęp:** właściciel, `administrator` lub `obsluga` dla rezerwacji zasobu typu `SPRZET`. Cudze zgłoszenie dla studenta lub pracownika zwraca `403 BRAK_UPRAWNIEN`.

#### `PATCH /api/v1/rezerwacje/<id>/`
- **Dostęp:** wyłącznie właściciel rezerwacji.
- **Logika:** wywołuje `katalog.services.edytuj_rezerwacje`.
- **Dozwolone pola:** `zasob_id`, `poczatek`, `koniec`, `cel`. Przesłanie `status`, `uzytkownik`, `uzytkownik_id`, `decydent`, `data_decyzji` lub `uzasadnienie_odrzucenia` kończy się błędem `400`.
- **Odpowiedź `200 OK`:** obiekt rezerwacji rozszerzony o pole `"wymaga_ponownego_zatwierdzenia": true|false`.
- **Typowe błędy:** `403 BRAK_UPRAWNIEN`, `409 KOLIZJA_TERMINU`, `409 NIEPOPRAWNY_STATUS`, `409 REZERWACJA_ROZPOCZETA`, `409 REZERWACJA_WYDANA`.

#### `POST /api/v1/rezerwacje/<id>/anuluj/`
- **Dostęp:** wyłącznie właściciel rezerwacji.
- **Logika:** wywołuje `katalog.services.anuluj_rezerwacje`.
- **Odpowiedź `200 OK`:** zaktualizowany obiekt rezerwacji ze statusem `ANULOWANA`.

#### `GET /api/v1/rezerwacje/<id>/historia/`
- **Dostęp:** weryfikowany przez `katalog.historia.pobierz_historie_rezerwacji` (właściciel, administrator, obsługa dla sprzętu).
- **Odpowiedź `200 OK`:** stronicowana lista zdarzeń `ZdarzenieHistorii`.

---

### 4.4. Decyzje administratora (`MD-05`, `F09`, `F10`)

#### `GET /api/v1/decyzje/`
- **Dostęp:** wyłącznie `administrator`.
- **Parametry query:**
  - `status`: domyślnie `OCZEKUJACA`; można podać `ZATWIERDZONA`, `ODRZUCONA`, `ANULOWANA` lub `wszystkie`
  - `tylko_nieaktywne_zasoby`: `true` | `false` (wyłapuje przyszłe rezerwacje na dezaktywowanych zasobach)
  - `zasob_id`, `ordering` (domyślnie `poczatek`), `page`, `page_size`

#### `POST /api/v1/rezerwacje/<id>/zatwierdz/`
- **Dostęp:** wyłącznie `administrator`.
- **Logika:** wywołuje `katalog.services.zatwierdz_rezerwacje`. Czas i decydenta ustawia serwer.
- **Odpowiedź `200 OK`:** obiekt rezerwacji ze statusem `ZATWIERDZONA`, uzupełnionym `decydent` i `data_decyzji`.
- **Typowe błędy:** `403 BRAK_UPRAWNIEN`, `409 POWTORZONA_DECYZJA`, `409 NIEPOPRAWNY_STATUS`, `409 REZERWACJA_ROZPOCZETA`, `400 BLAD_WALIDACJI` (dla dezaktywowanego zasobu).

#### `POST /api/v1/rezerwacje/<id>/odrzuc/`
- **Dostęp:** wyłącznie `administrator`.
- **Logika:** wywołuje `katalog.services.odrzuc_rezerwacje`. Zwalnia termin w `ExclusionConstraint`.
- **Żądanie:**
  ```json
  {
    "uzasadnienie": "Zasób skierowano na obowiązkowy przegląd techniczny."
  }
  ```
- **Odpowiedź `200 OK`:** obiekt rezerwacji ze statusem `ODRZUCONA`, wypełnionym `uzasadnienie_odrzucenia`, `decydent` i `data_decyzji`.

---

### 4.5. Obsługa, wypożyczenia i historia (`MD-06`, `F12`–`F14`)

> **Zależność zespołowa:** tabela `Wypozyczenie` oraz funkcje fizycznego wydania i zwrotu sprzętu należą do zakresu Mateusza Perkowskiego (`feature/wypozyczenia-historia`) i nie zostały jeszcze scalone do repozytorium. Endpointy odczytu zatwierdzonych rezerwacji sprzętu i historii działają na obecnym schemacie, natomiast operacje wymagające modelu `Wypozyczenie` mają gotowy kontrakt, kontrolę uprawnień, walidację danych i adapter zwracający `501 Not Implemented` z kodem `MODUL_WYPOZYCZEN_NIEDOSTEPNY` do czasu scalenia modułu wypożyczeń.

#### `GET /api/v1/obsluga/rezerwacje/` — **aktywny**
- **Dostęp:** wyłącznie `obsluga` oraz `administrator`.
- **Działanie:** zwraca wyłącznie rezerwacje zasobów typu `SPRZET` ze statusem `ZATWIERDZONA` (rezerwacje sal nigdy nie pojawiają się na tej liście).
- **Parametry query:**
  - `fraza`: wyszukiwanie po nazwie zasobu, lokalizacji, celu lub danych rezerwującego
  - `tylko_niewydane`: `true` | `false`
  - `od`, `do`: filtrowanie zakresu terminów ISO 8601 ze strefą
  - `ordering`: domyślnie `poczatek`, dopuszczalne `-poczatek`, `koniec`, `-koniec`
  - `page`, `page_size`
- **Przykład elementu w `results`:**
  ```json
  {
    "id": 15,
    "zasob": {
      "id": 1,
      "nazwa": "Projektor P01",
      "typ": "SPRZET",
      "typ_etykieta": "Sprzęt",
      "lokalizacja": "Magazyn A",
      "aktywny": true
    },
    "egzemplarz_sprzetu": null,
    "uzytkownik": {
      "id": 2,
      "username": "student_demo",
      "first_name": "Jan",
      "last_name": "Kowalski",
      "email": "student@uczelnia.pl",
      "rola": "student",
      "rola_etykieta": "Student"
    },
    "poczatek": "2026-12-15T10:00:00+01:00",
    "koniec": "2026-12-15T12:00:00+01:00",
    "cel": "Prezentacja projektu zespołowego",
    "status": "ZATWIERDZONA",
    "status_etykieta": "Zatwierdzona",
    "sprzet_wydany": false,
    "wypozyczenie_id": null
  }
  ```

#### `GET /api/v1/historia/` — **aktywny**
- **Dostęp:** zalogowany użytkownik, z filtrowaniem widoczności po stronie serwera:
  - `administrator`: wszystkie zdarzenia,
  - `obsluga`: zdarzenia powiązane z zasobami typu `SPRZET` oraz operacjami `WYDANIE_SPRZETU` i `ZWROT_SPRZETU`,
  - `student` i `pracownik`: wyłącznie zdarzenia dotyczące własnych rezerwacji lub własnego konta.
- **Parametry query:** `rodzaj_operacji`, `rezerwacja_id`, `zasob_id`, `od`, `do`, `ordering` (domyślnie `-czas`), `page`, `page_size`.
- **Przykład elementu w `results`:**
  ```json
  {
    "id": 42,
    "rodzaj_operacji": "ZATWIERDZENIE_REZERWACJI",
    "rodzaj_operacji_etykieta": "Zatwierdzenie rezerwacji",
    "czas": "2026-12-09T11:00:00+01:00",
    "opis": "Zatwierdzono rezerwację zasobu „Projektor P01”.",
    "wykonawca": {
      "id": 1,
      "username": "admin_demo",
      "first_name": "Marta",
      "last_name": "Admin",
      "email": "admin@uczelnia.pl",
      "rola": "administrator",
      "rola_etykieta": "Administrator"
    },
    "rezerwacja_id": 15,
    "zasob_id": 1,
    "zasob_nazwa": "Projektor P01",
    "dotyczy_uzytkownika_id": 2
  }
  ```

#### `POST /api/v1/rezerwacje/<id>/wydaj/` — **adapter pod moduł MP (`501` przed scaleniem)**
- **Dostęp:** wyłącznie `obsluga` oraz `administrator`.
- **Żądanie:**
  ```json
  {
    "uwagi_wydania": "Sprzęt sprawny, wydano z kablem HDMI i pilotem.",
    "numer_inwentarzowy": "INV-P01"
  }
  ```
- **Walidacja wstępna przed wywołaniem logiki MP:** weryfikacja roli, istnienia rezerwacji (`404`), typu `SPRZET` (`400` dla sali), statusu `ZATWIERDZONA` (`409`).
- **Docelowa odpowiedź po scaleniu MP:** `201 Created` z obiektem wypożyczenia.
- **Bieżąca odpowiedź przed scaleniem MP:** `501 Not Implemented`:
  ```json
  {
    "kod": "MODUL_WYPOZYCZEN_NIEDOSTEPNY",
    "komunikat": "Operacja wydania sprzętu wymaga scalenia modułu wypożyczeń (Mateusz Perkowski).",
    "bledy_pol": {}
  }
  ```

#### `GET /api/v1/wypozyczenia/` oraz `GET /api/v1/wypozyczenia/<id>/` — **adapter pod moduł MP (`501` przed scaleniem)**
- **Dostęp:** zalogowany użytkownik (`student`/`pracownik` wyłącznie własne, `obsluga`/`administrator` wszystkie).
- **Parametry query (docelowe):** `stan` (`otwarte` | `opoznione` | `zwrocone` | `wszystkie`), `zasob_id`, `rezerwacja_id`, `fraza`, `page`, `page_size`.
- **Docelowy kształt obiektu wypożyczenia:**
  ```json
  {
    "id": 5,
    "rezerwacja_id": 15,
    "zasob": {
      "id": 1,
      "nazwa": "Projektor P01",
      "typ": "SPRZET",
      "lokalizacja": "Magazyn A"
    },
    "egzemplarz_sprzetu": {
      "numer_inwentarzowy": "INV-P01",
      "model": "Epson EB-X06",
      "stan_techniczny": "SPRAWNY"
    },
    "uzytkownik": { "...": "..." },
    "wydal": { "...": "..." },
    "przyjal": null,
    "data_wydania": "2026-12-15T09:55:00+01:00",
    "data_zwrotu": null,
    "planowany_koniec_rezerwacji": "2026-12-15T12:00:00+01:00",
    "otwarte": true,
    "opoznione": false,
    "uwagi_wydania": "Sprzęt sprawny, wydano z kablem HDMI i pilotem.",
    "uwagi_zwrotu": ""
  }
  ```
- **Bieżąca odpowiedź przed scaleniem MP:** `501 Not Implemented` z kodem `MODUL_WYPOZYCZEN_NIEDOSTEPNY`.

#### `POST /api/v1/wypozyczenia/<id>/zwrot/` — **adapter pod moduł MP (`501` przed scaleniem)**
- **Dostęp:** wyłącznie `obsluga` oraz `administrator`.
- **Żądanie:**
  ```json
  {
    "uwagi_zwrotu": "Zwrócono kompletny zestaw bez uszkodzeń.",
    "stan_techniczny": "SPRAWNY"
  }
  ```
- **Docelowa odpowiedź po scaleniu MP:** `200 OK` ze zaktualizowanym obiektem wypożyczenia oraz czasem zwrotu ustalonym przez serwer.
- **Bieżąca odpowiedź przed scaleniem MP:** `501 Not Implemented` z kodem `MODUL_WYPOZYCZEN_NIEDOSTEPNY`.

---

### 4.6. Specyfikacja OpenAPI (`MD-08`)

- `GET /api/v1/schema/` — wygenerowany schemat OpenAPI 3.1 z rzeczywistych widoków i serializerów (`drf-spectacular`).
- `GET /api/v1/docs/` — interaktywna dokumentacja Swagger UI dostępna w środowisku lokalnym.
- Statyczna kopia schematu jest przechowywana w repozytorium w pliku `kontekst/openapi.yaml`.

---

## 5. Historia ustaleń

| Data | Autor | Opis |
|---|---|---|
| 2026-12-09 | Mateusz Drewnowski | Pierwsza wersja kontraktu `/api/v1/` dla integracji z webem, modułem wypożyczeń i klientem PyQt. |
