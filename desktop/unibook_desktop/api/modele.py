"""Obiekty danych przekazywane przez API i ich odczyt z JSON.

Całe odwzorowanie nazw pól API znajduje się w tym pliku. Po zatwierdzeniu
ostatecznego kontraktu przez autora API zmiany nazw pól wprowadza się tutaj.

Daty z API mają format ISO 8601 ze strefą czasową. W programie są
przechowywane jako daty świadome strefy, a wyświetlane w Europe/Warsaw.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Generic, TypeVar
from zoneinfo import ZoneInfo

from .bledy import NieprawidlowaOdpowiedz

STREFA = ZoneInfo("Europe/Warsaw")

ROLE_OBSLUGI = frozenset({"OBSLUGA", "ADMINISTRATOR"})

NAZWY_ROL = {
    "STUDENT": "student",
    "PRACOWNIK": "pracownik",
    "ADMINISTRATOR": "administrator",
    "OBSLUGA": "obsługa",
}

NAZWY_ZDARZEN = {
    "WYDANIE": "Wydanie sprzętu",
    "WYDANIE_SPRZETU": "Wydanie sprzętu",
    "ZWROT": "Zwrot sprzętu",
    "ZWROT_SPRZETU": "Zwrot sprzętu",
    "ZATWIERDZENIE": "Zatwierdzenie rezerwacji",
    "ZATWIERDZENIE_REZERWACJI": "Zatwierdzenie rezerwacji",
    "ODRZUCENIE": "Odrzucenie rezerwacji",
    "ODRZUCENIE_REZERWACJI": "Odrzucenie rezerwacji",
    "UTWORZENIE": "Utworzenie rezerwacji",
    "UTWORZENIE_REZERWACJI": "Utworzenie rezerwacji",
    "ANULOWANIE": "Anulowanie rezerwacji",
    "ANULOWANIE_REZERWACJI": "Anulowanie rezerwacji",
    "EDYCJA": "Edycja rezerwacji",
    "EDYCJA_REZERWACJI": "Edycja rezerwacji",
    "ZMIANA_ZASOBU": "Zmiana zasobu",
    "ZMIANA_KONTA": "Operacja na koncie",
}

STANY_TECHNICZNE = {
    "SPRAWNY": "Sprawny",
    "DO_PRZEGLADU": "Wymaga przeglądu",
    "USZKODZONY": "Uszkodzony",
}


# --- daty -----------------------------------------------------------------

def czytaj_date(wartosc: Any, pole: str = "data") -> datetime:
    if not isinstance(wartosc, str) or not wartosc:
        raise NieprawidlowaOdpowiedz(f"Brak poprawnej daty w polu {pole}.")
    tekst = wartosc.strip()
    if tekst.endswith("Z"):
        tekst = tekst[:-1] + "+00:00"
    try:
        data = datetime.fromisoformat(tekst)
    except ValueError as exc:
        raise NieprawidlowaOdpowiedz(f"Niepoprawna data w polu {pole}: {wartosc!r}.") from exc
    if data.tzinfo is None:
        raise NieprawidlowaOdpowiedz(f"Data w polu {pole} nie zawiera strefy czasowej.")
    return data


def czytaj_date_opcjonalna(wartosc: Any, pole: str = "data") -> datetime | None:
    if wartosc is None:
        return None
    return czytaj_date(wartosc, pole)


def pokaz_date(data: datetime | None, z_sekundami: bool = False) -> str:
    """Formatuje datę w strefie Europe/Warsaw, np. 09.12.2026 10:00."""
    if data is None:
        return "—"
    lokalna = data.astimezone(STREFA)
    return lokalna.strftime("%d.%m.%Y %H:%M:%S" if z_sekundami else "%d.%m.%Y %H:%M")


def data_do_api(data: datetime) -> str:
    """Zamienia datę na ISO 8601. Data bez strefy jest traktowana jako czas warszawski."""
    if data.tzinfo is None:
        data = data.replace(tzinfo=STREFA)
    return data.isoformat()


# --- pomocnicze -----------------------------------------------------------

def _slownik(dane: Any, nazwa: str) -> dict:
    if not isinstance(dane, dict):
        raise NieprawidlowaOdpowiedz(f"Oczekiwano obiektu {nazwa}.")
    return dane


def _pole(dane: dict, klucz: str, typ: type, *, nazwa: str = "") -> Any:
    if klucz not in dane:
        raise NieprawidlowaOdpowiedz(f"Brak pola {klucz} w obiekcie {nazwa or 'odpowiedzi'}.")
    wartosc = dane[klucz]
    # bool jest podklasą int w Pythonie, więc True nie może uchodzić za identyfikator.
    if isinstance(wartosc, bool) and typ is not bool or not isinstance(wartosc, typ):
        raise NieprawidlowaOdpowiedz(f"Pole {klucz} ma niepoprawny typ.")
    return wartosc


def _tekst(dane: dict, klucz: str) -> str:
    wartosc = dane.get(klucz)
    return wartosc if isinstance(wartosc, str) else ""


# --- obiekty --------------------------------------------------------------

@dataclass(frozen=True)
class Osoba:
    id: int
    username: str
    imie: str = ""
    nazwisko: str = ""
    role: tuple[str, ...] = ()

    @property
    def nazwa(self) -> str:
        pelna = f"{self.imie} {self.nazwisko}".strip()
        return f"{pelna} ({self.username})" if pelna else self.username

    @property
    def opis_rol(self) -> str:
        return ", ".join(NAZWY_ROL.get(r, r.lower()) for r in self.role) or "brak roli"

    @property
    def jest_obsluga(self) -> bool:
        return bool(ROLE_OBSLUGI.intersection(self.role))

    @classmethod
    def z_json(cls, dane: Any) -> "Osoba":
        d = _slownik(dane, "użytkownika")
        if "role" in d:
            role = d.get("role")
            if isinstance(role, str):
                role = [role]
            if not isinstance(role, list) or not all(isinstance(r, str) for r in role):
                raise NieprawidlowaOdpowiedz("Pole role ma niepoprawny format.")
        elif "rola" in d:
            surowa_rola = d.get("rola")
            if surowa_rola is None:
                role = []
            elif isinstance(surowa_rola, str):
                role = [surowa_rola] if surowa_rola.strip() else []
            else:
                raise NieprawidlowaOdpowiedz("Pole rola ma niepoprawny format.")
        else:
            role = []
        return cls(
            id=_pole(d, "id", int, nazwa="użytkownika"),
            username=_pole(d, "username", str, nazwa="użytkownika"),
            imie=_tekst(d, "imie") or _tekst(d, "first_name"),
            nazwisko=_tekst(d, "nazwisko") or _tekst(d, "last_name"),
            role=tuple(r.strip().upper() for r in role if r.strip()),
        )


def _osoba_opcjonalna(dane: Any) -> Osoba | None:
    return None if dane is None else Osoba.z_json(dane)


@dataclass(frozen=True)
class Zasob:
    id: int
    nazwa: str
    typ: str
    lokalizacja: str = ""
    aktywny: bool = True

    @property
    def jest_sprzetem(self) -> bool:
        return self.typ == "SPRZET"

    @classmethod
    def z_json(cls, dane: Any) -> "Zasob":
        d = _slownik(dane, "zasobu")
        surowy_aktywny = d.get("aktywny", True)
        if not isinstance(surowy_aktywny, bool):
            surowy_aktywny = True
        return cls(
            id=_pole(d, "id", int, nazwa="zasobu"),
            nazwa=_pole(d, "nazwa", str, nazwa="zasobu"),
            typ=_pole(d, "typ", str, nazwa="zasobu"),
            lokalizacja=_tekst(d, "lokalizacja"),
            aktywny=surowy_aktywny,
        )


@dataclass(frozen=True)
class Egzemplarz:
    id: int
    numer_inwentarzowy: str
    model: str = ""
    stan_techniczny: str = ""

    @property
    def opis(self) -> str:
        return f"{self.numer_inwentarzowy} — {self.model}" if self.model else self.numer_inwentarzowy

    @classmethod
    def z_json(cls, dane: Any) -> "Egzemplarz":
        d = _slownik(dane, "egzemplarza")
        egz_id = (
            _pole(d, "id", int, nazwa="egzemplarza")
            if "id" in d and d["id"] is not None
            else 0
        )
        return cls(
            id=egz_id,
            numer_inwentarzowy=_pole(d, "numer_inwentarzowy", str, nazwa="egzemplarza"),
            model=_tekst(d, "model"),
            stan_techniczny=_tekst(d, "stan_techniczny"),
        )


@dataclass(frozen=True)
class SkrotWypozyczenia:
    id: int
    wydano: datetime
    zwrocono: datetime | None

    @classmethod
    def z_json(cls, dane: Any) -> "SkrotWypozyczenia":
        d = _slownik(dane, "wypożyczenia")
        return cls(
            id=_pole(d, "id", int, nazwa="wypożyczenia"),
            wydano=czytaj_date(d.get("wydano"), "wydano"),
            zwrocono=czytaj_date_opcjonalna(d.get("zwrocono"), "zwrocono"),
        )


@dataclass(frozen=True)
class Rezerwacja:
    id: int
    status: str
    poczatek: datetime
    koniec: datetime
    cel: str
    uzytkownik: Osoba
    zasob: Zasob
    egzemplarz: Egzemplarz | None
    wypozyczenie: SkrotWypozyczenia | None = None
    mozna_wydac: bool = False
    powod_blokady: str = ""
    sprzet_wydany: bool = False
    wypozyczenie_id: int | None = None

    @property
    def opis_stanu(self) -> str:
        if self.wypozyczenie is not None:
            return "Zwrócono" if self.wypozyczenie.zwrocono else "Wydano"
        if self.sprzet_wydany:
            return "Wydano"
        if self.mozna_wydac:
            return "Do wydania"
        return f"Zablokowane: {self.powod_blokady}" if self.powod_blokady else "Zablokowane"

    @classmethod
    def z_json(cls, dane: Any) -> "Rezerwacja":
        d = _slownik(dane, "rezerwacji")
        egz = d.get("egzemplarz") if d.get("egzemplarz") is not None else d.get("egzemplarz_sprzetu")
        if isinstance(egz, dict) and egz.get("numer_inwentarzowy") is None:
            egz = None
        wyp = d.get("wypozyczenie")
        wyp_obj = None if wyp is None else SkrotWypozyczenia.z_json(wyp)
        zasob_obj = Zasob.z_json(d.get("zasob"))
        status = _pole(d, "status", str, nazwa="rezerwacji")
        sprzet_wydany = (d.get("sprzet_wydany") is True) or (wyp_obj is not None)
        surowe_wyp_id = d.get("wypozyczenie_id")
        wyp_id = (
            surowe_wyp_id
            if isinstance(surowe_wyp_id, int) and not isinstance(surowe_wyp_id, bool)
            else (wyp_obj.id if wyp_obj is not None else None)
        )
        if "mozna_wydac" in d:
            mozna = d.get("mozna_wydac") is True
        else:
            mozna = (
                status == "ZATWIERDZONA"
                and zasob_obj.jest_sprzetem
                and zasob_obj.aktywny
                and not sprzet_wydany
            )
        powod = _tekst(d, "powod_blokady")
        if not mozna and not powod and not sprzet_wydany:
            if not zasob_obj.jest_sprzetem:
                powod = "Rezerwacja dotyczy sali, a nie sprzętu."
            elif not zasob_obj.aktywny:
                powod = "Zasób jest nieaktywny."
            elif status != "ZATWIERDZONA":
                powod = "Rezerwacja nie ma statusu Zatwierdzona."
        return cls(
            id=_pole(d, "id", int, nazwa="rezerwacji"),
            status=status,
            poczatek=czytaj_date(d.get("poczatek"), "poczatek"),
            koniec=czytaj_date(d.get("koniec"), "koniec"),
            cel=_tekst(d, "cel"),
            uzytkownik=Osoba.z_json(d.get("uzytkownik")),
            zasob=zasob_obj,
            egzemplarz=None if egz is None else Egzemplarz.z_json(egz),
            wypozyczenie=wyp_obj,
            mozna_wydac=mozna,
            powod_blokady=powod,
            sprzet_wydany=sprzet_wydany,
            wypozyczenie_id=wyp_id,
        )


@dataclass(frozen=True)
class Wypozyczenie:
    id: int
    rezerwacja_id: int
    zasob: Zasob
    egzemplarz: Egzemplarz
    uzytkownik: Osoba
    termin_zwrotu: datetime
    wydano: datetime
    wydal: Osoba | None
    uwagi_wydania: str = ""
    zwrocono: datetime | None = None
    przyjal: Osoba | None = None
    uwagi_zwrotu: str = ""
    stan_po_zwrocie: str = ""
    opoznione: bool = False

    @property
    def otwarte(self) -> bool:
        return self.zwrocono is None

    @property
    def opis_stanu(self) -> str:
        if self.zwrocono is not None:
            return "Zwrócone po terminie" if self.zwrocono > self.termin_zwrotu else "Zwrócone"
        return "Opóźnione" if self.opoznione else "Otwarte"

    @classmethod
    def z_json(cls, dane: Any) -> "Wypozyczenie":
        d = _slownik(dane, "wypożyczenia")
        if isinstance(d.get("rezerwacja"), dict):
            rez = _slownik(d.get("rezerwacja"), "rezerwacji")
            rez_id = _pole(rez, "id", int, nazwa="rezerwacji")
            zasob_obj = Zasob.z_json(rez.get("zasob"))
            uzytkownik_obj = Osoba.z_json(rez.get("uzytkownik"))
            domyslny_koniec = rez.get("koniec")
        else:
            rez_id = _pole(d, "rezerwacja_id", int, nazwa="wypożyczenia")
            zasob_obj = Zasob.z_json(d.get("zasob"))
            uzytkownik_obj = Osoba.z_json(d.get("uzytkownik"))
            domyslny_koniec = None

        surowy_egz = (
            d.get("egzemplarz")
            if d.get("egzemplarz") is not None
            else d.get("egzemplarz_sprzetu")
        )
        if surowy_egz is None and "egzemplarz_sprzetu" in d:
            egz_obj = Egzemplarz(id=0, numer_inwentarzowy=zasob_obj.nazwa)
        else:
            egz_obj = Egzemplarz.z_json(surowy_egz)

        surowy_termin = (
            d.get("termin_zwrotu")
            if "termin_zwrotu" in d
            else d.get("planowany_koniec_rezerwacji", domyslny_koniec)
        )
        surowe_wydano = d.get("wydano") if "wydano" in d else d.get("data_wydania")
        surowe_zwrocono = d.get("zwrocono") if "zwrocono" in d else d.get("data_zwrotu")

        return cls(
            id=_pole(d, "id", int, nazwa="wypożyczenia"),
            rezerwacja_id=rez_id,
            zasob=zasob_obj,
            egzemplarz=egz_obj,
            uzytkownik=uzytkownik_obj,
            termin_zwrotu=czytaj_date(surowy_termin, "termin_zwrotu"),
            wydano=czytaj_date(surowe_wydano, "wydano"),
            wydal=_osoba_opcjonalna(d.get("wydal")),
            uwagi_wydania=_tekst(d, "uwagi_wydania"),
            zwrocono=czytaj_date_opcjonalna(surowe_zwrocono, "zwrocono"),
            przyjal=_osoba_opcjonalna(d.get("przyjal")),
            uwagi_zwrotu=_tekst(d, "uwagi_zwrotu"),
            stan_po_zwrocie=_tekst(d, "stan_po_zwrocie"),
            opoznione=d.get("opoznione") is True,
        )


@dataclass(frozen=True)
class Zdarzenie:
    id: int
    rodzaj: str
    czas: datetime
    opis: str
    wykonawca: Osoba | None
    rezerwacja_id: int | None = None
    wypozyczenie_id: int | None = None
    etykieta: str = ""

    @property
    def nazwa_rodzaju(self) -> str:
        return self.etykieta or NAZWY_ZDARZEN.get(self.rodzaj, self.rodzaj)

    @classmethod
    def z_json(cls, dane: Any) -> "Zdarzenie":
        d = _slownik(dane, "zdarzenia")
        rez = d.get("rezerwacja_id")
        wyp = d.get("wypozyczenie_id")
        klucz_rodzaju = "rodzaj_operacji" if "rodzaj_operacji" in d else "rodzaj"
        return cls(
            id=_pole(d, "id", int, nazwa="zdarzenia"),
            rodzaj=_pole(d, klucz_rodzaju, str, nazwa="zdarzenia"),
            czas=czytaj_date(d.get("czas"), "czas"),
            opis=_tekst(d, "opis"),
            wykonawca=_osoba_opcjonalna(d.get("wykonawca")),
            rezerwacja_id=rez if isinstance(rez, int) and not isinstance(rez, bool) else None,
            wypozyczenie_id=wyp if isinstance(wyp, int) and not isinstance(wyp, bool) else None,
            etykieta=_tekst(d, "rodzaj_operacji_etykieta"),
        )


T = TypeVar("T")


@dataclass(frozen=True)
class Strona(Generic[T]):
    """Jedna strona wyników listy z paginacją numerowaną."""

    elementy: list[T]
    liczba: int
    numer: int
    rozmiar: int
    jest_nastepna: bool
    jest_poprzednia: bool

    @property
    def liczba_stron(self) -> int:
        if self.liczba == 0 or self.rozmiar <= 0:
            return 1
        return (self.liczba + self.rozmiar - 1) // self.rozmiar

    @classmethod
    def z_json(cls, dane: Any, parser: Callable[[Any], T], numer: int, rozmiar: int) -> "Strona[T]":
        d = _slownik(dane, "listy")
        wyniki = d.get("results")
        if not isinstance(wyniki, list):
            raise NieprawidlowaOdpowiedz("Lista nie zawiera pola results.")
        liczba = d.get("count")
        if not isinstance(liczba, int) or isinstance(liczba, bool) or liczba < 0:
            raise NieprawidlowaOdpowiedz("Lista nie zawiera poprawnego pola count.")
        return cls(
            elementy=[parser(w) for w in wyniki],
            liczba=liczba,
            numer=numer,
            rozmiar=rozmiar,
            jest_nastepna=bool(d.get("next")),
            jest_poprzednia=bool(d.get("previous")),
        )


@dataclass
class Sesja:
    token: str
    uzytkownik: Osoba
    dane_testowe: bool = field(default=False)
