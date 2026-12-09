"""Wyjątki klienta API.

Każdy błąd ma czytelny komunikat dla obsługi oraz, jeśli serwer go podał,
kod błędu i błędy pól zgodne z formatem {"kod", "komunikat", "pola"}.
"""

from __future__ import annotations


class BladApi(Exception):
    """Wspólna klasa błędów komunikacji z API."""

    domyslny_komunikat = "Wystąpił błąd komunikacji z serwerem."

    def __init__(self, komunikat: str | None = None, *, kod: str | None = None,
                 status: int | None = None, pola: dict | None = None):
        self.komunikat = komunikat or self.domyslny_komunikat
        self.kod = kod
        self.status = status
        self.pola = pola or {}
        super().__init__(self.komunikat)


class BrakPolaczenia(BladApi):
    """Nie udało się nawiązać połączenia. Żądanie nie dotarło do serwera."""

    domyslny_komunikat = (
        "Nie można połączyć się z serwerem. Sprawdź połączenie sieciowe i adres serwera."
    )


class BrakOdpowiedzi(BladApi):
    """Żądanie mogło dotrzeć do serwera, ale odpowiedź nie nadeszła.

    Dla operacji zapisu oznacza to, że stan jest nieznany i trzeba go
    sprawdzić przed ewentualnym ponowieniem.
    """

    domyslny_komunikat = "Serwer nie odpowiedział w wyznaczonym czasie."

    def __init__(self, komunikat: str | None = None, *, zapis: bool = False, **kw):
        super().__init__(komunikat, **kw)
        self.zapis = zapis


class BledneDane(BladApi):
    domyslny_komunikat = "Nieprawidłowy login lub hasło."


class KontoNieaktywne(BladApi):
    domyslny_komunikat = "Konto jest nieaktywne. Skontaktuj się z administratorem."


class SesjaWygasla(BladApi):
    domyslny_komunikat = "Sesja wygasła. Zaloguj się ponownie."


class BrakUprawnien(BladApi):
    domyslny_komunikat = "Brak uprawnień do wykonania tej operacji."


class NieZnaleziono(BladApi):
    domyslny_komunikat = "Nie znaleziono obiektu. Mógł zostać usunięty lub zmieniony."


class BladWalidacji(BladApi):
    domyslny_komunikat = "Serwer odrzucił przesłane dane."


class Konflikt(BladApi):
    """Stan obiektu na serwerze nie pozwala na operację (HTTP 409)."""

    domyslny_komunikat = "Stan danych zmienił się. Odśwież widok i spróbuj ponownie."


class BladSerwera(BladApi):
    domyslny_komunikat = "Wystąpił błąd po stronie serwera. Spróbuj ponownie później."


class NieprawidlowaOdpowiedz(BladApi):
    domyslny_komunikat = "Serwer zwrócił odpowiedź w nieoczekiwanym formacie."
