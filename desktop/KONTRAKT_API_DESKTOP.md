# UniBook — wymagania desktopu wobec API

Autor: Mikołaj Malinowski. Data: 8 grudnia 2026.

**Status: propozycja do uzgodnienia z Mateuszem Drewnowskim (MD-01) i Mateuszem Perkowskim (reguły wydań i zwrotów).** Dokument nie opisuje istniejącego API. W repozytorium nie ma jeszcze endpointów `/api/v1/`. Klient desktopowy i serwer testowy `desktop/mock_api` są zgodne z tym opisem. Po zatwierdzeniu ostatecznego kontraktu zmiany nazw pól wprowadza się w `desktop/unibook_desktop/api/modele.py` i `klient.py`.

## Zasady ogólne

- Prefiks: `/api/v1/`. Adres jest konfigurowalny w desktopie.
- JSON w UTF-8.
- Daty w ISO 8601 ze strefą czasową, np. `2026-12-09T10:00:00+01:00`. Desktop odrzuca daty bez strefy i wyświetla czas w Europe/Warsaw.
- Uwierzytelnianie: nagłówek `Authorization: Token <token>` (np. DRF TokenAuthentication). Token tylko w pamięci programu.
- Użytkownika, wykonawcę operacji i czas operacji ustala serwer. Desktop ich nie wysyła.
- Role w odpowiedzi jako lista kodów: `STUDENT`, `PRACOWNIK`, `ADMINISTRATOR`, `OBSLUGA`. Desktop wpuszcza konta z rolą `OBSLUGA` lub `ADMINISTRATOR`. Backend i tak sprawdza uprawnienia każdego żądania.

## Format błędu

```json
{"kod": "juz_wydano", "komunikat": "Sprzęt z tej rezerwacji został już wydany.", "pola": {}}
```

| HTTP | Znaczenie | Kody używane przez desktop |
|---|---|---|
| 400 | błąd walidacji, `pola` zawiera listy komunikatów | `walidacja` |
| 401 | brak lub wygaśnięcie tokenu; przy logowaniu błędne dane | `niezalogowany`, `sesja_wygasla`, `bledne_dane` |
| 403 | brak uprawnień; przy logowaniu konto nieaktywne | `brak_uprawnien`, `konto_nieaktywne` |
| 404 | brak obiektu lub strony | `nie_znaleziono` |
| 409 | konflikt stanu | `juz_wydano`, `juz_zwrocono`, `rezerwacja_niezatwierdzona`, `egzemplarz_wypozyczony`, `poza_czasem_odbioru`, `zasob_nie_jest_sprzetem`, `zasob_nieaktywny`, `stan_zmieniony` |
| 5xx | błąd serwera, bez tracebacku i SQL | — |

## Paginacja

Parametry `page` i `page_size` (desktop wysyła 20). Odpowiedź:

```json
{"count": 26, "next": "…?page=2", "previous": null, "results": [ … ]}
```

## Obiekty

**Osoba:** `id`, `username`, `imie`, `nazwisko`, `role` (lista).

**Zasób:** `id`, `nazwa`, `typ` (`SALA` / `SPRZET`), `lokalizacja`.

**Egzemplarz:** `id`, `numer_inwentarzowy`, `model`, `stan_techniczny` (`SPRAWNY` / `DO_PRZEGLADU` / `USZKODZONY`).

**Rezerwacja do obsługi:**

```json
{
  "id": 1, "status": "ZATWIERDZONA",
  "poczatek": "2026-12-09T10:00:00+01:00", "koniec": "2026-12-09T12:00:00+01:00",
  "cel": "Prezentacja", "uzytkownik": {Osoba}, "zasob": {Zasób}, "egzemplarz": {Egzemplarz},
  "wypozyczenie": null,
  "mozna_wydac": true, "powod_blokady": null
}
```

`wypozyczenie` po wydaniu: `{"id", "wydano", "zwrocono"}`. Pola `mozna_wydac` i `powod_blokady` liczy backend tą samą funkcją, która sprawdza wydanie. Desktop tylko je wyświetla.

**Wypożyczenie:**

```json
{
  "id": 3,
  "rezerwacja": {"id", "poczatek", "koniec", "uzytkownik": {Osoba}, "zasob": {Zasób}},
  "egzemplarz": {Egzemplarz},
  "termin_zwrotu": "…", "wydano": "…", "wydal": {Osoba}, "uwagi_wydania": "",
  "zwrocono": null, "przyjal": null, "uwagi_zwrotu": "", "stan_po_zwrocie": "",
  "opoznione": false
}
```

`termin_zwrotu` to koniec rezerwacji. `zwrocono` to rzeczywisty czas zwrotu. `opoznione` jest prawdziwe dla otwartego wypożyczenia po terminie.

**Zdarzenie historii:** `id`, `rodzaj` (`WYDANIE`, `ZWROT`, opcjonalnie rodzaje rezerwacji), `czas`, `opis`, `wykonawca` (Osoba), `rezerwacja_id`, `wypozyczenie_id`.

## Endpointy

| Metoda i adres | Opis | Odpowiedź |
|---|---|---|
| `POST auth/login/` `{"username", "password"}` | logowanie | 200 `{"token", "uzytkownik": Osoba}`; 401 `bledne_dane`; 403 `konto_nieaktywne` |
| `POST auth/logout/` | unieważnienie tokenu | 204 |
| `GET auth/me/` | bieżący użytkownik | 200 Osoba |
| `GET obsluga/rezerwacje/` | zatwierdzone rezerwacje **sprzętu**; sale i inne statusy są pomijane przez serwer | lista Rezerwacji |
| `GET obsluga/rezerwacje/{id}/` | szczegóły rezerwacji sprzętu | 200 Rezerwacja; 404 |
| `POST wypozyczenia/` `{"rezerwacja_id", "uwagi"}` + nagłówek `Idempotency-Key` | wydanie | 201 Wypożyczenie; ponowienie z tym samym kluczem 200 z tym samym obiektem; 409 |
| `GET wypozyczenia/` | wypożyczenia | lista Wypożyczeń |
| `GET wypozyczenia/{id}/` | szczegóły | 200 Wypożyczenie; 404 |
| `POST wypozyczenia/{id}/zwrot/` `{"uwagi", "stan_techniczny"}` + `Idempotency-Key` | zwrot | 200 Wypożyczenie; 409 `juz_zwrocono`; 400 bez uwag przy stanie innym niż `SPRAWNY` |
| `GET historia/` | zdarzenia, od najnowszych | lista Zdarzeń |

Filtry:

- `obsluga/rezerwacje/`: `szukaj` (osoba, sprzęt, numer inwentarzowy, numer rezerwacji), `od`, `do` (nakładanie się z terminem), `wydane=false` (bez rezerwacji już wydanych).
- `wypozyczenia/`: `otwarte=true|false`, `opoznione=true`, `szukaj`.
- `historia/`: `rodzaj`, `od`, `do`.

## Idempotencja i utrata odpowiedzi

Desktop generuje jeden klucz `Idempotency-Key` (UUID) na jedno okno wydania lub zwrotu. Jeżeli odpowiedź na zapis nie dotrze, desktop:

1. nie ponawia zapisu automatycznie,
2. pobiera `obsluga/rezerwacje/{id}/` lub `wypozyczenia/{id}/`,
3. pokazuje sukces tylko wtedy, gdy serwer potwierdza zapis,
4. w przeciwnym razie pozwala ponowić operację z tym samym kluczem.

Wymaganie wobec backendu: klucz zapisany razem z operacją w tej samej transakcji, w zakresie użytkownika i adresu. Nawet bez obsługi klucza unikalność jednego wypożyczenia na rezerwację (MP-02) chroni przed duplikatem, ale wtedy ponowienie kończy się kodem 409 `juz_wydano` zamiast 200.

## Sprawy do decyzji

1. Mechanizm tokenów i czas ich ważności (MD-02).
2. Okno czasu odbioru sprzętu. Serwer testowy przyjmuje od 30 minut przed początkiem do końca rezerwacji (do decyzji Mateusza Perkowskiego).
3. Czy administrator może wydawać i przyjmować sprzęt.
4. Lista stanów technicznych egzemplarza.
5. Czy `GET historia/` zwraca także zdarzenia rezerwacji i decyzji, czy tylko wydania i zwroty dla roli obsługi.
