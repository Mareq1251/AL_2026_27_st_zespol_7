"""Bezpieczne wykonanie wydania i zwrotu po stronie klienta.

Reguły biznesowe (czy wolno wydać, czy wolno przyjąć zwrot) sprawdza
backend. Ten moduł odpowiada wyłącznie za zachowanie klienta, gdy
odpowiedź na zapis nie dotrze:

1. Klient nie ponawia zapisu automatycznie.
2. Najpierw pobiera aktualny stan przez API.
3. Jeżeli operacja jest zapisana, zwraca dane potwierdzone przez serwer.
4. Jeżeli nie jest zapisana, zgłasza ZapisNiepotwierdzony. Ponowienie
   przez użytkownika używa tego samego klucza operacji (Idempotency-Key),
   więc spóźnione pierwsze żądanie nie utworzy drugiego wydania.
"""

from __future__ import annotations

from dataclasses import dataclass

from .api import bledy
from .api.klient import KlientApi
from .api.modele import Rezerwacja, Wypozyczenie


class ZapisNiepotwierdzony(bledy.BladApi):
    domyslny_komunikat = (
        "Serwer nie potwierdził zapisu, a w systemie nie ma śladu tej operacji. "
        "Ponowienie użyje tego samego klucza operacji i nie utworzy duplikatu."
    )


class StanNieznany(bledy.BladApi):
    domyslny_komunikat = (
        "Nie otrzymano odpowiedzi na zapis i nie udało się sprawdzić stanu. "
        "Nie ponawiaj operacji przed odświeżeniem listy i sprawdzeniem, czy została zapisana."
    )


class OperacjaOdrzucona(bledy.Konflikt):
    """Konflikt stanu wraz z aktualnymi danymi pobranymi po odmowie."""

    def __init__(self, pierwotny: bledy.Konflikt, aktualne: object | None):
        super().__init__(pierwotny.komunikat, kod=pierwotny.kod, status=pierwotny.status,
                         pola=pierwotny.pola)
        self.aktualne = aktualne


@dataclass(frozen=True)
class WynikOperacji:
    wypozyczenie: Wypozyczenie
    # True, gdy odpowiedź na zapis zaginęła, a wynik potwierdzono odczytem stanu.
    potwierdzono_odczytem: bool = False


def _sprobuj(funkcja):
    try:
        return funkcja()
    except bledy.SesjaWygasla:
        raise
    except bledy.BladApi:
        return None


def wydaj_sprzet(klient: KlientApi, rezerwacja: Rezerwacja | int, uwagi: str,
                 klucz_operacji: str, numer_inwentarzowy: str = "") -> WynikOperacji:
    rez_id = rezerwacja.id if isinstance(rezerwacja, Rezerwacja) else int(rezerwacja)
    if not numer_inwentarzowy and isinstance(rezerwacja, Rezerwacja) and rezerwacja.egzemplarz:
        numer_inwentarzowy = rezerwacja.egzemplarz.numer_inwentarzowy
    try:
        return WynikOperacji(klient.wydaj(rez_id, uwagi, klucz_operacji, numer_inwentarzowy=numer_inwentarzowy))
    except bledy.BrakOdpowiedzi as zgubiona:
        try:
            aktualna = klient.rezerwacja(rez_id)
        except bledy.SesjaWygasla:
            raise
        except bledy.BladApi as exc:
            raise StanNieznany() from exc
        if aktualna.wypozyczenie is None and not aktualna.sprzet_wydany:
            raise ZapisNiepotwierdzony() from zgubiona
        wyp_id = (
            aktualna.wypozyczenie.id
            if aktualna.wypozyczenie is not None
            else aktualna.wypozyczenie_id
        )
        if wyp_id is None:
            raise StanNieznany(
                "Wydanie jest zapisane w systemie, ale brakuje identyfikatora wypożyczenia. "
                "Odśwież listę wypożyczeń."
            ) from zgubiona
        try:
            wyp = klient.wypozyczenie(wyp_id)
        except bledy.SesjaWygasla:
            raise
        except bledy.BladApi as exc:
            raise StanNieznany(
                "Wydanie jest zapisane w systemie, ale nie udało się pobrać jego szczegółów. "
                "Odśwież listę wypożyczeń."
            ) from exc
        return WynikOperacji(wyp, potwierdzono_odczytem=True)
    except bledy.Konflikt as konflikt:
        aktualna = _sprobuj(lambda: klient.rezerwacja(rez_id))
        raise OperacjaOdrzucona(konflikt, aktualna) from konflikt


def przyjmij_zwrot(klient: KlientApi, wypozyczenie_id: int, uwagi: str, stan_techniczny: str,
                   klucz_operacji: str) -> WynikOperacji:
    try:
        return WynikOperacji(klient.zwrot(wypozyczenie_id, uwagi, stan_techniczny, klucz_operacji))
    except bledy.BrakOdpowiedzi as zgubiona:
        try:
            aktualne = klient.wypozyczenie(wypozyczenie_id)
        except bledy.SesjaWygasla:
            raise
        except bledy.BladApi as exc:
            raise StanNieznany() from exc
        if aktualne.zwrocono is None:
            raise ZapisNiepotwierdzony() from zgubiona
        return WynikOperacji(aktualne, potwierdzono_odczytem=True)
    except bledy.Konflikt as konflikt:
        aktualne = _sprobuj(lambda: klient.wypozyczenie(wypozyczenie_id))
        raise OperacjaOdrzucona(konflikt, aktualne) from konflikt
