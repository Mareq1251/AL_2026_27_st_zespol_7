"""
Adapter integracyjny dla modułu wypożyczeń Mateusza Perkowskiego (MD-06).

Moduł `feature/wypozyczenia-historia` (modele Sala, EgzemplarzSprzetu, Wypozyczenie
oraz funkcje biznesowe wydania i zwrotu) nie jest jeszcze scalony do repozytorium.
Ten adapter izoluje punkt integracji: po dodaniu modelu Wypozyczenie i funkcji
domenowych wystarczy podpiąć ich wywołania w jednym miejscu bez zmiany kontraktu HTTP.
"""

from django.apps import apps
from django.core.exceptions import ObjectDoesNotExist

from .exceptions import ModulWypozyczenNiedostepnyException


def pobierz_model_wypozyczenia():
    """Zwraca klasę modelu katalog.Wypozyczenie lub None, jeśli nie istnieje jeszcze w projekcie."""
    try:
        return apps.get_model("katalog", "Wypozyczenie")
    except LookupError:
        return None


def czy_modul_wypozyczen_dostepny():
    return pobierz_model_wypozyczenia() is not None


def pobierz_id_wypozyczenia_rezerwacji(rezerwacja):
    """Zwraca ID powiązanego wypożyczenia, jeśli model Wypozyczenie istnieje w schemacie."""
    if not czy_modul_wypozyczen_dostepny():
        return None
    try:
        wypozyczenie = getattr(rezerwacja, "wypozyczenie", None)
    except ObjectDoesNotExist:
        return None
    return getattr(wypozyczenie, "pk", None)


def wykonaj_wydanie_sprzetu(
    *, rezerwacja, wykonawca, uwagi_wydania="", numer_inwentarzowy=""
):
    """
    Punkt podpięcia funkcji wydania sprzętu z modułu Mateusza Perkowskiego.
    Przed scaleniem modułu wypożyczeń zawsze zgłasza kontrolowany błąd 501.
    """
    raise ModulWypozyczenNiedostepnyException(
        "Operacja wydania sprzętu wymaga scalenia modułu wypożyczeń (Mateusz Perkowski)."
    )


def pobierz_liste_wypozyczen(
    *,
    uzytkownik,
    stan="wszystkie",
    zasob_id=None,
    rezerwacja_id=None,
    fraza="",
):
    """
    Punkt podpięcia odczytu listy wypożyczeń (otwarte, opóźnione, zwrócone).
    Przed scaleniem modułu wypożyczeń zawsze zgłasza kontrolowany błąd 501.
    """
    raise ModulWypozyczenNiedostepnyException(
        "Odczyt wypożyczeń wymaga scalenia modułu wypożyczeń (Mateusz Perkowski)."
    )


def pobierz_szczegoly_wypozyczenia(*, wypozyczenie_id, uzytkownik):
    """
    Punkt podpięcia odczytu szczegółów wypożyczenia.
    Przed scaleniem modułu wypożyczeń zawsze zgłasza kontrolowany błąd 501.
    """
    raise ModulWypozyczenNiedostepnyException(
        "Odczyt szczegółów wypożyczenia wymaga scalenia modułu wypożyczeń (Mateusz Perkowski)."
    )


def wykonaj_zwrot_sprzetu(
    *, wypozyczenie_id, wykonawca, uwagi_zwrotu="", stan_techniczny=""
):
    """
    Punkt podpięcia funkcji zwrotu sprzętu z modułu Mateusza Perkowskiego.
    Przed scaleniem modułu wypożyczeń zawsze zgłasza kontrolowany błąd 501.
    """
    raise ModulWypozyczenNiedostepnyException(
        "Operacja zwrotu sprzętu wymaga scalenia modułu wypożyczeń (Mateusz Perkowski)."
    )
