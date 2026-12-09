"""Klient HTTP API UniBook.

Klient nie zależy od Qt, dzięki czemu można go testować bez interfejsu.
Wywołania są blokujące, dlatego interfejs uruchamia je w wątkach roboczych.

Adresy i pola odpowiadają propozycji kontraktu opisanej w
desktop/KONTRAKT_API_DESKTOP.md. Ostateczny kontrakt zatwierdza autor API.
"""

from __future__ import annotations

import threading
import uuid
from typing import Any, Callable, TypeVar
from urllib.parse import urljoin

import requests

from . import bledy
from .modele import Osoba, Rezerwacja, Sesja, Strona, Wypozyczenie, Zdarzenie, data_do_api

ROZMIAR_STRONY = 20
NAGLOWEK_DANYCH_TESTOWYCH = "X-UniBook-Dane-Testowe"

T = TypeVar("T")


def nowy_klucz_operacji() -> str:
    """Klucz idempotencji jednej operacji zapisu (nagłówek Idempotency-Key)."""
    return str(uuid.uuid4())


def _polaczenie_nienawiazane(exc: BaseException) -> bool:
    """Sprawdza, czy błąd powstał przed wysłaniem żądania do serwera.

    Odmowa połączenia lub błąd DNS oznacza, że serwer nie otrzymał żądania.
    Zerwanie połączenia po wysłaniu danych takiej pewności nie daje.
    """
    from urllib3.exceptions import NewConnectionError

    if isinstance(exc, requests.exceptions.ConnectTimeout):
        return True
    widziane: set[int] = set()
    kolejka: list[Any] = [exc]
    while kolejka:
        biezacy = kolejka.pop()
        if biezacy is None or id(biezacy) in widziane:
            continue
        widziane.add(id(biezacy))
        if isinstance(biezacy, NewConnectionError):
            return True
        if isinstance(biezacy, BaseException):
            kolejka.extend([biezacy.__cause__, biezacy.__context__, getattr(biezacy, "reason", None)])
            kolejka.extend(a for a in biezacy.args if isinstance(a, BaseException))
    return False


class KlientApi:
    def __init__(self, adres_api: str, limity: tuple[float, float] = (5.0, 15.0)):
        self.adres_api = adres_api
        self.limity = limity
        self._token: str | None = None
        self._watek = threading.local()
        self._blokada = threading.Lock()
        self.dane_testowe = False

    # --- stan sesji -------------------------------------------------------

    @property
    def zalogowany(self) -> bool:
        return self._token is not None

    def _sesja_http(self) -> requests.Session:
        sesja = getattr(self._watek, "sesja", None)
        if sesja is None:
            sesja = requests.Session()
            sesja.headers.update({"Accept": "application/json", "User-Agent": "UniBook-Desktop/0.1"})
            self._watek.sesja = sesja
        return sesja

    # --- niskopoziomowe żądanie ------------------------------------------

    def _zadanie(self, metoda: str, sciezka: str, *, params: dict | None = None,
                 json: Any = None, naglowki: dict | None = None, token: str | None = None,
                 z_tokenem: bool = True, logowanie: bool = False) -> Any:
        adres = urljoin(self.adres_api, sciezka)
        zapis = metoda.upper() not in ("GET", "HEAD", "OPTIONS")
        h = dict(naglowki or {})
        if z_tokenem:
            uzyty = token if token is not None else self._token
            if uzyty is None:
                raise bledy.SesjaWygasla("Brak aktywnej sesji. Zaloguj się.")
            h["Authorization"] = f"Token {uzyty}"
        if params:
            params = {k: v for k, v in params.items() if v is not None and v != ""}
        try:
            odp = self._sesja_http().request(
                metoda, adres, params=params, json=json, headers=h, timeout=self.limity
            )
        except requests.exceptions.Timeout as exc:
            if _polaczenie_nienawiazane(exc):
                raise bledy.BrakPolaczenia(
                    "Przekroczono czas nawiązywania połączenia z serwerem."
                ) from exc
            raise bledy.BrakOdpowiedzi(
                "Serwer nie odpowiedział w wyznaczonym czasie.", zapis=zapis
            ) from exc
        except requests.exceptions.ConnectionError as exc:
            if _polaczenie_nienawiazane(exc):
                raise bledy.BrakPolaczenia() from exc
            raise bledy.BrakOdpowiedzi(
                "Połączenie zostało przerwane przed otrzymaniem odpowiedzi.", zapis=zapis
            ) from exc
        except requests.exceptions.RequestException as exc:
            raise bledy.BrakPolaczenia(f"Błąd żądania: {exc.__class__.__name__}.") from exc

        if odp.headers.get(NAGLOWEK_DANYCH_TESTOWYCH) == "1":
            self.dane_testowe = True
        return self._obsluz_odpowiedz(odp, logowanie=logowanie)

    def _obsluz_odpowiedz(self, odp: requests.Response, *, logowanie: bool) -> Any:
        status = odp.status_code
        tresc: Any = None
        if status != 204 and odp.content:
            try:
                tresc = odp.json()
            except ValueError:
                if status >= 500:
                    raise bledy.BladSerwera(status=status)
                raise bledy.NieprawidlowaOdpowiedz(
                    f"Serwer zwrócił odpowiedź, która nie jest JSON (HTTP {status}).", status=status
                )

        if 200 <= status < 300:
            return tresc

        kod = komunikat = None
        pola: dict = {}
        if isinstance(tresc, dict):
            kod = tresc.get("kod") if isinstance(tresc.get("kod"), str) else None
            komunikat = tresc.get("komunikat") if isinstance(tresc.get("komunikat"), str) else None
            if isinstance(tresc.get("bledy_pol"), dict):
                pola = tresc["bledy_pol"]
            elif isinstance(tresc.get("pola"), dict):
                pola = tresc["pola"]
        argumenty = dict(kod=kod, status=status, pola=pola)

        if status == 401:
            if logowanie:
                raise bledy.BledneDane(komunikat, **argumenty)
            with self._blokada:
                self._token = None
            raise bledy.SesjaWygasla(None, **argumenty)
        if status == 403:
            if (kod or "").lower() == "konto_nieaktywne":
                raise bledy.KontoNieaktywne(komunikat, **argumenty)
            raise bledy.BrakUprawnien(komunikat, **argumenty)
        if status == 404:
            raise bledy.NieZnaleziono(komunikat, **argumenty)
        if status == 409:
            raise bledy.Konflikt(komunikat, **argumenty)
        if status in (400, 422):
            raise bledy.BladWalidacji(komunikat, **argumenty)
        if status in (501, 503) and komunikat:
            raise bledy.BladSerwera(komunikat, **argumenty)
        if status >= 500:
            raise bledy.BladSerwera(None, **argumenty)
        raise bledy.NieprawidlowaOdpowiedz(
            komunikat or f"Nieoczekiwany kod odpowiedzi HTTP {status}.", **argumenty
        )

    @staticmethod
    def _parsuj(parser: Callable[[Any], T], dane: Any) -> T:
        try:
            return parser(dane)
        except bledy.BladApi:
            raise
        except (TypeError, KeyError, AttributeError, ValueError) as exc:
            raise bledy.NieprawidlowaOdpowiedz() from exc

    def _strona(self, sciezka: str, parser: Callable[[Any], T], strona: int, params: dict) -> Strona[T]:
        strona = max(1, int(strona))
        p = dict(params)
        p.update(page=strona, page_size=ROZMIAR_STRONY)
        dane = self._zadanie("GET", sciezka, params=p)
        return self._parsuj(lambda d: Strona.z_json(d, parser, strona, ROZMIAR_STRONY), dane)

    # --- uwierzytelnianie --------------------------------------------------

    def zaloguj(self, login: str, haslo: str) -> Sesja:
        dane = self._zadanie(
            "POST", "auth/login/", json={"username": login, "password": haslo},
            z_tokenem=False, logowanie=True,
        )
        if not isinstance(dane, dict) or not isinstance(dane.get("token"), str) or not dane["token"]:
            raise bledy.NieprawidlowaOdpowiedz("Odpowiedź logowania nie zawiera tokenu.")
        uzytkownik = self._parsuj(Osoba.z_json, dane.get("uzytkownik"))
        with self._blokada:
            self._token = dane["token"]
        return Sesja(token=dane["token"], uzytkownik=uzytkownik, dane_testowe=self.dane_testowe)

    def odbierz_token(self) -> str | None:
        """Usuwa token z pamięci klienta i zwraca go do unieważnienia na serwerze."""
        with self._blokada:
            token, self._token = self._token, None
        self.dane_testowe = False
        return token

    def uniewaznij_token(self, token: str | None) -> None:
        """Unieważnia token na serwerze. Błąd sieci nie przywraca sesji w programie."""
        if token is None:
            return
        try:
            self._zadanie("POST", "auth/logout/", token=token)
        except bledy.SesjaWygasla:
            pass

    def wyloguj(self) -> None:
        self.uniewaznij_token(self.odbierz_token())

    def zapomnij_sesje(self) -> None:
        with self._blokada:
            self._token = None
        self.dane_testowe = False

    def ja(self) -> Osoba:
        return self._parsuj(Osoba.z_json, self._zadanie("GET", "auth/me/"))

    # --- rezerwacje do obsługi ---------------------------------------------

    def rezerwacje_do_obslugi(self, *, szukaj: str = "", od=None, do=None,
                              tylko_do_wydania: bool = True, strona: int = 1) -> Strona[Rezerwacja]:
        fraza = szukaj.strip()
        params = {
            "fraza": fraza,
            "od": data_do_api(od) if od else None,
            "do": data_do_api(do) if do else None,
            "tylko_niewydane": "true" if tylko_do_wydania else None,
        }
        return self._strona("obsluga/rezerwacje/", Rezerwacja.z_json, strona, params)

    def rezerwacja(self, rezerwacja_id: int) -> Rezerwacja:
        dane = self._zadanie("GET", f"rezerwacje/{int(rezerwacja_id)}/")
        return self._parsuj(Rezerwacja.z_json, dane)

    # --- wydania i zwroty ---------------------------------------------------

    def wydaj(self, rezerwacja_id: int, uwagi: str, klucz_operacji: str,
              numer_inwentarzowy: str = "") -> Wypozyczenie:
        cialo: dict[str, Any] = {"uwagi_wydania": uwagi}
        if numer_inwentarzowy:
            cialo["numer_inwentarzowy"] = numer_inwentarzowy
        dane = self._zadanie(
            "POST", f"rezerwacje/{int(rezerwacja_id)}/wydaj/",
            json=cialo,
            naglowki={"Idempotency-Key": klucz_operacji},
        )
        return self._parsuj(Wypozyczenie.z_json, dane)

    def wypozyczenia(self, *, otwarte: bool | None = True, opoznione: bool | None = None,
                     szukaj: str = "", strona: int = 1) -> Strona[Wypozyczenie]:
        if opoznione is True:
            stan = "opoznione"
        elif otwarte is True:
            stan = "otwarte"
        elif otwarte is False:
            stan = "zwrocone"
        else:
            stan = "wszystkie"
        params = {
            "stan": stan,
            "fraza": szukaj.strip(),
        }
        return self._strona("wypozyczenia/", Wypozyczenie.z_json, strona, params)

    def wypozyczenie(self, wypozyczenie_id: int) -> Wypozyczenie:
        dane = self._zadanie("GET", f"wypozyczenia/{int(wypozyczenie_id)}/")
        return self._parsuj(Wypozyczenie.z_json, dane)

    def zwrot(self, wypozyczenie_id: int, uwagi: str, stan_techniczny: str,
              klucz_operacji: str) -> Wypozyczenie:
        dane = self._zadanie(
            "POST", f"wypozyczenia/{int(wypozyczenie_id)}/zwrot/",
            json={"uwagi_zwrotu": uwagi, "stan_techniczny": stan_techniczny},
            naglowki={"Idempotency-Key": klucz_operacji},
        )
        return self._parsuj(Wypozyczenie.z_json, dane)

    # --- historia -----------------------------------------------------------

    def historia(self, *, rodzaj: str = "", od=None, do=None, strona: int = 1) -> Strona[Zdarzenie]:
        mapowanie_rodzajow = {
            "WYDANIE": "WYDANIE_SPRZETU",
            "ZWROT": "ZWROT_SPRZETU",
        }
        rodzaj_api = mapowanie_rodzajow.get(rodzaj, rodzaj)
        params = {
            "rodzaj_operacji": rodzaj_api,
            "od": data_do_api(od) if od else None,
            "do": data_do_api(do) if do else None,
        }
        return self._strona("historia/", Zdarzenie.z_json, strona, params)
