"""Testy klienta na serwerze testowym (mock).

Potwierdzają zachowanie klienta wobec proponowanego kontraktu.
Nie potwierdzają integracji z rzeczywistym API Django.
"""

import socket
from datetime import timedelta

import pytest

from unibook_desktop.api import KlientApi, bledy, nowy_klucz_operacji
from unibook_desktop.operacje import (
    OperacjaOdrzucona,
    ZapisNiepotwierdzony,
    przyjmij_zwrot,
    wydaj_sprzet,
)

from .conftest import HASLO


def _pierwsza_do_wydania(klient):
    strona = klient.rezerwacje_do_obslugi()
    return next(r for r in strona.elementy if r.mozna_wydac)


# --- logowanie -----------------------------------------------------------

def test_poprawne_logowanie_zwraca_role_obslugi(klient):
    sesja = klient.zaloguj("obsluga_demo", HASLO)
    assert sesja.uzytkownik.jest_obsluga and klient.zalogowany
    assert sesja.dane_testowe, "serwer testowy musi być rozpoznany jako dane przykładowe"
    assert klient.ja().username == "obsluga_demo"


def test_bledne_haslo(klient):
    with pytest.raises(bledy.BledneDane):
        klient.zaloguj("obsluga_demo", "zle")
    assert not klient.zalogowany


def test_konto_nieaktywne(klient):
    with pytest.raises(bledy.KontoNieaktywne):
        klient.zaloguj("nieaktywny_demo", HASLO)


def test_konto_bez_roli_obslugi_nie_ma_dostepu(klient):
    sesja = klient.zaloguj("student_demo", HASLO)
    assert not sesja.uzytkownik.jest_obsluga
    with pytest.raises(bledy.BrakUprawnien):
        klient.rezerwacje_do_obslugi()


def test_wylogowanie_uniewaznia_token_na_serwerze(serwer, obsluga):
    token = obsluga._token
    obsluga.wyloguj()
    assert not obsluga.zalogowany
    with pytest.raises(bledy.SesjaWygasla):
        obsluga.rezerwacje_do_obslugi()
    # Stary token nie działa również po ponownym ustawieniu.
    obsluga._token = token
    with pytest.raises(bledy.SesjaWygasla):
        obsluga.ja()


def test_wygasniecie_sesji(serwer, klient):
    serwer.magazyn.czas_sesji = timedelta(seconds=0)
    klient.zaloguj("obsluga_demo", HASLO)
    with pytest.raises(bledy.SesjaWygasla):
        klient.rezerwacje_do_obslugi()
    assert not klient.zalogowany


# --- listy ---------------------------------------------------------------

def test_lista_zawiera_tylko_zatwierdzony_sprzet(obsluga):
    wszystkie = []
    strona = obsluga.rezerwacje_do_obslugi(tylko_do_wydania=False)
    for n in range(1, strona.liczba_stron + 1):
        wszystkie += obsluga.rezerwacje_do_obslugi(tylko_do_wydania=False, strona=n).elementy
    assert wszystkie
    assert all(r.status == "ZATWIERDZONA" for r in wszystkie)
    assert all(r.zasob.jest_sprzetem for r in wszystkie)
    assert not any(r.zasob.nazwa == "Sala 101" for r in wszystkie)


def test_paginacja(obsluga):
    s1 = obsluga.rezerwacje_do_obslugi()
    assert s1.liczba > 20 and len(s1.elementy) == 20 and s1.jest_nastepna
    s2 = obsluga.rezerwacje_do_obslugi(strona=2)
    assert s2.jest_poprzednia and len(s2.elementy) == s1.liczba - 20
    assert not {r.id for r in s1.elementy} & {r.id for r in s2.elementy}


def test_wyszukiwanie_i_pusta_lista(obsluga):
    wynik = obsluga.rezerwacje_do_obslugi(szukaj="INW-2024-0001")
    assert [r.zasob.nazwa for r in wynik.elementy] == ["Projektor P01"]
    pusta = obsluga.rezerwacje_do_obslugi(szukaj="nie-ma-takiego-sprzetu")
    assert pusta.liczba == 0 and pusta.elementy == []


def test_zalegly_zwrot_blokuje_kolejne_wydanie(obsluga):
    r = obsluga.rezerwacje_do_obslugi(szukaj="Laptop L02").elementy[0]
    assert not r.mozna_wydac and "nie został zwrócony" in r.powod_blokady
    opoznione = obsluga.wypozyczenia(otwarte=True, opoznione=True)
    assert [w.zasob.nazwa for w in opoznione.elementy] == ["Laptop L02"]
    assert opoznione.elementy[0].opis_stanu == "Opóźnione"


# --- wydanie i zwrot -----------------------------------------------------

def test_pelny_przebieg_wydanie_zwrot_historia(obsluga):
    r = _pierwsza_do_wydania(obsluga)
    wynik = wydaj_sprzet(obsluga, r, "Kabel HDMI w komplecie", nowy_klucz_operacji())
    w = wynik.wypozyczenie
    assert w.rezerwacja_id == r.id and w.otwarte and w.wydal.username == "obsluga_demo"
    assert w.egzemplarz == r.egzemplarz

    po = obsluga.rezerwacja(r.id)
    assert po.wypozyczenie is not None and po.opis_stanu == "Wydano"
    assert r.id not in {x.id for x in obsluga.rezerwacje_do_obslugi().elementy}

    z = przyjmij_zwrot(obsluga, w.id, "Bez uwag", "SPRAWNY", nowy_klucz_operacji()).wypozyczenie
    assert z.zwrocono is not None and z.przyjal.username == "obsluga_demo"
    assert w.id not in {x.id for x in obsluga.wypozyczenia(otwarte=True).elementy}

    historia = obsluga.historia().elementy
    rodzaje = [(h.rodzaj, h.wypozyczenie_id) for h in historia[:2]]
    assert rodzaje == [("ZWROT", w.id), ("WYDANIE", w.id)]


def test_dwukrotne_wyslanie_z_tym_samym_kluczem_nie_tworzy_duplikatu(serwer, obsluga):
    r = _pierwsza_do_wydania(obsluga)
    klucz = nowy_klucz_operacji()
    a = obsluga.wydaj(r.id, "", klucz)
    b = obsluga.wydaj(r.id, "", klucz)
    assert a.id == b.id
    assert len([z for z in serwer.magazyn.zdarzenia
                if z["rodzaj"] == "WYDANIE" and z["rezerwacja_id"] == r.id]) == 1


def test_konflikt_po_wydaniu_przez_inny_klient(serwer, obsluga):
    r = _pierwsza_do_wydania(obsluga)
    inny = KlientApi(serwer.adres_api)
    inny.zaloguj("admin_demo", HASLO)
    inny.wydaj(r.id, "", nowy_klucz_operacji())
    with pytest.raises(OperacjaOdrzucona) as exc:
        wydaj_sprzet(obsluga, r, "", nowy_klucz_operacji())
    assert exc.value.kod == "juz_wydano"
    assert exc.value.aktualne.wypozyczenie is not None


def test_powtorny_zwrot_konczy_sie_konfliktem(serwer, obsluga):
    w = obsluga.wypozyczenia(opoznione=True).elementy[0]
    przyjmij_zwrot(obsluga, w.id, "", "SPRAWNY", nowy_klucz_operacji())
    with pytest.raises(OperacjaOdrzucona) as exc:
        przyjmij_zwrot(obsluga, w.id, "", "SPRAWNY", nowy_klucz_operacji())
    assert exc.value.kod == "juz_zwrocono" and exc.value.aktualne.zwrocono is not None


def test_zwrot_uszkodzonego_wymaga_uwag(obsluga):
    w = obsluga.wypozyczenia().elementy[0]
    with pytest.raises(bledy.BladWalidacji) as exc:
        obsluga.zwrot(w.id, "", "USZKODZONY", nowy_klucz_operacji())
    assert "uwagi" in exc.value.pola


def test_wydanie_poza_czasem_odbioru(obsluga):
    r = obsluga.rezerwacje_do_obslugi(szukaj="Mikrofon M02").elementy[0]
    assert not r.mozna_wydac
    with pytest.raises(OperacjaOdrzucona) as exc:
        wydaj_sprzet(obsluga, r, "", nowy_klucz_operacji())
    assert exc.value.kod == "poza_czasem_odbioru"


# --- utrata odpowiedzi i błędy sieci ------------------------------------

def test_utracona_odpowiedz_po_zapisie_jest_potwierdzana_odczytem(serwer, obsluga):
    r = _pierwsza_do_wydania(obsluga)
    serwer.magazyn.awarie.zerwij_po_zapisie = 1
    wynik = wydaj_sprzet(obsluga, r, "", nowy_klucz_operacji())
    assert wynik.potwierdzono_odczytem and wynik.wypozyczenie.rezerwacja_id == r.id
    assert len([w for w in serwer.magazyn.wypozyczenia.values() if w["rezerwacja"] == r.id]) == 1


def test_utracone_zadanie_przed_zapisem_i_bezpieczne_ponowienie(serwer, obsluga):
    r = _pierwsza_do_wydania(obsluga)
    klucz = nowy_klucz_operacji()
    serwer.magazyn.awarie.zerwij_przed_zapisem = 1
    with pytest.raises(ZapisNiepotwierdzony):
        wydaj_sprzet(obsluga, r, "", klucz)
    assert obsluga.rezerwacja(r.id).wypozyczenie is None
    wynik = wydaj_sprzet(obsluga, r, "", klucz)
    assert not wynik.potwierdzono_odczytem
    assert len([w for w in serwer.magazyn.wypozyczenia.values() if w["rezerwacja"] == r.id]) == 1


def test_utracona_odpowiedz_na_zwrot(serwer, obsluga):
    w = obsluga.wypozyczenia(opoznione=True).elementy[0]
    serwer.magazyn.awarie.zerwij_po_zapisie = 1
    wynik = przyjmij_zwrot(obsluga, w.id, "", "SPRAWNY", nowy_klucz_operacji())
    assert wynik.potwierdzono_odczytem and wynik.wypozyczenie.zwrocono is not None


def test_timeout_odczytu(serwer, obsluga):
    obsluga.limity = (1.0, 0.3)
    serwer.magazyn.awarie.opoznienie_odczytu = 1.0
    with pytest.raises(bledy.BrakOdpowiedzi) as exc:
        obsluga.rezerwacje_do_obslugi()
    assert not exc.value.zapis


def test_niedostepny_serwer():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    klient = KlientApi(f"http://127.0.0.1:{port}/api/v1/", limity=(1.0, 1.0))
    with pytest.raises(bledy.BrakPolaczenia):
        klient.zaloguj("obsluga_demo", HASLO)


def test_odpowiedz_niebedaca_json(serwer, obsluga):
    serwer.magazyn.awarie.zepsuty_json = True
    with pytest.raises(bledy.NieprawidlowaOdpowiedz):
        obsluga.rezerwacje_do_obslugi()


def test_brak_sesji_przed_zadaniem(klient):
    with pytest.raises(bledy.SesjaWygasla):
        klient.rezerwacje_do_obslugi()
