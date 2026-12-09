# AL_2026_27_st_zespol_7 — UniBook

System rezerwacji sal i sprzętu na uczelni. W aplikacji webowej działają rejestracja i logowanie, obsługa ról użytkowników, katalog zasobów z filtrami i sprawdzaniem dostępności, formularz rezerwacji, edycja i anulowanie własnych zgłoszeń, historia operacji oraz panel decyzji administratora. Rezerwacje są zapisywane w PostgreSQL, gdzie ograniczenie bazodanowe blokuje nakładające się terminy tego samego zasobu, a warstwa serwisowa obsługuje współbieżne zapisy oraz ponowienia transakcji przy zakleszczeniu `40P01`.

## Zrealizowane funkcje

- Uruchamianie Django i PostgreSQL przez Docker Compose.
- Migracje kont, ról (`auth_group`), sesji, zasobów, rezerwacji, pól decyzji oraz historii operacji.
- Publiczna rejestracja zwykłego konta (`/accounts/rejestracja/`) z walidacją danych i automatycznym przypisaniem domyślnej roli `Student` (bez możliwości samodzielnego nadania roli uprzywilejowanej).
- Logowanie (`/accounts/login/`) oraz wylogowanie metodą `POST` z ochroną CSRF (`/accounts/logout/`).
- Mechanizm czterech ról biznesowych (`student`, `pracownik`, `administrator`, `obsluga`) oparty na wbudowanych grupach Django oraz blokowanie kont przez `is_active`.
- Wspólny szablon bazowy, responsywny układ, obsługa klawiatury, czytelne odznaki statusów i prezentacja godzin w strefie `Europe/Warsaw`.
- Katalog zasobów (`/zasoby/`) z filtrowaniem po typie (`Sala` / `Sprzęt`), lokalizacji i parametrach opisu, podglądem szczegółów zasobu (`/zasoby/<id>/`) oraz orientacyjnym sprawdzaniem wolnego przedziału czasu.
- Rezerwacja wybranego zasobu z początkiem, końcem i celem wykorzystania oraz automatycznym zapisem zdarzenia w historii.
- Edycja (`/rezerwacje/<id>/edytuj/`) i anulowanie (`/rezerwacje/<id>/anuluj/`) własnych przyszłych rezerwacji przed rozpoczęciem i przed fizycznym wydaniem sprzętu.
- Automatyczne skierowanie zatwierdzonej rezerwacji ponownie do akceptacji po zmianie jej terminu lub zasobu oraz zachowanie pierwotnych danych przy nieudanej edycji.
- Panel decyzji administratora (`/decyzje/` oraz `/decyzje/<id>/`): zatwierdzanie oraz odrzucanie z wymaganym uzasadnieniem, serwerowym zapisem osoby i czasu decyzji oraz ochroną przed duplikacją przy powtórnym wysłaniu.
- Lista własnych rezerwacji (`/moje-rezerwacje/`) oraz podgląd szczegółów i historii operacji (`/rezerwacje/<id>/`) z kontrolą własności po stronie backendu.
- Sprawdzanie kolizji w formularzu, ochrona w PostgreSQL przez `ExclusionConstraint` (`rezerwacja_bez_kolizji`) oraz ograniczone ponawianie całej transakcji przy przejściowym zakleszczeniu `SQLSTATE 40P01`.
- Automatyczne testy funkcjonalne, bezpieczeństwa (własność danych, role, CSRF, zakaz zmian przez `GET`) oraz testy współbieżności na PostgreSQL.

## Technologie

- Python 3.12 i Django 5.2.
- PostgreSQL 16 i sterownik `psycopg`.
- Szablony Django, semantyczny HTML5 i czysty CSS.
- Docker Compose.
- Rozszerzenie PostgreSQL `btree_gist` do ograniczenia wykluczającego rezerwacji.

Wspólna logika biznesowa rezerwacji, ról i historii została wydzielona do modułów `katalog/services.py`, `katalog/roles.py` oraz `katalog/historia.py`, aby mogła być bezpośrednio wykorzystywana również przez moduł REST API oraz obsługę wypożyczeń.

## Uruchomienie lokalne

Wymagany jest działający Docker Desktop lub Docker Engine z Docker Compose. Polecenia należy wykonywać w folderze repozytorium.

### Konfiguracja

Obok `compose.yaml` należy utworzyć plik `.env` z własnymi lokalnymi wartościami.

```dotenv
POSTGRES_DB=unibook
POSTGRES_USER=unibook
POSTGRES_PASSWORD=uzupelnij_lokalne_haslo
DJANGO_SECRET_KEY=uzupelnij_lokalny_klucz
```

Obraz aplikacji można zbudować, a losowy klucz wygenerować następująco.

```powershell
docker compose build web
docker compose run --rm --no-deps web python -c "import secrets; print(secrets.token_hex(32))"
```

Wygenerowany klucz należy wpisać do `.env`. Plik `.env` jest ignorowany przez Git.

### Start i migracje

```powershell
docker compose up -d --build
docker compose exec db pg_isready -U unibook -d unibook
```

Po komunikacie `accepting connections` należy wykonać migracje oraz sprawdzić konfigurację aplikacji.

```powershell
docker compose exec web python manage.py migrate
docker compose exec web python manage.py check
docker compose exec web python manage.py createsuperuser
```

Migracja `0002` włącza rozszerzenie `btree_gist` i tworzy ograniczenie `rezerwacja_bez_kolizji`, natomiast migracja `0003` dodaje pola decyzji administratora, tabelę `ZdarzenieHistorii` oraz cztery standardowe grupy ról (`student`, `pracownik`, `administrator`, `obsluga`).

### Przygotowanie ról i danych demonstracyjnych

Zwykłe konto studenta można zarejestrować bezpośrednio w przeglądarce pod adresem `http://localhost:8000/accounts/rejestracja/`. Zasoby oraz przypisanie ról (`administrator`, `pracownik`, `obsluga`, `student`) można skonfigurować pod adresem `http://localhost:8000/admin/` lub w powłoce Django.

Uruchomienie powłoki Django w PowerShellu:

```powershell
docker compose exec web python manage.py shell
```

Kod wykonywany wewnątrz powłoki Pythona (przykładowe zasoby oraz przypisanie roli administratora):

```python
from django.contrib.auth import get_user_model
from katalog.models import Zasob
from katalog.roles import Rola, zapewnij_grupy_rol

Zasob.objects.get_or_create(
    nazwa="Sala 101",
    defaults={"typ": Zasob.Typ.SALA, "lokalizacja": "Budynek A", "opis": "Sala wykładowa, 40 miejsc, HDMI", "aktywny": True},
)
Zasob.objects.get_or_create(
    nazwa="Projektor P01",
    defaults={"typ": Zasob.Typ.SPRZET, "lokalizacja": "Magazyn A", "opis": "Projektor przenośny FullHD", "aktywny": True},
)

User = get_user_model()
grupy = zapewnij_grupy_rol()
# Przypisanie roli biznesowej administratora istniejącemu kontu (np. utworzonemu przez createsuperuser):
admin_konto = User.objects.filter(is_superuser=True).first()
if admin_konto:
    admin_konto.groups.add(grupy[Rola.ADMINISTRATOR])
```

| Nazwa | Typ | Lokalizacja |
|---|---|---|
| Sala 101 | Sala | Budynek A |
| Projektor P01 | Sprzęt | Magazyn A |

## Najważniejsze adresy aplikacji webowej

- `http://localhost:8000/accounts/login/` — logowanie użytkownika.
- `http://localhost:8000/accounts/rejestracja/` — rejestracja konta studenta.
- `http://localhost:8000/zasoby/` — katalog zasobów, filtry i sprawdzanie dostępności przedziału czasu.
- `http://localhost:8000/zasoby/ID/` — szczegóły zasobu i nadchodzące zajęte terminy.
- `http://localhost:8000/zasoby/ID/rezerwuj/` — formularz nowej rezerwacji.
- `http://localhost:8000/moje-rezerwacje/` — lista własnych zgłoszeń, decyzji oraz dostępnych akcji.
- `http://localhost:8000/rezerwacje/ID/` — szczegóły zgłoszenia i historia operacji.
- `http://localhost:8000/rezerwacje/ID/edytuj/` — edycja własnej przyszłej rezerwacji.
- `http://localhost:8000/decyzje/` — panel decyzji administratora (lista oczekujących zgłoszeń oraz rozpatrywanie).
- `http://localhost:8000/admin/` — panel administracyjny Django (zarządzanie zasobami, rolami i aktywnością kont).

## Ochrona przed kolizjami i obsługa współbieżności

Termin blokują rezerwacje w statusach `Oczekująca` oraz `Zatwierdzona`. Statusy `Odrzucona` i `Anulowana` zwalniają termin. Ograniczenie `rezerwacja_bez_kolizji` porównuje identyfikator zasobu i przedział czasu `[początek, koniec)`, co dopuszcza rezerwacje sąsiadujące ze sobą na styku godzin.

Wszystkie operacje zmieniające stan (`utworz_rezerwacje`, `edytuj_rezerwacje`, `anuluj_rezerwacje`, `zatwierdz_rezerwacje`, `odrzuc_rezerwacje`) wykonują zapis danych biznesowych i wpisu historii w jednej transakcji atomowej. W przypadku wykrycia przez PostgreSQL przejściowego zakleszczenia (`SQLSTATE 40P01`) cała transakcja jest wycofywana i ponawiana ograniczoną liczbę razy w nowej transakcji, bez duplikowania decyzji ani zdarzeń historii.

## Uruchomienie testów automatycznych

Pełny zestaw testów automatycznych (wymagający bazy PostgreSQL ze względu na `ExclusionConstraint` oraz testy współbieżności `TransactionTestCase`) uruchamia się poleceniem:

```powershell
docker compose exec web python manage.py test -v 2
```

Szczegółowy opis modułu webowego oraz kontrakt funkcji przekazanych do integracji z API znajdują się w pliku `kontekst/DOKUMENTACJA_WEB_PAULA.md`.

## REST API i klient desktopowy PyQt6

- **REST API (`/api/v1/`):** dokumentacja endpointów, uwierzytelniania tokenowego i ról znajduje się w `kontekst/KONTRAKT_API.md` oraz `kontekst/DOKUMENTACJA_API_MATEUSZ_D.md` (Swagger UI pod `http://127.0.0.1:8000/api/v1/docs/`).
- **Klient desktopowy (`desktop/`):** aplikacja PyQt6 dla obsługi wydań i zwrotów sprzętu uruchamiana osobno na Windows (`desktop/README.md`). Klient jest zgodny z kontraktem `/api/v1/` (logowanie tokenem, lista zatwierdzonych rezerwacji sprzętu, historia) oraz zawiera pomocniczy serwer demonstracyjny `desktop/mock_api` do prezentacji pełnego cyklu wydania i zwrotu do czasu scalenia modułu wypożyczeń.
