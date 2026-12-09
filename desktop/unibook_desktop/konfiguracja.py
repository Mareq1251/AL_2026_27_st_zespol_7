"""Konfiguracja klienta desktopowego.

Plik konfiguracji zawiera wyłącznie adres API, ostatnio użyty login
i limity czasu. Hasło i token nie są zapisywane na dysku. Token istnieje
tylko w pamięci działającego programu.

Położenie pliku:
- Windows: %APPDATA%\\UniBook\\desktop.json
- inne systemy: ~/.config/unibook/desktop.json
- zmienna UNIBOOK_CONFIG_DIR wskazuje inny katalog, np. w testach.

Zmienna UNIBOOK_API_URL ma pierwszeństwo przed adresem z pliku.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

DOMYSLNY_ADRES_API = "http://localhost:8000/api/v1/"
NAZWA_PLIKU = "desktop.json"

# Pola, które wolno zapisać. Wszystko inne jest pomijane przy zapisie.
_DOZWOLONE_POLA = {"adres_api", "ostatni_login", "limit_polaczenia", "limit_odpowiedzi"}


class BlednyAdres(ValueError):
    """Podany adres serwera nie jest poprawnym adresem HTTP lub HTTPS."""


def normalizuj_adres(adres: str) -> str:
    """Zwraca adres API z protokołem i końcowym ukośnikiem."""
    adres = (adres or "").strip()
    if not adres:
        raise BlednyAdres("Adres serwera nie może być pusty.")
    if "://" not in adres:
        adres = "http://" + adres
    czesci = urlsplit(adres)
    if czesci.scheme not in ("http", "https"):
        raise BlednyAdres("Adres musi zaczynać się od http:// lub https://.")
    if not czesci.netloc:
        raise BlednyAdres("Adres nie zawiera nazwy serwera.")
    sciezka = czesci.path or "/"
    if not sciezka.endswith("/"):
        sciezka += "/"
    return urlunsplit((czesci.scheme, czesci.netloc, sciezka, "", ""))


def katalog_konfiguracji() -> Path:
    wlasny = os.environ.get("UNIBOOK_CONFIG_DIR")
    if wlasny:
        return Path(wlasny)
    appdata = os.environ.get("APPDATA")
    if os.name == "nt" and appdata:
        return Path(appdata) / "UniBook"
    return Path.home() / ".config" / "unibook"


@dataclass
class Konfiguracja:
    adres_api: str = DOMYSLNY_ADRES_API
    ostatni_login: str = ""
    limit_polaczenia: float = 5.0
    limit_odpowiedzi: float = 15.0
    # Informacja, czy adres pochodzi ze zmiennej środowiskowej.
    z_srodowiska: bool = field(default=False, compare=False)

    @property
    def limity(self) -> tuple[float, float]:
        return (self.limit_polaczenia, self.limit_odpowiedzi)

    @classmethod
    def wczytaj(cls) -> "Konfiguracja":
        konf = cls()
        plik = katalog_konfiguracji() / NAZWA_PLIKU
        if plik.exists():
            try:
                dane = json.loads(plik.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                dane = {}
            if isinstance(dane, dict):
                for klucz in _DOZWOLONE_POLA:
                    if klucz in dane:
                        setattr(konf, klucz, dane[klucz])
        try:
            konf.adres_api = normalizuj_adres(str(konf.adres_api))
        except BlednyAdres:
            konf.adres_api = DOMYSLNY_ADRES_API
        for nazwa, domyslna in (("limit_polaczenia", 5.0), ("limit_odpowiedzi", 15.0)):
            try:
                wartosc = float(getattr(konf, nazwa))
                if wartosc <= 0:
                    raise ValueError
            except (TypeError, ValueError):
                wartosc = domyslna
            setattr(konf, nazwa, wartosc)
        z_env = os.environ.get("UNIBOOK_API_URL")
        if z_env:
            konf.adres_api = normalizuj_adres(z_env)
            konf.z_srodowiska = True
        return konf

    def zapisz(self) -> Path:
        katalog = katalog_konfiguracji()
        katalog.mkdir(parents=True, exist_ok=True)
        plik = katalog / NAZWA_PLIKU
        dane = {k: v for k, v in asdict(self).items() if k in _DOZWOLONE_POLA}
        plik.write_text(json.dumps(dane, ensure_ascii=False, indent=2), encoding="utf-8")
        return plik
