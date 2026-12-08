from django.core.exceptions import PermissionDenied, ValidationError
from django.utils import timezone

from .models import Rezerwacja, ZdarzenieHistorii
from .roles import czy_administrator, czy_obsluga


# Notatka na obronę: wspólny moduł historii (kontrakt pod integrację z modułem wypożyczeń Mateusza P. i API).
# Funkcja zarejestruj_zdarzenie jest zawsze wywoływana WEWNĄTRZ tej samej transakcji (transaction.atomic),
# co zmiana rezerwacji/decyzji. Jeśli zapis rezerwacji wycofa się przez kolizję lub deadlock,
# wpis historii też się cofnie i nie powstaną fałszywe zdarzenia o operacji, która nie przeszła.
def zarejestruj_zdarzenie(
    *,
    rodzaj_operacji,
    wykonawca,
    opis,
    rezerwacja=None,
    zasob=None,
    dotyczy_uzytkownika=None,
    **dodatkowe_powiazania,
):
    """
    Zapisuje pojedyncze zdarzenie audytowe z czasem serwera.
    Obsługuje też opcjonalne przyszłe pola (np. wypozyczenie=...), gdy zostaną dodane w migracji wypożyczeń.
    """
    wypozyczenie = dodatkowe_powiazania.get("wypozyczenie")
    if rezerwacja is None and wypozyczenie is not None:
        rezerwacja = getattr(wypozyczenie, "rezerwacja", None)

    if zasob is None and rezerwacja is not None and rezerwacja.zasob_id:
        zasob = rezerwacja.zasob
    if zasob is None and wypozyczenie is not None:
        egzemplarz = getattr(wypozyczenie, "egzemplarz_sprzetu", None) or getattr(
            wypozyczenie, "egzemplarz", None
        )
        zasob = getattr(wypozyczenie, "zasob", None) or getattr(
            egzemplarz, "zasob", None
        )

    pola = {
        "rodzaj_operacji": rodzaj_operacji,
        "czas": timezone.now(),
        "opis": opis.strip(),
        "wykonawca": wykonawca,
        "rezerwacja": rezerwacja,
        "zasob": zasob,
        "dotyczy_uzytkownika": dotyczy_uzytkownika,
    }

    # Gdy moduł wypożyczeń doda klucz obcy `wypozyczenie` do ZdarzenieHistorii, obsłużymy go bez zmiany sygnatury.
    dostepne_pola = {f.name for f in ZdarzenieHistorii._meta.get_fields()}
    for nazwa_pola, wartosc in dodatkowe_powiazania.items():
        if nazwa_pola in dostepne_pola:
            pola[nazwa_pola] = wartosc

    if (
        pola["rezerwacja"] is None
        and pola["zasob"] is None
        and pola["dotyczy_uzytkownika"] is None
    ):
        raise ValidationError(
            "Zdarzenie historii musi wskazywać przynajmniej jeden obiekt (rezerwację, zasób lub użytkownika)."
        )

    return ZdarzenieHistorii.objects.create(**pola)


def czy_moze_widziec_historie_rezerwacji(uzytkownik, rezerwacja):
    """
    Weryfikuje prawo wglądu do historii danej rezerwacji:
    - właściciel widzi tylko swoje zgłoszenia,
    - administrator widzi wszystkie,
    - obsługa widzi historię zatwierdzonych rezerwacji sprzętu (potrzebne przy wydaniach/zwrotach).
    """
    if not uzytkownik or not getattr(uzytkownik, "is_authenticated", False):
        return False
    if not getattr(uzytkownik, "is_active", False):
        return False
    if rezerwacja.uzytkownik_id == uzytkownik.id:
        return True
    if czy_administrator(uzytkownik):
        return True
    if (
        czy_obsluga(uzytkownik)
        and rezerwacja.zasob.typ == rezerwacja.zasob.Typ.SPRZET
    ):
        return True
    return False


def pobierz_historie_rezerwacji(rezerwacja, *, przegladajacy):
    """Zwraca chronologiczną listę zdarzeń historii rezerwacji po weryfikacji uprawnień."""
    if not czy_moze_widziec_historie_rezerwacji(przegladajacy, rezerwacja):
        raise PermissionDenied("Brak uprawnień do podglądu historii tej rezerwacji.")

    return (
        ZdarzenieHistorii.objects.filter(rezerwacja=rezerwacja)
        .select_related("wykonawca", "zasob")
        .order_by("-czas", "-id")
    )
