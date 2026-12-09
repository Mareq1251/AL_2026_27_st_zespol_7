# Dokumentacja modułu REST API, uwierzytelniania i kontroli dostępu (`MD-01` – `MD-10`)

Autor modułu: Mateusz Drewnowski  
Gałąź robocza: `feature/api`  
Data opracowania: 9 grudnia 2026

Dokument opisuje wdrożoną warstwę REST API systemu UniBook pod prefiksem `/api/v1/`, sposób uwierzytelniania, integrację ze wspólną logiką biznesową, wyniki testów na bazie PostgreSQL oraz jawnie wyodrębnione punkty oczekiwania na moduł wypożyczeń.

---

## 1. Architektura i pliki modułu

Moduł API działa w tym samym projekcie Django i na tej samej bazie PostgreSQL co aplikacja webowa, bez usuwania ani zmiany dotychczasowych adresów webowych. Wszystkie operacje domenowe rezerwacji, decyzji, katalogu i ról są delegowane do wspólnej warstwy w `katalog/`:

- `katalog/roles.py` — role biznesowe `student`, `pracownik`, `administrator`, `obsluga` oparte na grupach `auth_group`.
- `katalog/services.py` — wspólne funkcje biznesowe, transakcje z obsługą zakleszczenia `SQLSTATE 40P01` oraz wyjątki domenowe.
- `katalog/historia.py` — wspólna rejestracja i odczyt `ZdarzenieHistorii`.

### Pliki utworzone i zmodyfikowane

- `requirements.txt` — dodano `djangorestframework>=3.15.2,<3.17` oraz `drf-spectacular>=0.28.0,<0.30`.
- `config/settings.py` — dodano aplikacje `rest_framework`, `rest_framework.authtoken`, `drf_spectacular`, `api` oraz konfigurację `REST_FRAMEWORK` i `SPECTACULAR_SETTINGS`.
- `config/urls.py` — podpięto prefiks `/api/v1/` bez modyfikacji istniejących ścieżek webowych.
- `api/authentication.py` — `AktywnyTokenAuthentication` oraz rozszerzenie schematu OpenAPI `TokenAuth`.
- `api/permissions.py` — klasy uprawnień `CzyAktywnyZalogowany`, `CzyAdministratorAPI`, `CzyObslugaLubAdministratorAPI`.
- `api/exceptions.py` — centralny handler `unibook_exception_handler` mapujący wyjątki domenowe i DRF na jednolity format JSON `{kod, komunikat, bledy_pol}` bez ujawniania tracebacków, SQL ani sekretów.
- `api/pagination.py` — stronicowanie `UniBookPageNumberPagination` i pomocnik schematu OpenAPI.
- `api/fields.py` — walidacja strefowych dat ISO 8601 z odrzucaniem dat naiwnych.
- `api/auth_serializers.py`, `api/auth_views.py` — `/auth/rejestracja/`, `/auth/login/`, `/auth/logout/`, `/auth/me/`.
- `api/serializers.py`, `api/views.py` — zasoby, dostępność, zarządzanie zasobami przez administratora, rezerwacje i decyzje.
- `api/obsluga_views.py`, `api/wypozyczenia_adapter.py` — aktywne endpointy `/obsluga/rezerwacje/` i `/historia/` oraz adapter pod moduł wypożyczeń Mateusza Perkowskiego.
- `api/urls.py` — pełny routing `/api/v1/` wraz z `/api/v1/schema/` i `/api/v1/docs/`.
- `api/tests.py` — zestaw 17 testów automatycznych na PostgreSQL.
- `kontekst/KONTRAKT_API.md` — pełny kontrakt HTTP/JSON dla zespołu i aplikacji desktopowej PyQt.
- `kontekst/openapi.yaml` — wygenerowana i zwalidowana specyfikacja OpenAPI 3.1.0.

---

## 2. Dane do integracji dla aplikacji desktopowej PyQt (Mikołaj Malinowski)

- **Lokalny adres bazowy API:** `http://127.0.0.1:8000/api/v1/`
- **Kontrakt i przykłady JSON:** `kontekst/KONTRAKT_API.md`
- **Specyfikacja maszynowa OpenAPI:** `kontekst/openapi.yaml` oraz żywe adresy:
  - `http://127.0.0.1:8000/api/v1/schema/`
  - `http://127.0.0.1:8000/api/v1/docs/`
- **Uwierzytelnianie desktopu:**
  1. Wysłać `POST /api/v1/auth/login/` z `{"username": "...", "password": "..."}`.
  2. Odczytać pole `token` z odpowiedzi oraz rolę w `uzytkownik.rola`.
  3. Do kolejnych żądań dołączać nagłówek `Authorization: Token <TOKEN_UZYTKOWNIKA>`.
  4. Przy wylogowaniu wywołać `POST /api/v1/auth/logout/` — token zostaje usunięty z bazy po stronie serwera.
- Klient desktopowy nie łączy się z bazą PostgreSQL i nie wymaga znajomości struktury tabel.

---

## 3. Uruchomienie środowiska, migracje i przygotowanie kont

### Komendy w PowerShellu (Docker Compose)

```powershell
docker compose up -d --build
docker compose exec web python manage.py migrate
docker compose exec web python manage.py check
docker compose exec web python manage.py test -v 2
```

Migracja dodaje wyłącznie wbudowane tabele aplikacji `rest_framework.authtoken`. Istniejące migracje `katalog` (`0001`–`0003`) oraz zapisane rekordy pozostają nienaruszone.

### Regeneracja specyfikacji OpenAPI w PowerShellu

```powershell
docker compose exec web python manage.py spectacular --validate --file kontekst/openapi.yaml
```

### Przygotowanie kont i ról demonstracyjnych

1. Uruchomić powłokę Django w PowerShellu:

```powershell
docker compose exec web python manage.py shell
```

2. W powłoce Pythona utworzyć konta testowe z rolami `administrator`, `obsluga`, `pracownik` i `student` (hasła nadać wyłącznie lokalnie):

```python
from django.contrib.auth import get_user_model
from katalog.roles import Rola, zapewnij_grupy_rol

User = get_user_model()
grupy = zapewnij_grupy_rol()

konta = [
    ("admin_demo", "admin@uczelnia.pl", "Marta", "Admin", Rola.ADMINISTRATOR, True),
    ("obsluga_demo", "obsluga@uczelnia.pl", "Piotr", "Techniczny", Rola.OBSLUGA, False),
    ("pracownik_demo", "pracownik@uczelnia.pl", "Anna", "Dydaktyczna", Rola.PRACOWNIK, False),
    ("student_demo", "student@uczelnia.pl", "Jan", "Student", Rola.STUDENT, False),
]

for username, email, imie, nazwisko, rola, czy_staff in konta:
    user, _ = User.objects.get_or_create(
        username=username,
        defaults={
            "email": email,
            "first_name": imie,
            "last_name": nazwisko,
            "is_staff": czy_staff,
            "is_active": True,
        },
    )
    user.is_staff = czy_staff
    user.is_active = True
    user.set_password("USTAW_LOKALNE_HASLO")
    user.save()
    user.groups.set([grupy[rola]])
```

---

## 4. Przykłady wywołań w PowerShellu

Logowanie i pobranie tokenu:

```powershell
$body = @{ username = "obsluga_demo"; password = "USTAW_LOKALNE_HASLO" } | ConvertTo-Json
$login = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/auth/login/" -ContentType "application/json" -Body $body
$headers = @{ Authorization = "Token $($login.token)" }
```

Pobranie profilu zalogowanego użytkownika oraz listy zatwierdzonych rezerwacji sprzętu:

```powershell
Invoke-RestMethod -Method Get -Uri "http://127.0.0.1:8000/api/v1/auth/me/" -Headers $headers
Invoke-RestMethod -Method Get -Uri "http://127.0.0.1:8000/api/v1/obsluga/rezerwacje/" -Headers $headers
```

Wylogowanie i unieważnienie tokenu po stronie serwera:

```powershell
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/auth/logout/" -Headers $headers
```

---

## 5. Zweryfikowane wyniki testów (`MD-09`)

Wykonano pełny zestaw testów w kontenerze Docker na bazie **PostgreSQL 16**:

- `docker compose exec -T web python manage.py check` — `System check identified no issues (0 silenced).`
- `docker compose exec -T web python manage.py spectacular --validate --file kontekst/openapi.yaml` — `0 errors`, `0 warnings`.
- `docker compose exec -T web python manage.py test -v 2` — **`Ran 50 tests in 55.993s — OK`**:
  - **17 testów modułu API (`api/tests.py`):**
    - `UwierzytelnianieIRoleAPITests` (5 testów): odmowa `401` bez logowania w jednolitym formacie, rejestracja z rolą `student` i blokada próby podniesienia uprawnień, logowanie, blokada nieaktywnego konta `403`, unieważnienie tokenu przy wylogowaniu, brak uprawnień administratora dla samego `is_staff=True`, kompatybilność z `SessionAuthentication`.
    - `KatalogIDostepnoscAPITests` (3 testy): filtry, paginacja i ukrywanie zasobów nieaktywnych, brak wycieku danych osobowych w szczegółach zasobu i sprawdzanie sąsiadujących przedziałów oraz odrzucenie dat naiwnych, zarządzanie zasobami `POST`/`PATCH` przez administratora z ostrzeżeniem o przyszłych rezerwacjach przy dezaktywacji.
    - `RezerwacjeIDecyzjeAPITests` (3 testy): odrzucanie niezaufanych pól `uzytkownik_id` i `status`, walidacja dat i kolizji `409`, ochrona cudzego ID i brak wycieku na listach, rollback nieudanej edycji i ponowne zatwierdzanie po zmianie terminu, anulowanie oraz decyzje administratora z uzasadnieniem i ochroną przed duplikacją.
    - `ObslugaHistoriaAdapterIBledyAPITests` (4 testy): widoczność wyłącznie zatwierdzonego sprzętu dla obsługi, filtrowanie historii według roli, walidacja i kontrolowane `501` na adapterze wypożyczeń, obsługa `503` po `40P01`, ukrywanie tracebacków i SQL przy `500`, dostępność `/schema/` i `/docs/`, pełny scenariusz integracji dwóch klientów (web + API) oraz regresja poprawek walidacji (nieprawidłowe daty kalendarzowe, `Cache-Control: no-store`, normalizacja NFKC loginu, wylogowanie tokenem bez czyszczenia sesji, parser ID i jawny status przy `tylko_nieaktywne_zasoby`).
    - `WspolbieznoscAPIPostgresTests` (2 testy `TransactionTestCase`): dwa równoczesne żądania `POST /api/v1/rezerwacje/` z osobnych wątków i połączeń PostgreSQL (`201` + `409 KOLIZJA_TERMINU`, pojedynczy wpis historii) oraz dwa równoczesne częściowe żądania `PATCH` na tej samej rezerwacji bez wzajemnego nadpisywania pól.
  - **33 testy modułu webowego (`katalog/tests.py`):** brak regresji logowania, katalogu, rezerwacji, decyzji i obsługi `40P01`.

---

## 6. Jawne braki i zależności do dokończenia po integracji

- **Operacje zależne od modułu wypożyczeń Mateusza Perkowskiego (`feature/wypozyczenia-historia`):**
  - `POST /api/v1/rezerwacje/<id>/wydaj/`
  - `GET /api/v1/wypozyczenia/`
  - `GET /api/v1/wypozyczenia/<id>/`
  - `POST /api/v1/wypozyczenia/<id>/zwrot/`
  - Wymienione endpointy mają gotowy kontrakt w `kontekst/KONTRAKT_API.md` i `kontekst/openapi.yaml`, weryfikację ról i podstawową walidację (np. odmowę dla rezerwacji sali i niezatwierdzonych zgłoszeń), natomiast zamiast zwracać fałszywy sukces zwracają kontrolowany błąd `501 Not Implemented` (`MODUL_WYPOZYCZEN_NIEDOSTEPNY`). Po scaleniu modeli `Sala`, `EgzemplarzSprzetu`, `Wypozyczenie` oraz funkcji biznesowych Mateusza Perkowskiego należy podpiąć je w pliku `api/wypozyczenia_adapter.py` i rozszerzyć testy integracyjne o pełny cykl wydania i zwrotu.
