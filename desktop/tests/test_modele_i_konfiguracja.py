import json
from datetime import datetime, timezone

import pytest

from unibook_desktop import konfiguracja
from unibook_desktop.api import bledy
from unibook_desktop.api.modele import (
    Osoba,
    Rezerwacja,
    Strona,
    Wypozyczenie,
    Zdarzenie,
    czytaj_date,
    data_do_api,
    pokaz_date,
)
from unibook_desktop.komunikaty import opis_bledu


def test_data_utc_pokazana_w_czasie_warszawskim_zima_i_latem():
    assert pokaz_date(czytaj_date("2026-12-09T09:00:00Z")) == "09.12.2026 10:00"
    assert pokaz_date(czytaj_date("2026-07-01T09:00:00+00:00")) == "01.07.2026 11:00"


def test_data_bez_strefy_jest_odrzucana():
    with pytest.raises(bledy.NieprawidlowaOdpowiedz):
        czytaj_date("2026-12-09T09:00:00")


def test_data_do_api_dodaje_strefe_warszawska():
    assert data_do_api(datetime(2026, 12, 9, 10, 0)) == "2026-12-09T10:00:00+01:00"
    assert data_do_api(datetime(2026, 12, 9, 9, 0, tzinfo=timezone.utc)).endswith("+00:00")


def test_niekompletna_rezerwacja_zglasza_nieprawidlowa_odpowiedz():
    with pytest.raises(bledy.NieprawidlowaOdpowiedz):
        Rezerwacja.z_json({"id": 1, "status": "ZATWIERDZONA"})


def test_identyfikator_typu_bool_jest_odrzucany():
    with pytest.raises(bledy.NieprawidlowaOdpowiedz):
        Osoba.z_json({"id": True, "username": "x"})


def test_strona_liczy_strony():
    s = Strona.z_json({"count": 41, "next": "x", "previous": None, "results": []}, lambda d: d, 1, 20)
    assert s.liczba_stron == 3 and s.jest_nastepna and not s.jest_poprzednia
    with pytest.raises(bledy.NieprawidlowaOdpowiedz):
        Strona.z_json({"results": []}, lambda d: d, 1, 20)


@pytest.mark.parametrize("wejscie,wynik", [
    ("localhost:8000/api/v1", "http://localhost:8000/api/v1/"),
    ("https://unibook.example/api/v1/", "https://unibook.example/api/v1/"),
])
def test_normalizacja_adresu(wejscie, wynik):
    assert konfiguracja.normalizuj_adres(wejscie) == wynik


@pytest.mark.parametrize("zly", ["", "ftp://serwer/", "http://"])
def test_bledny_adres(zly):
    with pytest.raises(konfiguracja.BlednyAdres):
        konfiguracja.normalizuj_adres(zly)


def test_konfiguracja_nie_zapisuje_hasla_ani_tokenu(tmp_path, monkeypatch):
    monkeypatch.setenv("UNIBOOK_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("UNIBOOK_API_URL", raising=False)
    k = konfiguracja.Konfiguracja.wczytaj()
    k.ostatni_login = "obsluga_demo"
    k.haslo = "tajne"  # nawet przypadkowo dopisany atrybut nie trafia do pliku
    k.token = "abc"
    plik = k.zapisz()
    dane = json.loads(plik.read_text(encoding="utf-8"))
    assert set(dane) == {"adres_api", "ostatni_login", "limit_polaczenia", "limit_odpowiedzi"}
    assert "tajne" not in plik.read_text(encoding="utf-8")
    assert konfiguracja.Konfiguracja.wczytaj().ostatni_login == "obsluga_demo"


def test_adres_ze_zmiennej_srodowiskowej_ma_pierwszenstwo(tmp_path, monkeypatch):
    monkeypatch.setenv("UNIBOOK_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("UNIBOOK_API_URL", "http://serwer:9000/api/v1")
    k = konfiguracja.Konfiguracja.wczytaj()
    assert k.adres_api == "http://serwer:9000/api/v1/" and k.z_srodowiska


def test_uszkodzony_plik_konfiguracji_nie_blokuje_programu(tmp_path, monkeypatch):
    monkeypatch.setenv("UNIBOOK_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("UNIBOOK_API_URL", raising=False)
    (tmp_path / "desktop.json").write_text("{zepsute", encoding="utf-8")
    assert konfiguracja.Konfiguracja.wczytaj().adres_api == konfiguracja.DOMYSLNY_ADRES_API


def test_komunikaty_bledow():
    assert "już wydany" in opis_bledu(bledy.Konflikt(kod="juz_wydano"))
    walidacja = bledy.BladWalidacji(pola={"uwagi": ["Za długie."]})
    assert "uwagi: Za długie." in opis_bledu(walidacja)
    assert "Nieoczekiwany" in opis_bledu(RuntimeError("x"))


def test_zgodnosc_modeli_z_kontraktem_api_backendu_drf():
    osoba_api = Osoba.z_json(
        {
            "id": 4,
            "username": "obsluga_demo",
            "first_name": "Piotr",
            "last_name": "Techniczny",
            "email": "obsluga@uczelnia.pl",
            "rola": "obsluga",
            "rola_etykieta": "Obsługa",
            "aktywny": True,
        }
    )
    assert osoba_api.jest_obsluga
    assert osoba_api.nazwa == "Piotr Techniczny (obsluga_demo)"

    rez_api = Rezerwacja.z_json(
        {
            "id": 15,
            "zasob": {
                "id": 1,
                "nazwa": "Projektor P01",
                "typ": "SPRZET",
                "typ_etykieta": "Sprzęt",
                "lokalizacja": "Magazyn A",
                "aktywny": True,
            },
            "egzemplarz_sprzetu": None,
            "uzytkownik": {
                "id": 2,
                "username": "student_demo",
                "first_name": "Jan",
                "last_name": "Kowalski",
                "rola": "student",
            },
            "poczatek": "2026-12-15T10:00:00+01:00",
            "koniec": "2026-12-15T12:00:00+01:00",
            "cel": "Prezentacja projektu zespołowego",
            "status": "ZATWIERDZONA",
            "status_etykieta": "Zatwierdzona",
            "sprzet_wydany": False,
            "wypozyczenie_id": None,
        }
    )
    assert rez_api.mozna_wydac and rez_api.opis_stanu == "Do wydania"

    wyp_api = Wypozyczenie.z_json(
        {
            "id": 5,
            "rezerwacja_id": 15,
            "zasob": {
                "id": 1,
                "nazwa": "Projektor P01",
                "typ": "SPRZET",
                "lokalizacja": "Magazyn A",
            },
            "egzemplarz_sprzetu": {
                "numer_inwentarzowy": "INV-P01",
                "model": "Epson EB-X06",
                "stan_techniczny": "SPRAWNY",
            },
            "uzytkownik": {
                "id": 2,
                "username": "student_demo",
                "first_name": "Jan",
                "last_name": "Kowalski",
                "rola": "student",
            },
            "wydal": {
                "id": 4,
                "username": "obsluga_demo",
                "first_name": "Piotr",
                "last_name": "Techniczny",
                "rola": "obsluga",
            },
            "przyjal": None,
            "data_wydania": "2026-12-15T09:55:00+01:00",
            "data_zwrotu": None,
            "planowany_koniec_rezerwacji": "2026-12-15T12:00:00+01:00",
            "otwarte": True,
            "opoznione": False,
            "uwagi_wydania": "Sprawny",
            "uwagi_zwrotu": "",
        }
    )
    assert wyp_api.otwarte and wyp_api.egzemplarz.numer_inwentarzowy == "INV-P01"

    zdarzenie_api = Zdarzenie.z_json(
        {
            "id": 42,
            "rodzaj_operacji": "ZATWIERDZENIE_REZERWACJI",
            "rodzaj_operacji_etykieta": "Zatwierdzenie rezerwacji",
            "czas": "2026-12-09T11:00:00+01:00",
            "opis": "Zatwierdzono rezerwację zasobu „Projektor P01”.",
            "wykonawca": {
                "id": 1,
                "username": "admin_demo",
                "first_name": "Marta",
                "last_name": "Admin",
                "rola": "administrator",
            },
            "rezerwacja_id": 15,
            "zasob_id": 1,
        }
    )
    assert zdarzenie_api.nazwa_rodzaju == "Zatwierdzenie rezerwacji"
