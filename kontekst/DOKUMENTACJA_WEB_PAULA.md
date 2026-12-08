# Dokumentacja modułu webowego i decyzji administratora (PAU-01 – PAU-10)

Autor modułu: Paula Brajczewska  
Gałąź robocza: `feature/web-decyzje`

Dokument opisuje zrealizowany zakres aplikacji webowej, decyzji administratora, obsługi współbieżności oraz wspólną warstwę logiki przekazaną do integracji z modułem REST API oraz modułem wypożyczeń i historii.

---

## 1. Zrealizowany zakres funkcjonalny

1. **Zachowanie kompatybilności i nawigacja (`PAU-01`, `PAU-02`)**
   - Zachowano dotychczasowe ścieżki: `/admin/`, `/accounts/login/`, `/zasoby/`, `/zasoby/<id>/rezerwuj/`, `/moje-rezerwacje/`.
   - Dodano przekierowanie głównego adresu `/` do katalogu zasobów.
   - Wprowadzono wspólny szablon bazowy `katalog/templates/katalog/base.html` oraz arkusz stylów `katalog/static/katalog/css/style.css` z obsługą klawiatury (`skip-link`, widoczne `:focus-visible`, powiązane etykiety `<label for="...">`), responsywnym układem, spójnymi odznakami statusów oraz jawnym oznaczeniem strefy czasowej `Europe/Warsaw`.

2. **Rejestracja, wylogowanie i role (`PAU-04`, `F01`, `F02`)**
   - Dodano publiczną rejestrację konta pod adresem `/accounts/rejestracja/` opartą na standardowym modelu `AUTH_USER_MODEL` (bez drugiego modelu kont).
   - Formularz weryfikuje unikalność adresu e-mail bez rozróżniania wielkości liter, wymagane imię i nazwisko oraz reguły haseł Django.
   - Każde publicznie zarejestrowane konto otrzymuje wyłącznie domyślną rolę `student` (grupa `student`, `is_staff=False`, `is_superuser=False`). Próba przesłania dodatkowych pól roli lub uprawnień w żądaniu POST jest ignorowana.
   - Wylogowanie pod `/accounts/logout/` przyjmuje wyłącznie żądania `POST` z tokenem CSRF.
   - Role biznesowe (`student`, `pracownik`, `administrator`, `obsluga`) są odwzorowane na grupy Django (`auth_group`) tworzone automatycznie w migracji `0003`. Samo ustawienie `is_staff=True` nie nadaje roli administratora decyzyjnego.

3. **Katalog zasobów i sprawdzanie dostępności (`PAU-03`, `F04`, `F05`)**
   - Rozszerzono `/zasoby/` o filtrowanie po typie (`Sala` / `Sprzęt`), lokalizacji, frazie w nazwie i opisie parametrów oraz orientacyjne sprawdzanie wolnego przedziału `[od, do)` wraz z opcją pokazania wyłącznie wolnych zasobów.
   - Zwykli użytkownicy widzą zasoby aktywne, natomiast administrator może przełączać widoczność zasobów nieaktywnych.
   - Dodano widok szczegółów zasobu `/zasoby/<id>/` prezentujący nadchodzące zajęte przedziały czasu bez ujawniania danych osobowych innych studentów.
   - W interfejsie umieszczono wyraźną informację, że wynik wyszukiwania wolnego przedziału ma charakter orientacyjny, a rozstrzygająca weryfikacja kolizji następuje w bazie PostgreSQL podczas zapisu.

4. **Decyzje administratora (`PAU-05`, `F09`, `F10`)**
   - Rozszerzono model `Rezerwacja` o pola `decydent`, `data_decyzji` oraz `uzasadnienie_odrzucenia` wraz z ograniczeniem bazodanowym `rezerwacja_odrzucenie_wymaga_uzasadnienia`.
   - Dodano panel decyzji `/decyzje/` oraz podgląd zgłoszenia `/decyzje/<id>/` dostępne wyłącznie dla roli administratora (kontrola po stronie backendu zwraca HTTP `403`).
   - Operacje `/decyzje/<id>/zatwierdz/` oraz `/decyzje/<id>/odrzuc/` działają wyłącznie przez `POST` z ochroną CSRF, pobierają blokadę wiersza `select_for_update()` w transakcji i zapisują czas oraz wykonawcę po stronie serwera.
   - Odrzucenie wymaga niepustego uzasadnienia i natychmiast zwalnia termin w `ExclusionConstraint`.
   - Powtórzenie tej samej decyzji zwraca kontrolowany konflikt stanu (`POWTORZONA_DECYZJA`) bez nadpisywania pierwotnego czasu decyzji i bez tworzenia duplikatu w historii.
   - Dezaktywacja zasobu w panelu administracyjnym zachowuje historię i ostrzega administratora o przyszłych rezerwacjach wymagających rozstrzygnięcia.

5. **Edycja, anulowanie oraz własne rezerwacje z historią (`PAU-06`, `PAU-07`, `F08`, `F11`)**
   - Dodano szczegóły rezerwacji z historią `/rezerwacje/<id>/`, edycję `/rezerwacje/<id>/edytuj/` oraz anulowanie POST `/rezerwacje/<id>/anuluj/`.
   - Własność zgłoszenia jest weryfikowana w każdym widoku i funkcji serwisowej — podmiana identyfikatora w adresie zwraca HTTP `403`.
   - Właściciel może edytować lub anulować wyłącznie przyszłe zgłoszenia w statusach `OCZEKUJACA` lub `ZATWIERDZONA`, dla których nie nastąpiło jeszcze fizyczne wydanie sprzętu.
   - Zmiana terminu lub zasobu zatwierdzonej rezerwacji kieruje ją ponownie do akceptacji (`status` wraca na `OCZEKUJACA`).
   - Nieudana edycja (np. kolizja terminu) wycofuje całą transakcję i pozostawia pierwotny termin oraz pierwotny status bez zmian.
   - Zablokowano przejścia ze statusów nieblokujących (`ODRZUCONA`, `ANULOWANA`) z powrotem do statusów blokujących.

6. **Bezpieczny zapis i obsługa zakleszczenia `40P01` (`PAU-08`)**
   - Zachowano ograniczenie `rezerwacja_bez_kolizji` oraz rozpoznawanie konkretnego `IntegrityError` po nazwie ograniczenia.
   - Dodano funkcję `wykonaj_z_ponowieniem_deadlocku` realizującą ograniczone ponowienie całej transakcji wyłącznie dla błędu PostgreSQL `SQLSTATE 40P01` (`DeadlockDetected`), zawsze w nowej transakcji po pełnym wycofaniu poprzedniej próby.
   - Inne błędy `OperationalError` nie są maskowane jako kolizja ani ponawiane w pętli.
   - Ponowienia zastosowano przy tworzeniu, edycji, anulowaniu oraz decyzjach administratora; zapis rezerwacji i zapis zdarzenia historii znajdują się w tej samej transakcji atomowej.

---

## 2. Kontrakt wspólnej logiki dla modułu API i wypożyczeń

Endpointy REST API (`feature/api`) powinny wywoływać poniższe funkcje zamiast kopiować reguły walidacji i zmian statusu do serializerów:

- **Role i uprawnienia (`katalog/roles.py`):**
  - `Rola` (`STUDENT`, `PRACOWNIK`, `ADMINISTRATOR`, `OBSLUGA`)
  - `pobierz_role(uzytkownik)`, `czy_administrator(uzytkownik)`, `czy_obsluga(uzytkownik)`, `przypisz_domyslna_role(uzytkownik)`
- **Operacje biznesowe (`katalog/services.py`):**
  - `filtruj_zasoby(*, uzytkownik, typ="", lokalizacja="", fraza="", stan_aktywnosci="aktywne", dostepny_od=None, dostepny_do=None, tylko_wolne=False)`
  - `znajdz_kolidujace_rezerwacje(*, zasob, poczatek, koniec, pomin_rezerwacje_id=None)`
  - `utworz_rezerwacje(*, uzytkownik, zasob, poczatek, koniec, cel)`
  - `edytuj_rezerwacje(*, rezerwacja_id, wykonawca, zasob, poczatek, koniec, cel)` -> zwraca `(rezerwacja, wymagala_ponownej_akceptacji)`
  - `anuluj_rezerwacje(*, rezerwacja_id, wykonawca)`
  - `zatwierdz_rezerwacje(*, rezerwacja_id, wykonawca)`
  - `odrzuc_rezerwacje(*, rezerwacja_id, wykonawca, uzasadnienie)`
  - `czy_rezerwacja_wydana(rezerwacja)` — sprawdza powiązanie `rezerwacja.wypozyczenie` / `rezerwacja.wypozyczenia` oraz wpis `WYDANIE_SPRZETU` w `ZdarzenieHistorii`.
- **Historia operacji (`katalog/historia.py`):**
  - `zarejestruj_zdarzenie(*, rodzaj_operacji, wykonawca, opis, rezerwacja=None, zasob=None, dotyczy_uzytkownika=None, **dodatkowe_powiazania)`
  - `pobierz_historie_rezerwacji(rezerwacja, *, przegladajacy)`
- **Wyjątki domenowe do mapowania na kody HTTP w API (`katalog/services.py`):**
  - `BladUprawnienRezerwacji` (`kod="BRAK_UPRAWNIEN"` -> HTTP `403`)
  - `BladWalidacjiRezerwacji` (`kod="BLAD_WALIDACJI"`, słownik `bledy_pol` -> HTTP `400`)
  - `BladKolizjiTerminu` (`kod="KOLIZJA_TERMINU"` -> HTTP `409`)
  - `BladStanRezerwacji` (`kod` np. `"POWTORZONA_DECYZJA"`, `"NIEPOPRAWNY_STATUS"`, `"REZERWACJA_WYDANA"`, `"REZERWACJA_ROZPOCZETA"` -> HTTP `409`)
  - `BladPrzejsciowyBazy` (`kod="BLAD_WSPOLBIEZNOSCI"` -> HTTP `503` lub `409`)

---

## 3. Przygotowanie kont, ról i uruchomienie testów

### Uruchomienie migracji i zestawu testów w PowerShellu (Docker Compose)

```powershell
docker compose up -d --build
docker compose exec web python manage.py migrate
docker compose exec web python manage.py check
docker compose exec web python manage.py test -v 2
```

### Zweryfikowany wynik testów automatycznych (`katalog/tests.py`)

Wykonano pełny zestaw **30 testów automatycznych** na bazie **PostgreSQL 16** (`Ran 30 tests — OK`, `manage.py check`: `0 issues`):
- **Rejestracja, konta i role (`RoleRejestracjaKontaTests` — 5 testów):** domyślna rola `student`, odporność na wstrzyknięcie pól uprawnień w `POST`, unikalność e-maila bez względu na wielkość liter, brak uprawnień administratora dla samego `is_staff=True`, blokada nieaktywnego konta.
- **Katalog i dostępność (`KatalogIDostepnoscTests` — 3 testy):** filtrowanie po typie, lokalizacji i parametrach opisu, widoczność nieaktywnych zasobów zależnie od roli, sprawdzanie wolnego przedziału i sąsiedztwa godzin.
- **Tworzenie rezerwacji i kolizje (`TworzenieRezerwacjiIKolizjeTests` — 4 testy):** poprawny zapis ze statusem `Oczekująca` i wpisem historii, odrzucenie dat odwróconych i przeszłych, odrzucenie nieaktywnego zasobu, blokada kolizji oraz akceptacja przedziałów sąsiadujących i różnych zasobów.
- **Własność, edycja i anulowanie (`WlasnoscEdycjaIAnulowanieTests` — 5 testów):** odmowa `403` przy próbie dostępu do cudzej rezerwacji, skierowanie zatwierdzonej rezerwacji ponownie do akceptacji po zmianie terminu, zachowanie pierwotnego terminu i statusu `Zatwierdzona` przy edycji z kolizją, blokada zmian po fizycznym wydaniu sprzętu, zakaz powrotu ze statusu nieblokującego do blokującego oraz zwolnienie terminu po anulowaniu.
- **Decyzje administratora (`DecyzjeAdministratoraTests` — 5 testów):** odmowa `403` dla studenta, wymóg niepustego uzasadnienia przy odrzuceniu, zapis serwerowego decydenta i czasu, zwolnienie terminu po odrzuceniu, ochrona przed duplikacją przy powtórzonej decyzji, obsługa zgłoszeń dla dezaktywowanego zasobu.
- **Bezpieczeństwo HTTP (`BezpieczenstwoCsrfIGetTests` — 2 testy):** odmowa `405` dla prób zmiany stanu metodą `GET` oraz odmowa `403` dla żądań `POST` bez tokenu CSRF (`enforce_csrf_checks=True`).
- **Zakleszczenia `40P01` i współbieżność PostgreSQL (`DeadlockIWspolbieznoscPostgresTests` — 6 testów `TransactionTestCase`):** ponowienie całej transakcji po `SQLSTATE 40P01` bez duplikowania historii, kontrolowana odmowa po wyczerpaniu prób, brak maskowania innych błędów `OperationalError`, równoczesne zapisy z 6 wątków na osobnych połączeniach do PostgreSQL, wyścig bezpośredniego `INSERT` na `ExclusionConstraint` (`rezerwacja_bez_kolizji`) oraz równoczesne decyzje dwóch administratorów.

### Przygotowanie przykładowych kont i ról

1. Uruchomić powłokę Django z poziomu PowerShella:

```powershell
docker compose exec web python manage.py shell
```

2. W otwartej powłoce Pythona utworzyć lub przypisać role demonstracyjne (hasła należy nadać lokalnie wyłącznie na własnej instalacji):

```python
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from katalog.roles import Rola, zapewnij_grupy_rol

User = get_user_model()
grupy = zapewnij_grupy_rol()

admin_user, _ = User.objects.get_or_create(
    username="admin_demo",
    defaults={"email": "admin@uczelnia.pl", "first_name": "Marta", "last_name": "Admin", "is_staff": True},
)
admin_user.is_staff = True
admin_user.set_password("USTAW_LOKALNE_HASLO")
admin_user.save()
admin_user.groups.set([grupy[Rola.ADMINISTRATOR]])

student_user, _ = User.objects.get_or_create(
    username="student_demo",
    defaults={"email": "student@uczelnia.pl", "first_name": "Jan", "last_name": "Student"},
)
student_user.set_password("USTAW_LOKALNE_HASLO")
student_user.save()
student_user.groups.set([grupy[Rola.STUDENT]])
```

---

## 4. Pozostałe zależności zespołowe poza zakresem tego modułu

- **Moduł wypożyczeń (`feature/wypozyczenia-historia` — Mateusz Perkowski):** tabele szczegółowe `Sala`, `EgzemplarzSprzetu` oraz tabela `Wypozyczenie` wraz z operacjami fizycznego wydania i zwrotu sprzętu. Moduł webowy posiada już gotowe punkty integracji (`czy_rezerwacja_wydana`, typy `WYDANIE_SPRZETU`/`ZWROT_SPRZETU` w `ZdarzenieHistorii` oraz dynamiczne wykrywanie relacji szczegółów zasobu w filtrach).
- **Moduł REST API (`feature/api` — Mateusz Drewnowski):** wystawienie endpointów DRF korzystających z funkcji w `katalog/services.py`, `katalog/roles.py` i `katalog/historia.py`.
- **Klient desktopowy PyQt (`feature/desktop` — Mikołaj Malinowski):** obsługa wydań i zwrotów przez REST API.
