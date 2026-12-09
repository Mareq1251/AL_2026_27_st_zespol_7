"""Okno główne obsługi."""

from __future__ import annotations

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtGui import QAction, QCloseEvent, QKeySequence
from PyQt6.QtWidgets import QLabel, QMainWindow, QMessageBox, QTabWidget, QVBoxLayout, QWidget

from .. import __version__
from ..api import KlientApi, Sesja
from .dialogi import DialogWydania, DialogZwrotu
from .watki import Wykonawca
from .zakladki import ZakladkaHistorii, ZakladkaRezerwacji, ZakladkaWypozyczen


class OknoGlowne(QMainWindow):
    wylogowanie = pyqtSignal()
    zamknieto = pyqtSignal()

    def __init__(self, klient: KlientApi, sesja: Sesja, wykonawca: Wykonawca):
        super().__init__()
        self.klient = klient
        self.sesja = sesja
        self.wykonawca = wykonawca
        self._wylogowywanie = False
        self.setWindowTitle("UniBook — obsługa wydań i zwrotów")
        self.resize(1100, 650)

        centralny = QWidget()
        uklad = QVBoxLayout(centralny)
        if sesja.dane_testowe or klient.dane_testowe:
            baner = QLabel("SERWER TESTOWY — dane przykładowe. To nie jest backend UniBook; "
                           "wyniki nie potwierdzają integracji.")
            baner.setStyleSheet("background: #b00020; color: white; font-weight: bold; padding: 6px;")
            baner.setWordWrap(True)
            uklad.addWidget(baner)

        self.zakladki = QTabWidget()
        self.rezerwacje = ZakladkaRezerwacji(klient, wykonawca)
        self.wypozyczenia = ZakladkaWypozyczen(klient, wykonawca)
        self.historia = ZakladkaHistorii(klient, wykonawca)
        self.zakladki.addTab(self.rezerwacje, "Do wydania (Ctrl+1)")
        self.zakladki.addTab(self.wypozyczenia, "Wypożyczenia (Ctrl+2)")
        self.zakladki.addTab(self.historia, "Historia (Ctrl+3)")
        self.zakladki.currentChanged.connect(self._zmiana_zakladki)
        uklad.addWidget(self.zakladki)
        self.setCentralWidget(centralny)

        self.rezerwacje.akcja_domyslna.connect(self._wydaj)
        self.rezerwacje.przycisk_wydaj.clicked.connect(self._wydaj)
        self.wypozyczenia.akcja_domyslna.connect(self._zwrot)
        self.wypozyczenia.przycisk_zwrot.clicked.connect(self._zwrot)

        self._menu()

        u = sesja.uzytkownik
        self.etykieta_uzytkownika = QLabel(f"Zalogowano: {u.nazwa} — {u.opis_rol}")
        self.etykieta_serwera = QLabel(f"Serwer: {klient.adres_api}")
        self.etykieta_aktywnosci = QLabel()
        pasek = self.statusBar()
        pasek.addPermanentWidget(self.etykieta_aktywnosci)
        pasek.addPermanentWidget(self.etykieta_serwera)
        pasek.addPermanentWidget(self.etykieta_uzytkownika)
        wykonawca.liczba_aktywnych.connect(self._aktywnosc)

        self.rezerwacje.odswiez(1)

    def _menu(self) -> None:
        menu = self.menuBar().addMenu("Pro&gram")
        odswiez = QAction("&Odśwież", self)
        odswiez.setShortcut(QKeySequence(QKeySequence.StandardKey.Refresh))
        odswiez.triggered.connect(self.odswiez_biezaca)
        wyloguj = QAction("&Wyloguj", self)
        wyloguj.setShortcut(QKeySequence("Ctrl+Shift+L"))
        wyloguj.triggered.connect(self._wyloguj)
        zakoncz = QAction("&Zakończ", self)
        zakoncz.setShortcut(QKeySequence("Ctrl+Q"))
        zakoncz.triggered.connect(self.close)
        for akcja in (odswiez, wyloguj):
            menu.addAction(akcja)
        menu.addSeparator()
        menu.addAction(zakoncz)

        for i in range(3):
            skrot = QAction(self)
            skrot.setShortcut(QKeySequence(f"Ctrl+{i + 1}"))
            skrot.triggered.connect(lambda _=False, n=i: self.zakladki.setCurrentIndex(n))
            self.addAction(skrot)

        pomoc = self.menuBar().addMenu("Pomo&c")
        skroty = QAction("&Skróty klawiszowe", self)
        skroty.triggered.connect(self._pokaz_skroty)
        pomoc.addAction(skroty)

    def _pokaz_skroty(self) -> None:
        QMessageBox.information(
            self, "Skróty klawiszowe",
            "F5 — odśwież bieżącą listę\n"
            "Ctrl+1 / Ctrl+2 / Ctrl+3 — zakładki\n"
            "Enter na wierszu — wydanie lub zwrot\n"
            "Alt+Lewo / Alt+Prawo — poprzednia / następna strona\n"
            "Alt+podkreślona litera — przejście do pola lub przycisku\n"
            "Ctrl+Shift+L — wylogowanie\n"
            "Ctrl+Q — zakończenie programu\n\n"
            f"UniBook Desktop {__version__}")

    def _aktywnosc(self, liczba: int) -> None:
        self.etykieta_aktywnosci.setText("⟳ komunikacja z serwerem…" if liczba else "")

    def _zmiana_zakladki(self, indeks: int) -> None:
        widok = self.zakladki.widget(indeks)
        if hasattr(widok, "wczytano") and not widok.wczytano and not widok.ladowanie:
            widok.odswiez(1)

    def odswiez_biezaca(self) -> None:
        widok = self.zakladki.currentWidget()
        if hasattr(widok, "odswiez"):
            widok.odswiez()

    def _odswiez_po_operacji(self) -> None:
        """Po wydaniu lub zwrocie wszystkie listy pokazują dane z serwera."""
        for widok in (self.rezerwacje, self.wypozyczenia, self.historia):
            if widok is self.zakladki.currentWidget() or widok.wczytano:
                widok.odswiez()

    def _wydaj(self) -> None:
        r = self.rezerwacje.zaznaczony()
        if r is None:
            return
        dialog = DialogWydania(self.klient, self.wykonawca, r.id, self)
        dialog.exec()
        dialog.deleteLater()
        if self._wylogowywanie:
            return
        if dialog.zapisano and dialog.wynik:
            w = dialog.wynik.wypozyczenie
            self.statusBar().showMessage(
                f"Wydano {w.egzemplarz.numer_inwentarzowy} — wypożyczenie nr {w.id}", 10000)
        self._odswiez_po_operacji()

    def _zwrot(self) -> None:
        w = self.wypozyczenia.zaznaczony()
        if w is None:
            return
        dialog = DialogZwrotu(self.klient, self.wykonawca, w.id, self)
        dialog.exec()
        dialog.deleteLater()
        if self._wylogowywanie:
            return
        if dialog.zapisano and dialog.wynik:
            wyn = dialog.wynik.wypozyczenie
            self.statusBar().showMessage(
                f"Przyjęto zwrot {wyn.egzemplarz.numer_inwentarzowy} — wypożyczenie nr {wyn.id}", 10000)
        self._odswiez_po_operacji()

    def _wyloguj(self) -> None:
        odp = QMessageBox.question(self, "Wylogowanie", "Wylogować się z programu?",
                                   QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                   QMessageBox.StandardButton.Yes)
        if odp == QMessageBox.StandardButton.Yes:
            self.wylogowanie.emit()

    def wyczysc(self) -> None:
        """Usuwa dane chronione z widoków przed zamknięciem okna."""
        for widok in (self.rezerwacje, self.wypozyczenia, self.historia):
            widok.wyczysc()
        self.etykieta_uzytkownika.clear()

    def zamknij_po_wylogowaniu(self) -> None:
        self._wylogowywanie = True
        self.close()

    def closeEvent(self, zdarzenie: QCloseEvent) -> None:
        if not self._wylogowywanie:
            self.zamknieto.emit()
        super().closeEvent(zdarzenie)
