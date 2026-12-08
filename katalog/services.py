import random
import time

from django.core.exceptions import FieldDoesNotExist, ObjectDoesNotExist, ValidationError
from django.db import IntegrityError, OperationalError, connection, models, transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from .historia import zarejestruj_zdarzenie
from .models import Rezerwacja, Zasob, ZdarzenieHistorii
from .roles import czy_administrator

KOD_DEADLOCK_POSTGRES = "40P01"
NAZWA_OGRANICZENIA_KOLIZJI = "rezerwacja_bez_kolizji"


# --- Wyjątki domenowe (wspólne dla widoków Django oraz przyszłego REST API Mateusza D.) ---
# Notatka na obronę: dzięki osobnym klasom z polem `kod` i `bledy_pol` widoki webowe i endpointy DRF
# nie muszą zgadywać rodzaju błędu z tekstu komunikatu, tylko od razu wiedzą czy zwrócić 400, 403 czy 409.
class BladDomenaUniBook(Exception):
    kod = "BLAD_DOMENY"

    def __init__(self, komunikat, *, kod=None, bledy_pol=None):
        super().__init__(komunikat)
        self.komunikat = komunikat
        if kod is not None:
            self.kod = kod
        self.bledy_pol = bledy_pol or {}


class BladUprawnienRezerwacji(BladDomenaUniBook):
    kod = "BRAK_UPRAWNIEN"


class BladWalidacjiRezerwacji(BladDomenaUniBook):
    kod = "BLAD_WALIDACJI"


class BladKolizjiTerminu(BladDomenaUniBook):
    kod = "KOLIZJA_TERMINU"


class BladStanRezerwacji(BladDomenaUniBook):
    kod = "KONFLIKT_STANU"


class BladPrzejsciowyBazy(BladDomenaUniBook):
    kod = "BLAD_WSPOLBIEZNOSCI"


# --- Pomocnicze funkcje rozpoznawania błędów PostgreSQL i ponawiania transakcji (PAU-08) ---
def czy_blad_kolizji_rezerwacji(error):
    """Sprawdza, czy IntegrityError pochodzi konkretnie z ExclusionConstraint `rezerwacja_bez_kolizji`."""
    przyczyna = getattr(error, "__cause__", None)
    diagnostyka = getattr(przyczyna, "diag", None)
    nazwa = getattr(diagnostyka, "constraint_name", None)
    return nazwa == NAZWA_OGRANICZENIA_KOLIZJI


def czy_blad_deadlock(error):
    """
    Rozpoznaje wyłącznie przejściowe zakleszczenie PostgreSQL (SQLSTATE 40P01 - DeadlockDetected).
    Nie łapiemy każdego OperationalError w ciemno, żeby nie maskować np. zerwanego połączenia z bazą.
    """
    for obiekt in (getattr(error, "__cause__", None), error):
        if obiekt is None:
            continue
        kod_sql = getattr(obiekt, "sqlstate", None) or getattr(obiekt, "pgcode", None)
        if kod_sql == KOD_DEADLOCK_POSTGRES:
            return True
    return False


def wykonaj_z_ponowieniem_deadlocku(operacja, *, max_prob=3, backoff_sekundy=0.03):
    """
    Uruchamia podaną funkcję w transakcji atomowej z ograniczonym ponowieniem przy błędzie 40P01.

    Notatka na obronę (dlaczego pętla jest NA ZEWNĄTRZ transaction.atomic()):
    Gdy PostgreSQL rzuca DeadlockDetected (40P01), cała bieżąca transakcja przechodzi w stan aborted.
    Gdybyśmy ponawiali zapytanie w środku tej samej transakcji, dostaniemy InFailedSqlTransaction,
    albo w razie częściowego zapisu moglibyśmy zdublować historię. Wyjście z `with transaction.atomic()`
    robi pełny ROLLBACK (cofa i rezerwację, i wpis historii), a kolejna iteracja otwiera czystą transakcję.
    """
    if max_prob < 1:
        raise ValueError("Liczba prób transakcji musi wynosić co najmniej 1.")

    for proba in range(1, max_prob + 1):
        # Zabezpieczenie: nigdy nie próbujemy startować wewnątrz już uszkodzonej transakcji nadrzędnej.
        if connection.in_atomic_block and connection.needs_rollback:
            raise BladPrzejsciowyBazy(
                "Bieżąca transakcja bazy danych została przerwana — nie można bezpiecznie ponowić zapisu."
            )

        try:
            with transaction.atomic():
                return operacja()
        except IntegrityError as error:
            if czy_blad_kolizji_rezerwacji(error):
                raise BladKolizjiTerminu(
                    "Termin został właśnie zajęty przez inną rezerwację. Wybierz inne godziny."
                ) from error
            raise
        except OperationalError as error:
            if not czy_blad_deadlock(error):
                raise

            # Jeśli ktoś wywołał serwis wewnątrz zewnętrznego transaction.atomic(), to zewnętrzna transakcja
            # jest już uszkodzona - wtedy nie wolno kręcić pętli wewnątrz niej.
            if connection.in_atomic_block and connection.needs_rollback:
                raise BladPrzejsciowyBazy(
                    "Wystąpiło zakleszczenie równoczesnych operacji w bazie danych. Spróbuj ponownie."
                ) from error

            if proba >= max_prob:
                raise BladPrzejsciowyBazy(
                    "Serwer jest chwilowo obciążony równoczesnymi zapisami na tym zasobie. "
                    "Operacja została bezpiecznie wycofana — spróbuj ponownie za chwilę."
                ) from error

            # Krótki losowy odstęp (jitter), żeby dwa wątki nie zderzyły się znowu w tej samej milisekundzie.
            opoznienie = backoff_sekundy * proba + random.uniform(0.005, 0.025)
            time.sleep(opoznienie)


# --- Sprawdzanie wydania sprzętu oraz możliwości modyfikacji (PAU-06) ---
def czy_rezerwacja_wydana(rezerwacja):
    """
    Sprawdza, czy dla danej rezerwacji nastąpiło już fizyczne wydanie sprzętu.
    Funkcja jest przygotowana pod integrację z modułem wypożyczeń Mateusza Perkowskiego:
    1) wykorzystuje bufor `_czy_wydana_cache` / adnotację `_ma_wpis_wydania` (brak N+1 na listach),
    2) sprawdza relację OneToOne `rezerwacja.wypozyczenie` (zgodnie z diagramem: maks. 1 wypożyczenie na rezerwację),
    3) sprawdza ewentualny menedżer `rezerwacja.wypozyczenia`,
    4) sprawdza, czy w tabeli ZdarzenieHistorii zarejestrowano już zdarzenie WYDANIE_SPRZETU.
    """
    zapisany_wynik = getattr(rezerwacja, "_czy_wydana_cache", None)
    if zapisany_wynik is not None:
        return bool(zapisany_wynik)

    pola_rezerwacji = {f.name for f in Rezerwacja._meta.get_fields()}

    if "wypozyczenie" in pola_rezerwacji:
        try:
            if getattr(rezerwacja, "wypozyczenie", None) is not None:
                rezerwacja._czy_wydana_cache = True
                return True
        except ObjectDoesNotExist:
            pass

    if "wypozyczenia" in pola_rezerwacji:
        menedzer_wypozyczen = getattr(rezerwacja, "wypozyczenia", None)
        if menedzer_wypozyczen is not None and hasattr(menedzer_wypozyczen, "exists"):
            if menedzer_wypozyczen.exists():
                rezerwacja._czy_wydana_cache = True
                return True

    adnotacja_historii = getattr(rezerwacja, "_ma_wpis_wydania", None)
    if adnotacja_historii is not None:
        wynik = bool(adnotacja_historii)
        rezerwacja._czy_wydana_cache = wynik
        return wynik

    wynik = bool(
        rezerwacja.pk
        and ZdarzenieHistorii.objects.filter(
            rezerwacja_id=rezerwacja.pk,
            rodzaj_operacji=ZdarzenieHistorii.RodzajOperacji.WYDANIE_SPRZETU,
        ).exists()
    )
    rezerwacja._czy_wydana_cache = wynik
    return wynik


def czy_mozna_modyfikowac_rezerwacje(rezerwacja, uzytkownik=None):
    """
    Pomocnicza funkcja sprawdzająca, czy właściciel może w tej chwili edytować lub anulować zgłoszenie:
    - właściciel musi się zgadzać (jeśli podano użytkownika),
    - status musi być OCZEKUJACA albo ZATWIERDZONA (zakończonych ODRZUCONA/ANULOWANA nie wznawiamy),
    - termin rozpoczęcia musi być jeszcze w przyszłości,
    - sprzęt nie mógł zostać już fizycznie wydany.
    """
    if uzytkownik is not None:
        if not getattr(uzytkownik, "is_authenticated", False) or not getattr(
            uzytkownik, "is_active", False
        ):
            return False
        if rezerwacja.uzytkownik_id != uzytkownik.id:
            return False

    if rezerwacja.status not in (
        Rezerwacja.Status.OCZEKUJACA,
        Rezerwacja.Status.ZATWIERDZONA,
    ):
        return False

    if not rezerwacja.poczatek or rezerwacja.poczatek <= timezone.now():
        return False

    if czy_rezerwacja_wydana(rezerwacja):
        return False

    return True


# --- Katalog zasobów i orientacyjne sprawdzanie dostępności (PAU-03) ---
def znajdz_kolidujace_rezerwacje(
    *, zasob, poczatek, koniec, pomin_rezerwacje_id=None
):
    """
    Zwraca rezerwacje blokujące podany przedział [poczatek, koniec) dla wybranego zasobu.
    Warunek `poczatek < koniec_szukany AND koniec > poczatek_szukany` odpowiada przedziałom półotwartym [od, do),
    więc stykające się godziny (np. 10-11 i 11-12) nie są traktowane jako kolizja.
    """
    zapytanie = Rezerwacja.objects.filter(
        zasob=zasob,
        status__in=Rezerwacja.STATUSY_BLOKUJACE,
        poczatek__lt=koniec,
        koniec__gt=poczatek,
    ).order_by("poczatek")

    if pomin_rezerwacje_id is not None:
        zapytanie = zapytanie.exclude(pk=pomin_rezerwacje_id)

    return zapytanie


def filtruj_zasoby(
    *,
    uzytkownik,
    typ="",
    lokalizacja="",
    fraza="",
    stan_aktywnosci="aktywne",
    dostepny_od=None,
    dostepny_do=None,
    tylko_wolne=False,
):
    """
    Buduje queryset katalogu zasobów z filtrami (F04) i sprawdzeniem przedziału czasu (F05).
    Zwykły użytkownik widzi w katalogu aktywne zasoby, a administrator może przełączać widok
    także na zasoby wyłączone z użycia (nieaktywne).
    """
    admin = czy_administrator(uzytkownik)
    zasoby = Zasob.objects.all()

    if admin:
        if stan_aktywnosci == "aktywne":
            zasoby = zasoby.filter(aktywny=True)
        elif stan_aktywnosci == "nieaktywne":
            zasoby = zasoby.filter(aktywny=False)
        # dla "wszystkie" administrator widzi zarówno aktywne, jak i nieaktywne zasoby
    else:
        zasoby = zasoby.filter(aktywny=True)

    if typ in (Zasob.Typ.SALA, Zasob.Typ.SPRZET):
        zasoby = zasoby.filter(typ=typ)

    if lokalizacja and lokalizacja.strip():
        zasoby = zasoby.filter(lokalizacja__icontains=lokalizacja.strip())

    if fraza and fraza.strip():
        szukane = fraza.strip()
        filtr_frazy = Q(nazwa__icontains=szukane) | Q(opis__icontains=szukane)
        # Jeśli moduł wypożyczeń dodał już tabele szczegółowe Sala / EgzemplarzSprzetu,
        # pozwalamy wyszukać też po ich rzeczywistych polach tekstowych (bez ryzyka FieldError przy innej nazwie pola).
        for nazwa_relacji, preferowane_pola in (
            ("sala", ("wyposazenie", "numer")),
            ("egzemplarz_sprzetu", ("numer_inwentarzowy", "model", "stan_techniczny")),
            ("egzemplarzsprzetu", ("numer_inwentarzowy", "model", "stan_techniczny")),
        ):
            try:
                relacja = Zasob._meta.get_field(nazwa_relacji)
            except FieldDoesNotExist:
                continue
            powiazany_model = getattr(relacja, "related_model", None)
            if powiazany_model is None:
                continue
            pola_tekstowe = {
                f.name
                for f in powiazany_model._meta.get_fields()
                if isinstance(f, (models.CharField, models.TextField))
            }
            for pole_szczegolu in preferowane_pola:
                if pole_szczegolu in pola_tekstowe:
                    filtr_frazy |= Q(
                        **{f"{nazwa_relacji}__{pole_szczegolu}__icontains": szukane}
                    )
        zasoby = zasoby.filter(filtr_frazy)

    if dostepny_od and dostepny_do and dostepny_od < dostepny_do:
        kolizje_subquery = Rezerwacja.objects.filter(
            zasob_id=OuterRef("pk"),
            status__in=Rezerwacja.STATUSY_BLOKUJACE,
            poczatek__lt=dostepny_do,
            koniec__gt=dostepny_od,
        )
        zasoby = zasoby.annotate(zajety_w_przedziale=Exists(kolizje_subquery))
        if tylko_wolne:
            zasoby = zasoby.filter(aktywny=True, zajety_w_przedziale=False)

    return zasoby.order_by("-aktywny", "nazwa")


# --- Walidacja wspólnych reguł terminu i celu ---
def _zwaliduj_dane_wejsciowe_rezerwacji(*, uzytkownik, poczatek, koniec, cel):
    if not uzytkownik or not getattr(uzytkownik, "is_authenticated", False):
        raise BladUprawnienRezerwacji("Operacja wymaga zalogowanego konta.")
    if not getattr(uzytkownik, "is_active", False):
        raise BladUprawnienRezerwacji("Konto użytkownika jest nieaktywne.")

    bledy = {}
    teraz = timezone.now()

    if not poczatek:
        bledy["poczatek"] = "Podaj datę i godzinę rozpoczęcia."
    if not koniec:
        bledy["koniec"] = "Podaj datę i godzinę zakończenia."

    if poczatek and koniec and poczatek >= koniec:
        bledy["koniec"] = "Koniec musi być późniejszy od początku."

    if poczatek and poczatek < teraz:
        bledy["poczatek"] = "Rezerwacja nie może rozpoczynać się w przeszłości."

    cel_czysty = (cel or "").strip()
    if not cel_czysty:
        bledy["cel"] = "Podaj cel wykorzystania zasobu."
    elif len(cel_czysty) > 1000:
        bledy["cel"] = "Cel wykorzystania nie może przekraczać 1000 znaków."

    if bledy:
        pierwszy_komunikat = next(iter(bledy.values()))
        raise BladWalidacjiRezerwacji(pierwszy_komunikat, bledy_pol=bledy)

    return cel_czysty


def _zamien_validation_error_na_domenowy(exc):
    if hasattr(exc, "message_dict"):
        bledy = {
            pole: " ".join(komunikaty)
            for pole, komunikaty in exc.message_dict.items()
        }
        pierwszy = next(iter(bledy.values()), "Niepoprawne dane rezerwacji.")
        return BladWalidacjiRezerwacji(pierwszy, bledy_pol=bledy)
    komunikat = " ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
    return BladWalidacjiRezerwacji(komunikat)


# --- Operacje zmieniające stan rezerwacji i decyzji (PAU-05, PAU-06, PAU-08) ---
def utworz_rezerwacje(*, uzytkownik, zasob, poczatek, koniec, cel):
    """
    Tworzy nową rezerwację ze statusem OCZEKUJACA i zapisuje zdarzenie historii w jednej transakcji.
    Właściciela (`uzytkownik`) oraz status ustala wyłącznie backend.
    """
    cel_czysty = _zwaliduj_dane_wejsciowe_rezerwacji(
        uzytkownik=uzytkownik,
        poczatek=poczatek,
        koniec=koniec,
        cel=cel,
    )

    def _operacja():
        zasob_z_bazy = Zasob.objects.get(pk=zasob.pk)
        if not zasob_z_bazy.aktywny:
            raise BladWalidacjiRezerwacji(
                "Wybrany zasób jest nieaktywny i nie można go zarezerwować.",
                bledy_pol={"zasob": "Wybrany zasób jest nieaktywny."},
            )

        if znajdz_kolidujace_rezerwacje(
            zasob=zasob_z_bazy,
            poczatek=poczatek,
            koniec=koniec,
        ).exists():
            raise BladKolizjiTerminu(
                "Ten zasób jest już zarezerwowany w wybranym terminie. Wybierz inne godziny."
            )

        rezerwacja = Rezerwacja(
            uzytkownik=uzytkownik,
            zasob=zasob_z_bazy,
            poczatek=poczatek,
            koniec=koniec,
            cel=cel_czysty,
            status=Rezerwacja.Status.OCZEKUJACA,
        )
        try:
            rezerwacja.full_clean(validate_constraints=False)
        except ValidationError as exc:
            raise _zamien_validation_error_na_domenowy(exc) from exc

        rezerwacja.save()

        lokalny_start = timezone.localtime(rezerwacja.poczatek)
        lokalny_koniec = timezone.localtime(rezerwacja.koniec)
        zarejestruj_zdarzenie(
            rodzaj_operacji=ZdarzenieHistorii.RodzajOperacji.UTWORZENIE_REZERWACJI,
            wykonawca=uzytkownik,
            rezerwacja=rezerwacja,
            zasob=zasob_z_bazy,
            opis=(
                f"Złożono rezerwację zasobu „{zasob_z_bazy.nazwa}” na termin "
                f"{lokalny_start:%d.%m.%Y %H:%M}–{lokalny_koniec:%d.%m.%Y %H:%M}."
            ),
        )
        return rezerwacja

    return wykonaj_z_ponowieniem_deadlocku(_operacja)


def edytuj_rezerwacje(*, rezerwacja_id, wykonawca, zasob, poczatek, koniec, cel):
    """
    Edytuje przyszłą rezerwację właściciela w dozwolonych statusach (OCZEKUJACA, ZATWIERDZONA).
    Zwraca krotkę: (zaktualizowana_rezerwacja, czy_skierowano_ponownie_do_akceptacji).

    Notatka na obronę:
    - Zmiana zasobu lub terminu zatwierdzonej rezerwacji cofa jej status na OCZEKUJACA i czyści starą decyzję.
    - Rezerwacji ODRZUCONA lub ANULOWANA nie wolno edytować (blokujemy przejście ze statusu nieblokującego
      z powrotem do blokującego — w takim wypadku student składa po prostu nowe zgłoszenie).
    - W razie kolizji terminu w PostgreSQL cała transakcja robi rollback, więc stary termin i stary status
      (np. ZATWIERDZONA) zostają w bazie nietknięte.
    """
    cel_czysty = _zwaliduj_dane_wejsciowe_rezerwacji(
        uzytkownik=wykonawca,
        poczatek=poczatek,
        koniec=koniec,
        cel=cel,
    )

    def _operacja():
        rezerwacja = (
            Rezerwacja.objects.select_for_update()
            .select_related("zasob", "uzytkownik")
            .get(pk=rezerwacja_id)
        )

        if rezerwacja.uzytkownik_id != wykonawca.id:
            raise BladUprawnienRezerwacji(
                "Nie masz uprawnień do edycji cudzej rezerwacji."
            )

        if rezerwacja.status not in (
            Rezerwacja.Status.OCZEKUJACA,
            Rezerwacja.Status.ZATWIERDZONA,
        ):
            raise BladStanRezerwacji(
                f"Rezerwacji w statusie „{rezerwacja.get_status_display()}” nie można już edytować.",
                kod="NIEPOPRAWNY_STATUS",
            )

        if rezerwacja.poczatek <= timezone.now():
            raise BladStanRezerwacji(
                "Nie można edytować rezerwacji, która już się rozpoczęła lub zakończyła.",
                kod="REZERWACJA_ROZPOCZETA",
            )

        if czy_rezerwacja_wydana(rezerwacja):
            raise BladStanRezerwacji(
                "Nie można edytować rezerwacji po fizycznym wydaniu sprzętu.",
                kod="REZERWACJA_WYDANA",
            )

        zasob_docelowy = Zasob.objects.get(pk=zasob.pk)
        if not zasob_docelowy.aktywny:
            raise BladWalidacjiRezerwacji(
                "Wybrany zasób jest nieaktywny.",
                bledy_pol={"zasob": "Wybrany zasób jest nieaktywny."},
            )

        zmiana_zasobu_lub_terminu = (
            rezerwacja.zasob_id != zasob_docelowy.id
            or rezerwacja.poczatek != poczatek
            or rezerwacja.koniec != koniec
        )
        zmiana_celu = rezerwacja.cel != cel_czysty

        if not zmiana_zasobu_lub_terminu and not zmiana_celu:
            return rezerwacja, False

        poprzedni_zasob_nazwa = rezerwacja.zasob.nazwa
        poprzedni_start = timezone.localtime(rezerwacja.poczatek)
        poprzedni_koniec = timezone.localtime(rezerwacja.koniec)

        wymaga_ponownej_akceptacji = (
            rezerwacja.status == Rezerwacja.Status.ZATWIERDZONA
            and zmiana_zasobu_lub_terminu
        )

        if zmiana_zasobu_lub_terminu and znajdz_kolidujace_rezerwacje(
            zasob=zasob_docelowy,
            poczatek=poczatek,
            koniec=koniec,
            pomin_rezerwacje_id=rezerwacja.pk,
        ).exists():
            raise BladKolizjiTerminu(
                "Wybrany zasób jest już zajęty w tym terminie. Dotychczasowa rezerwacja nie została zmieniona."
            )

        rezerwacja.zasob = zasob_docelowy
        rezerwacja.poczatek = poczatek
        rezerwacja.koniec = koniec
        rezerwacja.cel = cel_czysty

        if wymaga_ponownej_akceptacji:
            rezerwacja.status = Rezerwacja.Status.OCZEKUJACA
            rezerwacja.decydent = None
            rezerwacja.data_decyzji = None
            rezerwacja.uzasadnienie_odrzucenia = ""

        try:
            rezerwacja.full_clean(validate_constraints=False)
        except ValidationError as exc:
            raise _zamien_validation_error_na_domenowy(exc) from exc

        rezerwacja.save()

        nowy_start = timezone.localtime(rezerwacja.poczatek)
        nowy_koniec = timezone.localtime(rezerwacja.koniec)
        dopisek_statusu = (
            " Zgłoszenie skierowano ponownie do zatwierdzenia przez administratora."
            if wymaga_ponownej_akceptacji
            else ""
        )
        zarejestruj_zdarzenie(
            rodzaj_operacji=ZdarzenieHistorii.RodzajOperacji.EDYCJA_REZERWACJI,
            wykonawca=wykonawca,
            rezerwacja=rezerwacja,
            zasob=zasob_docelowy,
            opis=(
                f"Zmieniono dane rezerwacji (poprzednio: „{poprzedni_zasob_nazwa}”, "
                f"{poprzedni_start:%d.%m.%Y %H:%M}–{poprzedni_koniec:%d.%m.%Y %H:%M}; "
                f"obecnie: „{zasob_docelowy.nazwa}”, "
                f"{nowy_start:%d.%m.%Y %H:%M}–{nowy_koniec:%d.%m.%Y %H:%M})."
                f"{dopisek_statusu}"
            ),
        )
        return rezerwacja, wymaga_ponownej_akceptacji

    return wykonaj_z_ponowieniem_deadlocku(_operacja)


def anuluj_rezerwacje(*, rezerwacja_id, wykonawca):
    """
    Anuluje przyszłą rezerwację właściciela (OCZEKUJACA lub ZATWIERDZONA -> ANULOWANA),
    zwalniając termin w bazie danych.
    """
    if not wykonawca or not getattr(wykonawca, "is_authenticated", False):
        raise BladUprawnienRezerwacji("Operacja wymaga zalogowanego konta.")
    if not getattr(wykonawca, "is_active", False):
        raise BladUprawnienRezerwacji("Konto użytkownika jest nieaktywne.")

    def _operacja():
        rezerwacja = (
            Rezerwacja.objects.select_for_update()
            .select_related("zasob", "uzytkownik")
            .get(pk=rezerwacja_id)
        )

        if rezerwacja.uzytkownik_id != wykonawca.id:
            raise BladUprawnienRezerwacji(
                "Nie masz uprawnień do anulowania cudzej rezerwacji."
            )

        if rezerwacja.status == Rezerwacja.Status.ANULOWANA:
            raise BladStanRezerwacji(
                "Ta rezerwacja została już wcześniej anulowana.",
                kod="POWTORZONA_DECYZJA",
            )

        if rezerwacja.status not in (
            Rezerwacja.Status.OCZEKUJACA,
            Rezerwacja.Status.ZATWIERDZONA,
        ):
            raise BladStanRezerwacji(
                f"Nie można anulować rezerwacji w statusie „{rezerwacja.get_status_display()}”.",
                kod="NIEPOPRAWNY_STATUS",
            )

        if rezerwacja.poczatek <= timezone.now():
            raise BladStanRezerwacji(
                "Nie można anulować rezerwacji po rozpoczęciu jej terminu.",
                kod="REZERWACJA_ROZPOCZETA",
            )

        if czy_rezerwacja_wydana(rezerwacja):
            raise BladStanRezerwacji(
                "Nie można anulować rezerwacji po fizycznym wydaniu sprzętu.",
                kod="REZERWACJA_WYDANA",
            )

        rezerwacja.status = Rezerwacja.Status.ANULOWANA
        rezerwacja.save(update_fields=["status"])

        zarejestruj_zdarzenie(
            rodzaj_operacji=ZdarzenieHistorii.RodzajOperacji.ANULOWANIE_REZERWACJI,
            wykonawca=wykonawca,
            rezerwacja=rezerwacja,
            zasob=rezerwacja.zasob,
            opis=f"Anulowano rezerwację zasobu „{rezerwacja.zasob.nazwa}” przez właściciela.",
        )
        return rezerwacja

    return wykonaj_z_ponowieniem_deadlocku(_operacja)


def zatwierdz_rezerwacje(*, rezerwacja_id, wykonawca):
    """
    Zatwierdza oczekującą rezerwację (F09).
    Czas decyzji oraz osobę decydującą ustala serwer wewnątrz transakcji z blokadą wiersza select_for_update().
    Powtórzenie zatwierdzenia nie nadpisuje pierwotnej daty decyzji i nie tworzy drugiego wpisu w historii.
    """
    if not czy_administrator(wykonawca):
        raise BladUprawnienRezerwacji(
            "Brak uprawnień administratora do zatwierdzania rezerwacji."
        )

    def _operacja():
        rezerwacja = (
            Rezerwacja.objects.select_for_update()
            .select_related("zasob", "uzytkownik")
            .get(pk=rezerwacja_id)
        )

        if rezerwacja.status == Rezerwacja.Status.ZATWIERDZONA:
            raise BladStanRezerwacji(
                "Ta rezerwacja została już wcześniej zatwierdzona — nie zapisano duplikatu decyzji.",
                kod="POWTORZONA_DECYZJA",
            )

        if rezerwacja.status != Rezerwacja.Status.OCZEKUJACA:
            raise BladStanRezerwacji(
                f"Nie można zatwierdzić rezerwacji w statusie „{rezerwacja.get_status_display()}”.",
                kod="NIEPOPRAWNY_STATUS",
            )

        if rezerwacja.poczatek <= timezone.now():
            raise BladStanRezerwacji(
                "Nie można zatwierdzić rezerwacji, której termin rozpoczęcia już minął.",
                kod="REZERWACJA_ROZPOCZETA",
            )

        if not rezerwacja.zasob.aktywny:
            raise BladWalidacjiRezerwacji(
                "Zasób został dezaktywowany — nie można zatwierdzić tej rezerwacji. "
                "Odrzuć zgłoszenie z uzasadnieniem lub najpierw aktywuj zasób.",
                bledy_pol={"zasob": "Wybrany zasób jest nieaktywny."},
            )

        rezerwacja.status = Rezerwacja.Status.ZATWIERDZONA
        rezerwacja.decydent = wykonawca
        rezerwacja.data_decyzji = timezone.now()
        rezerwacja.uzasadnienie_odrzucenia = ""

        try:
            rezerwacja.full_clean()
        except ValidationError as exc:
            raise _zamien_validation_error_na_domenowy(exc) from exc

        rezerwacja.save(
            update_fields=[
                "status",
                "decydent",
                "data_decyzji",
                "uzasadnienie_odrzucenia",
            ]
        )

        zarejestruj_zdarzenie(
            rodzaj_operacji=ZdarzenieHistorii.RodzajOperacji.ZATWIERDZENIE_REZERWACJI,
            wykonawca=wykonawca,
            rezerwacja=rezerwacja,
            zasob=rezerwacja.zasob,
            dotyczy_uzytkownika=rezerwacja.uzytkownik,
            opis=f"Zatwierdzono rezerwację zasobu „{rezerwacja.zasob.nazwa}”.",
        )
        return rezerwacja

    return wykonaj_z_ponowieniem_deadlocku(_operacja)


def odrzuc_rezerwacje(*, rezerwacja_id, wykonawca, uzasadnienie):
    """
    Odrzuca oczekującą rezerwację z obowiązkowym uzasadnieniem (F09, F10) i zwalnia termin w bazie.
    Czas decyzji oraz osobę decydującą ustala serwer.
    """
    if not czy_administrator(wykonawca):
        raise BladUprawnienRezerwacji(
            "Brak uprawnień administratora do odrzucania rezerwacji."
        )

    uzasadnienie_czyste = (uzasadnienie or "").strip()
    if not uzasadnienie_czyste:
        raise BladWalidacjiRezerwacji(
            "Odrzucenie rezerwacji wymaga podania uzasadnienia.",
            bledy_pol={
                "uzasadnienie": "Podaj uzasadnienie odrzucenia rezerwacji."
            },
        )
    if len(uzasadnienie_czyste) > 1000:
        raise BladWalidacjiRezerwacji(
            "Uzasadnienie odrzucenia nie może przekraczać 1000 znaków.",
            bledy_pol={
                "uzasadnienie": "Uzasadnienie odrzucenia może mieć maksymalnie 1000 znaków."
            },
        )

    def _operacja():
        rezerwacja = (
            Rezerwacja.objects.select_for_update()
            .select_related("zasob", "uzytkownik")
            .get(pk=rezerwacja_id)
        )

        if rezerwacja.status == Rezerwacja.Status.ODRZUCONA:
            raise BladStanRezerwacji(
                "Ta rezerwacja została już wcześniej odrzucona — nie zapisano duplikatu decyzji.",
                kod="POWTORZONA_DECYZJA",
            )

        if rezerwacja.status != Rezerwacja.Status.OCZEKUJACA:
            raise BladStanRezerwacji(
                f"Nie można odrzucić rezerwacji w statusie „{rezerwacja.get_status_display()}”.",
                kod="NIEPOPRAWNY_STATUS",
            )

        rezerwacja.status = Rezerwacja.Status.ODRZUCONA
        rezerwacja.decydent = wykonawca
        rezerwacja.data_decyzji = timezone.now()
        rezerwacja.uzasadnienie_odrzucenia = uzasadnienie_czyste

        try:
            rezerwacja.full_clean()
        except ValidationError as exc:
            raise _zamien_validation_error_na_domenowy(exc) from exc

        rezerwacja.save(
            update_fields=[
                "status",
                "decydent",
                "data_decyzji",
                "uzasadnienie_odrzucenia",
            ]
        )

        zarejestruj_zdarzenie(
            rodzaj_operacji=ZdarzenieHistorii.RodzajOperacji.ODRZUCENIE_REZERWACJI,
            wykonawca=wykonawca,
            rezerwacja=rezerwacja,
            zasob=rezerwacja.zasob,
            dotyczy_uzytkownika=rezerwacja.uzytkownik,
            opis=(
                f"Odrzucono rezerwację zasobu „{rezerwacja.zasob.nazwa}”. "
                f"Powód: {uzasadnienie_czyste}"
            ),
        )
        return rezerwacja

    return wykonaj_z_ponowieniem_deadlocku(_operacja)
