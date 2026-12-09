"""Zakładki okna głównego: rezerwacje do wydania, wypożyczenia, historia."""

from __future__ import annotations

from datetime import datetime, timedelta

from PyQt6.QtWidgets import QCheckBox, QComboBox, QLabel, QLineEdit, QPushButton

from ..api import KlientApi
from ..api.modele import STREFA, Rezerwacja, Wypozyczenie, Zdarzenie, pokaz_date
from .watki import Wykonawca
from .wspolne import KOLOR_BLEDU, KOLOR_OSTRZEZENIA, WidokListy


def _pole_szukania(widok: WidokListy, podpowiedz: str) -> QLineEdit:
    pole = QLineEdit()
    pole.setPlaceholderText(podpowiedz)
    pole.setClearButtonEnabled(True)
    pole.returnPressed.connect(lambda: widok.odswiez(1))
    etykieta = QLabel("&Szukaj:")
    etykieta.setBuddy(pole)
    widok.pasek_filtrow.addWidget(etykieta)
    widok.pasek_filtrow.addWidget(pole, 1)
    return pole


def _przycisk_szukaj(widok: WidokListy) -> QPushButton:
    przycisk = QPushButton("&Filtruj")
    przycisk.setToolTip("Zastosuj filtry (Enter w polu wyszukiwania)")
    przycisk.clicked.connect(lambda: widok.odswiez(1))
    widok.pasek_filtrow.addWidget(przycisk)
    return przycisk


class ZakladkaRezerwacji(WidokListy):
    KOLUMNY = ["Nr", "Początek", "Koniec", "Sprzęt", "Egzemplarz", "Osoba", "Stan"]
    KOMUNIKAT_PUSTEJ = "Brak zatwierdzonych rezerwacji sprzętu spełniających kryteria."

    ZAKRESY = [("Dziś", 1), ("Najbliższe 7 dni", 7), ("Wszystkie terminy", None)]

    def __init__(self, klient: KlientApi, wykonawca: Wykonawca, parent=None):
        super().__init__(wykonawca, parent)
        self.klient = klient
        self.szukaj = _pole_szukania(self, "osoba, sprzęt, numer inwentarzowy lub nr rezerwacji")
        etykieta = QLabel("&Termin:")
        self.zakres = QComboBox()
        for nazwa, _ in self.ZAKRESY:
            self.zakres.addItem(nazwa)
        self.zakres.setCurrentIndex(1)
        etykieta.setBuddy(self.zakres)
        self.zakres.currentIndexChanged.connect(lambda _: self.odswiez(1))
        self.pokaz_wydane = QCheckBox("Pokaż także wy&dane")
        self.pokaz_wydane.toggled.connect(lambda _: self.odswiez(1))
        self.pasek_filtrow.addWidget(etykieta)
        self.pasek_filtrow.addWidget(self.zakres)
        self.pasek_filtrow.addWidget(self.pokaz_wydane)
        _przycisk_szukaj(self)

        self.przycisk_wydaj = QPushButton("&Wydaj sprzęt…")
        self.przycisk_wydaj.setToolTip("Otwórz szczegóły wybranej rezerwacji (Enter)")
        self.przycisk_wydaj.setEnabled(False)
        self.pasek_akcji.addWidget(self.przycisk_wydaj)
        self.zaznaczenie_zmienione.connect(self._aktualizuj_akcje)

    def _aktualizuj_akcje(self):
        r = self.zaznaczony()
        self.przycisk_wydaj.setEnabled(isinstance(r, Rezerwacja) and r.mozna_wydac and not self.ladowanie)

    def _pobierz(self, strona):
        szukaj = self.szukaj.text()
        dni = self.ZAKRESY[self.zakres.currentIndex()][1]
        od = do = None
        if dni is not None:
            od = datetime.now(STREFA).replace(hour=0, minute=0, second=0, microsecond=0)
            do = od + timedelta(days=dni)
        tylko = not self.pokaz_wydane.isChecked()
        return lambda: self.klient.rezerwacje_do_obslugi(
            szukaj=szukaj, od=od, do=do, tylko_do_wydania=tylko, strona=strona)

    def _wiersz(self, r: Rezerwacja):
        return [
            str(r.id), pokaz_date(r.poczatek), pokaz_date(r.koniec),
            f"{r.zasob.nazwa} ({r.zasob.lokalizacja})" if r.zasob.lokalizacja else r.zasob.nazwa,
            r.egzemplarz.opis if r.egzemplarz else "brak przypisanego egzemplarza",
            r.uzytkownik.nazwa, r.opis_stanu,
        ]

    def _kolor(self, r: Rezerwacja):
        if r.wypozyczenie is None and not r.mozna_wydac:
            return KOLOR_OSTRZEZENIA
        return None


class ZakladkaWypozyczen(WidokListy):
    KOLUMNY = ["Nr", "Sprzęt", "Egzemplarz", "Osoba", "Wydano", "Termin zwrotu", "Zwrócono", "Stan"]
    KOMUNIKAT_PUSTEJ = "Brak wypożyczeń spełniających kryteria."

    # (nazwa, otwarte, opóźnione)
    FILTRY = [("Otwarte", True, None), ("Tylko opóźnione", True, True),
              ("Zwrócone", False, None), ("Wszystkie", None, None)]

    def __init__(self, klient: KlientApi, wykonawca: Wykonawca, parent=None):
        super().__init__(wykonawca, parent)
        self.klient = klient
        self.szukaj = _pole_szukania(self, "osoba, sprzęt lub numer inwentarzowy")
        etykieta = QLabel("P&okaż:")
        self.filtr = QComboBox()
        for nazwa, *_ in self.FILTRY:
            self.filtr.addItem(nazwa)
        etykieta.setBuddy(self.filtr)
        self.filtr.currentIndexChanged.connect(lambda _: self.odswiez(1))
        self.pasek_filtrow.addWidget(etykieta)
        self.pasek_filtrow.addWidget(self.filtr)
        _przycisk_szukaj(self)

        self.przycisk_zwrot = QPushButton("Przyjmij &zwrot…")
        self.przycisk_zwrot.setToolTip("Zapisz zwrot wybranego wypożyczenia (Enter)")
        self.przycisk_zwrot.setEnabled(False)
        self.pasek_akcji.addWidget(self.przycisk_zwrot)
        self.zaznaczenie_zmienione.connect(self._aktualizuj_akcje)

    def _aktualizuj_akcje(self):
        w = self.zaznaczony()
        self.przycisk_zwrot.setEnabled(isinstance(w, Wypozyczenie) and w.otwarte and not self.ladowanie)

    def _pobierz(self, strona):
        _, otwarte, opoznione = self.FILTRY[self.filtr.currentIndex()]
        szukaj = self.szukaj.text()
        return lambda: self.klient.wypozyczenia(
            otwarte=otwarte, opoznione=opoznione, szukaj=szukaj, strona=strona)

    def _wiersz(self, w: Wypozyczenie):
        return [
            str(w.id), w.zasob.nazwa, w.egzemplarz.opis, w.uzytkownik.nazwa,
            pokaz_date(w.wydano), pokaz_date(w.termin_zwrotu), pokaz_date(w.zwrocono), w.opis_stanu,
        ]

    def _kolor(self, w: Wypozyczenie):
        return KOLOR_BLEDU if w.otwarte and w.opoznione else None


class ZakladkaHistorii(WidokListy):
    KOLUMNY = ["Czas", "Rodzaj", "Opis", "Wykonawca", "Rezerwacja", "Wypożyczenie"]
    KOMUNIKAT_PUSTEJ = "Brak zdarzeń w historii."

    RODZAJE = [
        ("Wszystkie zdarzenia", ""),
        ("Tylko wydania", "WYDANIE_SPRZETU"),
        ("Tylko zwroty", "ZWROT_SPRZETU"),
        ("Zatwierdzenia rezerwacji", "ZATWIERDZENIE_REZERWACJI"),
        ("Utworzenia rezerwacji", "UTWORZENIE_REZERWACJI"),
    ]

    def __init__(self, klient: KlientApi, wykonawca: Wykonawca, parent=None):
        super().__init__(wykonawca, parent)
        self.klient = klient
        etykieta = QLabel("&Rodzaj:")
        self.rodzaj = QComboBox()
        for nazwa, _ in self.RODZAJE:
            self.rodzaj.addItem(nazwa)
        etykieta.setBuddy(self.rodzaj)
        self.rodzaj.currentIndexChanged.connect(lambda _: self.odswiez(1))
        self.pasek_filtrow.addWidget(etykieta)
        self.pasek_filtrow.addWidget(self.rodzaj)
        self.pasek_filtrow.addStretch(1)
        info = QLabel("Czas w strefie Europe/Warsaw, zapisany przez serwer.")
        info.setEnabled(False)
        self.pasek_filtrow.addWidget(info)

    def _pobierz(self, strona):
        rodzaj = self.RODZAJE[self.rodzaj.currentIndex()][1]
        return lambda: self.klient.historia(rodzaj=rodzaj, strona=strona)

    def _wiersz(self, z: Zdarzenie):
        return [
            pokaz_date(z.czas, z_sekundami=True), z.nazwa_rodzaju, z.opis,
            z.wykonawca.nazwa if z.wykonawca else "—",
            str(z.rezerwacja_id) if z.rezerwacja_id else "—",
            str(z.wypozyczenie_id) if z.wypozyczenie_id else "—",
        ]
