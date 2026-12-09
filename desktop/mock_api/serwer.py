"""SERWER TESTOWY API — DANE PRZYKŁADOWE.

Ten serwer NIE jest backendem UniBook. Służy wyłącznie do budowy i testów
interfejsu desktopu, dopóki API w Django nie jest gotowe. Odwzorowuje
proponowany kontrakt z desktop/KONTRAKT_API_DESKTOP.md i przechowuje dane
w pamięci. Każda odpowiedź ma nagłówek X-UniBook-Dane-Testowe: 1, a program
pokazuje wtedy czerwony pasek „Serwer testowy”.

Działanie desktopu na tym serwerze nie potwierdza integracji. Odbiór modułu
wymaga rzeczywistego API.

Uruchomienie (z katalogu desktop):
    python -m mock_api.serwer --port 8765

Konta testowe (hasło dla wszystkich: wartość UNIBOOK_MOCK_HASLO, domyślnie "demo"):
    obsluga_demo     rola OBSLUGA
    admin_demo       rola ADMINISTRATOR
    student_demo     rola STUDENT (brak dostępu do funkcji obsługi)
    nieaktywny_demo  konto nieaktywne
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

PREFIKS = "/api/v1/"
ROLE_OBSLUGI = {"OBSLUGA", "ADMINISTRATOR"}
STANY = {"SPRAWNY", "DO_PRZEGLADU", "USZKODZONY"}
# Reguła do uzgodnienia z Mateuszem Perkowskim: odbiór od 30 minut przed
# początkiem rezerwacji do jej końca.
WYPRZEDZENIE_ODBIORU = timedelta(minutes=30)


def teraz() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso(d: datetime | None) -> str | None:
    return None if d is None else d.isoformat()


class BladHttp(Exception):
    def __init__(self, status: int, kod: str, komunikat: str, pola: dict | None = None):
        super().__init__(komunikat)
        self.status, self.kod, self.komunikat, self.pola = status, kod, komunikat, pola or {}


@dataclass
class Awarie:
    """Sterowanie awariami w testach."""

    zerwij_przed_zapisem: int = 0   # liczba kolejnych zapisów odrzuconych bez zapisu i bez odpowiedzi
    zerwij_po_zapisie: int = 0      # liczba kolejnych zapisów wykonanych, ale bez odpowiedzi
    opoznienie_odczytu: float = 0.0  # sekundy opóźnienia odpowiedzi GET
    zepsuty_json: bool = False      # odpowiedzi GET niebędące JSON


@dataclass
class Magazyn:
    haslo: str = "demo"
    czas_sesji: timedelta = timedelta(hours=8)
    blokada: threading.RLock = field(default_factory=threading.RLock)
    uzytkownicy: dict = field(default_factory=dict)
    zasoby: dict = field(default_factory=dict)
    egzemplarze: dict = field(default_factory=dict)
    rezerwacje: dict = field(default_factory=dict)
    wypozyczenia: dict = field(default_factory=dict)
    zdarzenia: list = field(default_factory=list)
    tokeny: dict = field(default_factory=dict)
    idempotencja: dict = field(default_factory=dict)
    awarie: Awarie = field(default_factory=Awarie)
    _liczniki: dict = field(default_factory=dict)

    def nowe_id(self, rodzaj: str) -> int:
        self._liczniki[rodzaj] = self._liczniki.get(rodzaj, 0) + 1
        return self._liczniki[rodzaj]

    # --- dane startowe ----------------------------------------------------

    def zaladuj_dane_przykladowe(self) -> "Magazyn":
        t = teraz()
        for login, imie, nazwisko, role, aktywny in [
            ("obsluga_demo", "Olga", "Obsługowa", ["OBSLUGA"], True),
            ("admin_demo", "Adam", "Administrator", ["ADMINISTRATOR"], True),
            ("student_demo", "Stanisław", "Żak", ["STUDENT"], True),
            ("pracownik_demo", "Paweł", "Wykładowca", ["PRACOWNIK"], True),
            ("nieaktywny_demo", "Ignacy", "Nieaktywny", ["OBSLUGA"], False),
        ]:
            uid = self.nowe_id("uzytkownik")
            self.uzytkownicy[uid] = dict(id=uid, username=login, imie=imie, nazwisko=nazwisko,
                                         role=role, aktywny=aktywny)

        def zasob(nazwa, typ, lokalizacja, nr=None, model=""):
            zid = self.nowe_id("zasob")
            self.zasoby[zid] = dict(id=zid, nazwa=nazwa, typ=typ, lokalizacja=lokalizacja)
            if nr:
                eid = self.nowe_id("egzemplarz")
                self.egzemplarze[zid] = dict(id=eid, numer_inwentarzowy=nr, model=model,
                                             stan_techniczny="SPRAWNY")
            return zid

        projektor = zasob("Projektor P01", "SPRZET", "Magazyn A", "INW-2024-0001", "Epson EB-W51")
        laptop = zasob("Laptop L03", "SPRZET", "Magazyn A", "INW-2023-0117", "Dell Latitude 5440")
        mikrofon = zasob("Mikrofon M02", "SPRZET", "Magazyn B", "INW-2022-0042", "Shure SM58")
        laptop2 = zasob("Laptop L02", "SPRZET", "Magazyn A", "INW-2023-0116", "Dell Latitude 5440")
        sala = zasob("Sala 101", "SALA", "Budynek A")

        student = self.znajdz_login("student_demo")["id"]
        pracownik = self.znajdz_login("pracownik_demo")["id"]
        admin = self.znajdz_login("admin_demo")["id"]
        obsluga = self.znajdz_login("obsluga_demo")["id"]

        def rez(uid, zid, od, do, status="ZATWIERDZONA", cel="Zajęcia"):
            rid = self.nowe_id("rezerwacja")
            self.rezerwacje[rid] = dict(id=rid, uzytkownik=uid, zasob=zid, poczatek=od, koniec=do,
                                        cel=cel, status=status)
            return rid

        rez(student, projektor, t - timedelta(minutes=10), t + timedelta(hours=2),
            cel="Prezentacja projektu zespołowego")
        rez(pracownik, laptop, t + timedelta(minutes=20), t + timedelta(hours=3), cel="Wykład gościnny")
        rez(student, mikrofon, t + timedelta(days=1), t + timedelta(days=1, hours=2),
            cel="Konferencja koła naukowego")
        rez(student, sala, t + timedelta(hours=1), t + timedelta(hours=2), cel="Spotkanie zespołu")
        rez(student, projektor, t + timedelta(days=2), t + timedelta(days=2, hours=1),
            status="OCZEKUJACA", cel="Oczekuje na decyzję")

        # Wypożyczenie zaległe: rezerwacja zakończyła się wczoraj, sprzętu nie oddano.
        zalegla = rez(pracownik, laptop2, t - timedelta(days=1, hours=3), t - timedelta(days=1),
                      cel="Egzamin")
        self._zapisz_wydanie(zalegla, obsluga, "Wydano z ładowarką", t - timedelta(days=1, hours=3))
        # Ta sama rezerwacja kolejnego dnia nie może zostać wydana, bo laptop nie wrócił.
        rez(student, laptop2, t - timedelta(minutes=5), t + timedelta(hours=1), cel="Laboratorium")

        # Wypożyczenie zakończone, widoczne w historii.
        stara = rez(student, mikrofon, t - timedelta(days=3, hours=2), t - timedelta(days=3),
                    cel="Nagranie podcastu")
        wid = self._zapisz_wydanie(stara, obsluga, "", t - timedelta(days=3, hours=2))
        self._zapisz_zwrot(wid, admin, "Bez uwag", "SPRAWNY", t - timedelta(days=3, minutes=-5))

        # Dodatkowe rezerwacje do sprawdzenia paginacji.
        for n in range(1, 23):
            zid = zasob(f"Kamera K{n:02d}", "SPRZET", "Magazyn C", f"INW-2025-{n:04d}", "Sony ZV-E10")
            rez(student if n % 2 else pracownik, zid, t + timedelta(days=n % 7, hours=n),
                t + timedelta(days=n % 7, hours=n + 2), cel=f"Nagranie zajęć nr {n}")
        return self

    def znajdz_login(self, login: str) -> dict | None:
        return next((u for u in self.uzytkownicy.values() if u["username"] == login), None)

    # --- zapisy -----------------------------------------------------------

    def _zdarzenie(self, rodzaj, czas, wykonawca, opis, rez_id=None, wyp_id=None):
        self.zdarzenia.append(dict(id=self.nowe_id("zdarzenie"), rodzaj=rodzaj, czas=czas,
                                   wykonawca=wykonawca, opis=opis, rezerwacja_id=rez_id,
                                   wypozyczenie_id=wyp_id))

    def _zapisz_wydanie(self, rez_id, uid, uwagi, czas):
        r = self.rezerwacje[rez_id]
        wid = self.nowe_id("wypozyczenie")
        egz = self.egzemplarze[r["zasob"]]
        self.wypozyczenia[wid] = dict(id=wid, rezerwacja=rez_id, egzemplarz=r["zasob"], wydano=czas,
                                      wydal=uid, uwagi_wydania=uwagi, zwrocono=None, przyjal=None,
                                      uwagi_zwrotu="", stan_po_zwrocie="")
        self._zdarzenie("WYDANIE", czas, uid,
                        f"Wydano {egz['numer_inwentarzowy']} ({self.zasoby[r['zasob']]['nazwa']})",
                        rez_id, wid)
        return wid

    def _zapisz_zwrot(self, wid, uid, uwagi, stan, czas):
        w = self.wypozyczenia[wid]
        w.update(zwrocono=czas, przyjal=uid, uwagi_zwrotu=uwagi, stan_po_zwrocie=stan)
        egz = self.egzemplarze[w["egzemplarz"]]
        egz["stan_techniczny"] = stan
        self._zdarzenie("ZWROT", czas, uid,
                        f"Przyjęto zwrot {egz['numer_inwentarzowy']}, stan: {stan}",
                        w["rezerwacja"], wid)

    # --- serializacja -----------------------------------------------------

    def osoba(self, uid):
        if uid is None:
            return None
        u = self.uzytkownicy[uid]
        return {k: u[k] for k in ("id", "username", "imie", "nazwisko", "role")}

    def otwarte_wypozyczenie_egzemplarza(self, zasob_id):
        return next((w for w in self.wypozyczenia.values()
                     if w["egzemplarz"] == zasob_id and w["zwrocono"] is None), None)

    def wypozyczenie_rezerwacji(self, rez_id):
        return next((w for w in self.wypozyczenia.values() if w["rezerwacja"] == rez_id), None)

    def blokada_wydania(self, r) -> tuple[str, str] | None:
        """Zwraca (kod, komunikat), jeśli wydanie jest niemożliwe."""
        z = self.zasoby[r["zasob"]]
        if z["typ"] != "SPRZET":
            return "zasob_nie_jest_sprzetem", "Rezerwacja dotyczy sali, a nie sprzętu."
        if r["status"] != "ZATWIERDZONA":
            return "rezerwacja_niezatwierdzona", "Rezerwacja nie jest zatwierdzona."
        if self.wypozyczenie_rezerwacji(r["id"]):
            return "juz_wydano", "Sprzęt z tej rezerwacji został już wydany."
        if self.otwarte_wypozyczenie_egzemplarza(r["zasob"]):
            return "egzemplarz_wypozyczony", "Egzemplarz nie został zwrócony z poprzedniego wypożyczenia."
        t = teraz()
        if t < r["poczatek"] - WYPRZEDZENIE_ODBIORU:
            od = (r["poczatek"] - WYPRZEDZENIE_ODBIORU).astimezone().strftime("%d.%m %H:%M")
            return "poza_czasem_odbioru", f"Odbiór możliwy od {od}."
        if t >= r["koniec"]:
            return "poza_czasem_odbioru", "Termin rezerwacji już minął."
        return None

    def rezerwacja_json(self, r):
        z = self.zasoby[r["zasob"]]
        w = self.wypozyczenie_rezerwacji(r["id"])
        blokada = self.blokada_wydania(r)
        return dict(
            id=r["id"], status=r["status"], poczatek=iso(r["poczatek"]), koniec=iso(r["koniec"]),
            cel=r["cel"], uzytkownik=self.osoba(r["uzytkownik"]), zasob=dict(z),
            egzemplarz=dict(self.egzemplarze[z["id"]]) if z["id"] in self.egzemplarze else None,
            wypozyczenie=None if w is None else dict(id=w["id"], wydano=iso(w["wydano"]),
                                                     zwrocono=iso(w["zwrocono"])),
            mozna_wydac=blokada is None,
            powod_blokady=None if blokada is None or blokada[0] == "juz_wydano" else blokada[1],
        )

    def wypozyczenie_json(self, w):
        r = self.rezerwacje[w["rezerwacja"]]
        return dict(
            id=w["id"],
            rezerwacja=dict(id=r["id"], poczatek=iso(r["poczatek"]), koniec=iso(r["koniec"]),
                            uzytkownik=self.osoba(r["uzytkownik"]), zasob=dict(self.zasoby[r["zasob"]])),
            egzemplarz=dict(self.egzemplarze[w["egzemplarz"]]),
            termin_zwrotu=iso(r["koniec"]), wydano=iso(w["wydano"]), wydal=self.osoba(w["wydal"]),
            uwagi_wydania=w["uwagi_wydania"], zwrocono=iso(w["zwrocono"]),
            przyjal=self.osoba(w["przyjal"]), uwagi_zwrotu=w["uwagi_zwrotu"],
            stan_po_zwrocie=w["stan_po_zwrocie"],
            opoznione=w["zwrocono"] is None and teraz() > r["koniec"],
        )

    def zdarzenie_json(self, z):
        return dict(z, czas=iso(z["czas"]), wykonawca=self.osoba(z["wykonawca"]))


class Obsluga(BaseHTTPRequestHandler):
    server: "SerwerTestowy"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # pragma: no cover - ciche logi w testach
        if not self.server.cichy:
            super().log_message(fmt, *args)

    # --- wejście / wyjście ------------------------------------------------

    def _wyslij(self, status: int, tresc=None, surowe: bytes | None = None):
        dane = surowe if surowe is not None else (
            b"" if tresc is None else json.dumps(tresc, ensure_ascii=False).encode("utf-8"))
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(dane)))
        self.send_header("X-UniBook-Dane-Testowe", "1")
        self.end_headers()
        if dane:
            self.wfile.write(dane)

    def _zerwij(self):
        self.close_connection = True
        try:
            self.connection.shutdown(2)
        except OSError:
            pass

    def _cialo(self) -> dict:
        dlugosc = int(self.headers.get("Content-Length") or 0)
        if not dlugosc:
            return {}
        try:
            dane = json.loads(self.rfile.read(dlugosc).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise BladHttp(400, "walidacja", "Treść żądania nie jest poprawnym JSON.")
        if not isinstance(dane, dict):
            raise BladHttp(400, "walidacja", "Oczekiwano obiektu JSON.")
        return dane

    def do_GET(self):
        self._obsluz("GET")

    def do_POST(self):
        self._obsluz("POST")

    def _obsluz(self, metoda: str):
        m: Magazyn = self.server.magazyn
        url = urlsplit(self.path)
        if not url.path.startswith(PREFIKS):
            return self._wyslij(404, dict(kod="nie_znaleziono", komunikat="Nieznany adres.", pola={}))
        sciezka = url.path[len(PREFIKS):]
        params = {k: v[-1] for k, v in parse_qs(url.query).items()}
        try:
            cialo = self._cialo() if metoda == "POST" else {}
            if metoda == "GET" and m.awarie.opoznienie_odczytu:
                time.sleep(m.awarie.opoznienie_odczytu)
            if metoda == "GET" and m.awarie.zepsuty_json:
                return self._wyslij(200, surowe=b"<html>Proxy error</html>")
            if metoda == "POST" and sciezka != "auth/login/" and m.awarie.zerwij_przed_zapisem:
                with m.blokada:
                    m.awarie.zerwij_przed_zapisem -= 1
                return self._zerwij()
            status, tresc = self._trasa(metoda, sciezka, params, cialo)
        except BladHttp as b:
            return self._wyslij(b.status, dict(kod=b.kod, komunikat=b.komunikat, pola=b.pola))
        if metoda == "POST" and sciezka != "auth/login/" and m.awarie.zerwij_po_zapisie:
            with m.blokada:
                m.awarie.zerwij_po_zapisie -= 1
            return self._zerwij()
        self._wyslij(status, tresc)

    # --- uwierzytelnianie -------------------------------------------------

    def _uzytkownik(self, wymagane_role: set[str] | None = None) -> dict:
        m: Magazyn = self.server.magazyn
        naglowek = self.headers.get("Authorization", "")
        if not naglowek.startswith("Token "):
            raise BladHttp(401, "niezalogowany", "Wymagane jest zalogowanie.")
        token = naglowek[6:].strip()
        with m.blokada:
            wpis = m.tokeny.get(token)
            if wpis is None:
                raise BladHttp(401, "niezalogowany", "Token jest nieprawidłowy lub unieważniony.")
            uid, wygasa = wpis
            if teraz() >= wygasa:
                del m.tokeny[token]
                raise BladHttp(401, "sesja_wygasla", "Sesja wygasła.")
            u = m.uzytkownicy[uid]
            if not u["aktywny"]:
                raise BladHttp(401, "niezalogowany", "Konto zostało zablokowane.")
        if wymagane_role and not wymagane_role.intersection(u["role"]):
            raise BladHttp(403, "brak_uprawnien", "Konto nie ma roli obsługi.")
        return u

    # --- trasy ------------------------------------------------------------

    def _trasa(self, metoda, sciezka, params, cialo):
        m: Magazyn = self.server.magazyn
        czesci = [c for c in sciezka.split("/") if c]

        if czesci == ["auth", "login"] and metoda == "POST":
            login, haslo = cialo.get("username"), cialo.get("password")
            if not isinstance(login, str) or not isinstance(haslo, str) or not login or not haslo:
                raise BladHttp(400, "walidacja", "Podaj login i hasło.",
                               {"username": ["To pole jest wymagane."]} if not login else
                               {"password": ["To pole jest wymagane."]})
            with m.blokada:
                u = m.znajdz_login(login)
                if u is None or not secrets.compare_digest(haslo, m.haslo):
                    raise BladHttp(401, "bledne_dane", "Nieprawidłowy login lub hasło.")
                if not u["aktywny"]:
                    raise BladHttp(403, "konto_nieaktywne", "Konto jest nieaktywne.")
                token = secrets.token_hex(20)
                m.tokeny[token] = (u["id"], teraz() + m.czas_sesji)
                return 200, dict(token=token, uzytkownik=m.osoba(u["id"]))

        if czesci == ["auth", "logout"] and metoda == "POST":
            self._uzytkownik()
            token = self.headers["Authorization"][6:].strip()
            with m.blokada:
                m.tokeny.pop(token, None)
            return 204, None

        if czesci == ["auth", "me"] and metoda == "GET":
            return 200, m.osoba(self._uzytkownik()["id"])

        u = self._uzytkownik(ROLE_OBSLUGI)

        with m.blokada:
            if czesci == ["obsluga", "rezerwacje"] and metoda == "GET":
                wyniki = [r for r in m.rezerwacje.values()
                          if r["status"] == "ZATWIERDZONA" and m.zasoby[r["zasob"]]["typ"] == "SPRZET"]
                if params.get("wydane") == "false" or params.get("tylko_niewydane") == "true":
                    wyniki = [r for r in wyniki if m.wypozyczenie_rezerwacji(r["id"]) is None]
                wyniki = self._filtr_czasu(wyniki, params, "poczatek", "koniec")
                fraza = (params.get("fraza") or params.get("szukaj") or "").lower()
                if fraza:
                    wyniki = [r for r in wyniki if fraza in self._tekst_rezerwacji(r).lower()]
                wyniki.sort(key=lambda r: (r["poczatek"], r["id"]))
                return 200, self._stronicuj([m.rezerwacja_json(r) for r in wyniki], params, sciezka)

            if (
                (len(czesci) == 3 and czesci[:2] == ["obsluga", "rezerwacje"])
                or (len(czesci) == 2 and czesci[0] == "rezerwacje")
            ) and metoda == "GET":
                r = m.rezerwacje.get(self._id(czesci[-1]))
                if r is None or m.zasoby[r["zasob"]]["typ"] != "SPRZET":
                    raise BladHttp(404, "nie_znaleziono", "Nie znaleziono rezerwacji sprzętu.")
                return 200, m.rezerwacja_json(r)

            if len(czesci) == 3 and czesci[0] == "rezerwacje" and czesci[2] == "wydaj" and metoda == "POST":
                rez_id = self._id(czesci[1])
                return self._idempotentnie(u, sciezka, lambda: self._wydaj(u, cialo, rez_id_z_adresu=rez_id))

            if czesci == ["wypozyczenia"] and metoda == "GET":
                wyniki = [m.wypozyczenie_json(w) for w in m.wypozyczenia.values()]
                stan = params.get("stan")
                if stan == "otwarte" or params.get("otwarte") == "true":
                    wyniki = [w for w in wyniki if w["zwrocono"] is None]
                elif stan == "opoznione":
                    wyniki = [w for w in wyniki if w["zwrocono"] is None and w["opoznione"]]
                elif stan == "zwrocone" or params.get("otwarte") == "false":
                    wyniki = [w for w in wyniki if w["zwrocono"] is not None]
                if params.get("opoznione") == "true":
                    wyniki = [w for w in wyniki if w["opoznione"]]
                fraza = (params.get("fraza") or params.get("szukaj") or "").lower()
                if fraza:
                    wyniki = [w for w in wyniki if fraza in json.dumps(w, ensure_ascii=False).lower()]
                wyniki.sort(key=lambda w: w["wydano"], reverse=True)
                return 200, self._stronicuj(wyniki, params, sciezka)

            if len(czesci) == 2 and czesci[0] == "wypozyczenia" and metoda == "GET":
                w = m.wypozyczenia.get(self._id(czesci[1]))
                if w is None:
                    raise BladHttp(404, "nie_znaleziono", "Nie znaleziono wypożyczenia.")
                return 200, m.wypozyczenie_json(w)

            if czesci == ["wypozyczenia"] and metoda == "POST":
                return self._idempotentnie(u, sciezka, lambda: self._wydaj(u, cialo))

            if len(czesci) == 3 and czesci[0] == "wypozyczenia" and czesci[2] == "zwrot" \
                    and metoda == "POST":
                wid = self._id(czesci[1])
                return self._idempotentnie(u, sciezka, lambda: self._zwrot(u, wid, cialo))

            if czesci == ["historia"] and metoda == "GET":
                wyniki = list(m.zdarzenia)
                rodzaj = params.get("rodzaj_operacji") or params.get("rodzaj")
                if rodzaj:
                    aliasy = {
                        "WYDANIE_SPRZETU": {"WYDANIE", "WYDANIE_SPRZETU"},
                        "ZWROT_SPRZETU": {"ZWROT", "ZWROT_SPRZETU"},
                    }
                    dopuszczalne = aliasy.get(rodzaj, {rodzaj})
                    wyniki = [z for z in wyniki if z["rodzaj"] in dopuszczalne]
                wyniki = self._filtr_czasu(wyniki, params, "czas", "czas")
                wyniki.sort(key=lambda z: (z["czas"], z["id"]), reverse=True)
                return 200, self._stronicuj([m.zdarzenie_json(z) for z in wyniki], params, sciezka)

        raise BladHttp(404, "nie_znaleziono", "Nieznany adres.")

    def _wydaj(self, u, cialo, rez_id_z_adresu=None):
        m: Magazyn = self.server.magazyn
        rez_id = rez_id_z_adresu if rez_id_z_adresu is not None else cialo.get("rezerwacja_id")
        if not isinstance(rez_id, int) or isinstance(rez_id, bool):
            raise BladHttp(400, "walidacja", "Niepoprawne dane.",
                           {"rezerwacja_id": ["Podaj identyfikator rezerwacji."]})
        uwagi = cialo.get("uwagi_wydania") if "uwagi_wydania" in cialo else cialo.get("uwagi", "")
        if not isinstance(uwagi, str) or len(uwagi) > 1000:
            raise BladHttp(400, "walidacja", "Niepoprawne dane.", {"uwagi": ["Maksymalnie 1000 znaków."]})
        r = m.rezerwacje.get(rez_id)
        if r is None:
            raise BladHttp(404, "nie_znaleziono", "Nie znaleziono rezerwacji.")
        blokada = m.blokada_wydania(r)
        if blokada:
            raise BladHttp(409, *blokada)
        wid = m._zapisz_wydanie(rez_id, u["id"], uwagi.strip(), teraz())
        return 201, m.wypozyczenie_json(m.wypozyczenia[wid])

    def _zwrot(self, u, wid, cialo):
        m: Magazyn = self.server.magazyn
        w = m.wypozyczenia.get(wid)
        if w is None:
            raise BladHttp(404, "nie_znaleziono", "Nie znaleziono wypożyczenia.")
        stan = cialo.get("stan_techniczny")
        uwagi = cialo.get("uwagi_zwrotu") if "uwagi_zwrotu" in cialo else cialo.get("uwagi", "")
        if stan not in STANY:
            raise BladHttp(400, "walidacja", "Niepoprawne dane.",
                           {"stan_techniczny": ["Wybierz stan techniczny sprzętu."]})
        if not isinstance(uwagi, str) or len(uwagi) > 1000:
            raise BladHttp(400, "walidacja", "Niepoprawne dane.", {"uwagi": ["Maksymalnie 1000 znaków."]})
        if stan != "SPRAWNY" and not uwagi.strip():
            raise BladHttp(400, "walidacja", "Niepoprawne dane.",
                           {"uwagi": ["Opisz usterkę lub powód przeglądu."]})
        if w["zwrocono"] is not None:
            raise BladHttp(409, "juz_zwrocono", "Zwrot został już zapisany.")
        m._zapisz_zwrot(wid, u["id"], uwagi.strip(), stan, teraz())
        return 200, m.wypozyczenie_json(w)

    def _idempotentnie(self, u, sciezka, operacja):
        m: Magazyn = self.server.magazyn
        klucz = self.headers.get("Idempotency-Key")
        if klucz:
            zapisany = m.idempotencja.get((u["id"], sciezka, klucz))
            if zapisany:
                status, tresc = zapisany
                if status == 201:
                    status = 200
                # Odpowiedź odświeżona, aby pokazywała aktualny stan obiektu.
                if isinstance(tresc, dict) and "rezerwacja" in tresc:
                    tresc = m.wypozyczenie_json(m.wypozyczenia[tresc["id"]])
                return status, tresc
        status, tresc = operacja()
        if klucz:
            m.idempotencja[(u["id"], sciezka, klucz)] = (status, tresc)
        return status, tresc

    # --- pomocnicze -------------------------------------------------------

    @staticmethod
    def _id(tekst):
        try:
            return int(tekst)
        except ValueError:
            raise BladHttp(404, "nie_znaleziono", "Nie znaleziono obiektu.")

    def _tekst_rezerwacji(self, r):
        m: Magazyn = self.server.magazyn
        u = m.uzytkownicy[r["uzytkownik"]]
        z = m.zasoby[r["zasob"]]
        e = m.egzemplarze.get(z["id"], {})
        return " ".join([u["username"], u["imie"], u["nazwisko"], z["nazwa"],
                         e.get("numer_inwentarzowy", ""), e.get("model", ""), str(r["id"])])

    @staticmethod
    def _filtr_czasu(wyniki, params, pole_od, pole_do):
        def data(nazwa):
            wartosc = params.get(nazwa)
            if not wartosc:
                return None
            try:
                d = datetime.fromisoformat(wartosc.replace("Z", "+00:00"))
            except ValueError:
                raise BladHttp(400, "walidacja", "Niepoprawna data.", {nazwa: ["Użyj formatu ISO 8601."]})
            if d.tzinfo is None:
                raise BladHttp(400, "walidacja", "Data bez strefy czasowej.",
                               {nazwa: ["Podaj strefę czasową."]})
            return d
        od, do = data("od"), data("do")
        if od:
            wyniki = [w for w in wyniki if w[pole_do] > od]
        if do:
            wyniki = [w for w in wyniki if w[pole_od] < do]
        return wyniki

    def _stronicuj(self, wyniki, params, sciezka):
        try:
            strona = int(params.get("page", 1))
            rozmiar = min(100, max(1, int(params.get("page_size", 20))))
        except ValueError:
            raise BladHttp(400, "walidacja", "Niepoprawny numer strony.")
        liczba = len(wyniki)
        stron = max(1, (liczba + rozmiar - 1) // rozmiar)
        if strona < 1 or strona > stron:
            raise BladHttp(404, "nie_znaleziono", "Nie ma takiej strony.")

        def adres(n):
            p = dict(params, page=n)
            return f"http://{self.headers.get('Host')}{PREFIKS}{sciezka}?{urlencode(p)}"

        return dict(count=liczba, next=adres(strona + 1) if strona < stron else None,
                    previous=adres(strona - 1) if strona > 1 else None,
                    results=wyniki[(strona - 1) * rozmiar: strona * rozmiar])


class SerwerTestowy(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, adres, magazyn: Magazyn, cichy: bool = False):
        self.magazyn = magazyn
        self.cichy = cichy
        super().__init__(adres, Obsluga)

    @property
    def adres_api(self) -> str:
        host, port = self.server_address[:2]
        return f"http://{host}:{port}{PREFIKS}"


def uruchom_w_tle(port: int = 0, **opcje) -> SerwerTestowy:
    magazyn = Magazyn(**opcje).zaladuj_dane_przykladowe()
    serwer = SerwerTestowy(("127.0.0.1", port), magazyn, cichy=True)
    threading.Thread(target=serwer.serve_forever, daemon=True).start()
    return serwer


def main() -> None:
    parser = argparse.ArgumentParser(description="Serwer testowy API UniBook (dane przykładowe).")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--czas-sesji", type=int, default=8 * 3600,
                        help="czas ważności tokenu w sekundach (do testu wygaśnięcia sesji)")
    parser.add_argument("--zerwij-po-zapisie", type=int, default=0,
                        help="liczba kolejnych zapisów wykonanych bez wysłania odpowiedzi")
    parser.add_argument("--zerwij-przed-zapisem", type=int, default=0,
                        help="liczba kolejnych zapisów przerwanych przed wykonaniem")
    parser.add_argument("--opoznienie-odczytu", type=float, default=0.0,
                        help="opóźnienie odpowiedzi GET w sekundach (test timeoutu)")
    a = parser.parse_args()
    magazyn = Magazyn(haslo=os.environ.get("UNIBOOK_MOCK_HASLO", "demo"),
                      czas_sesji=timedelta(seconds=a.czas_sesji)).zaladuj_dane_przykladowe()
    magazyn.awarie = Awarie(zerwij_przed_zapisem=a.zerwij_przed_zapisem,
                            zerwij_po_zapisie=a.zerwij_po_zapisie,
                            opoznienie_odczytu=a.opoznienie_odczytu)
    serwer = SerwerTestowy((a.host, a.port), magazyn)
    print("SERWER TESTOWY — DANE PRZYKŁADOWE, NIE BACKEND UNIBOOK")
    print(f"Adres API dla desktopu: {serwer.adres_api}")
    print("Konta: obsluga_demo, admin_demo, student_demo, nieaktywny_demo")
    print("Zatrzymanie: Ctrl+C")
    try:
        serwer.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        serwer.server_close()


if __name__ == "__main__":
    main()
