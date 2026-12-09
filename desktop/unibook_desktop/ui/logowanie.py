"""Okno adresu serwera i logowania."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from ..api import KlientApi, Sesja
from ..komunikaty import opis_bledu
from ..konfiguracja import BlednyAdres, Konfiguracja, normalizuj_adres
from .watki import Wykonawca
from .wspolne import KOLOR_BLEDU


class OknoLogowania(QDialog):
    zalogowano = pyqtSignal(object, object)  # KlientApi, Sesja

    def __init__(self, konfiguracja: Konfiguracja, wykonawca: Wykonawca, komunikat: str = ""):
        super().__init__()
        self.konf = konfiguracja
        self.wykonawca = wykonawca
        self._klient: KlientApi | None = None
        self.setWindowTitle("UniBook — logowanie obsługi")
        self.setMinimumWidth(420)

        uklad = QVBoxLayout(self)
        naglowek = QLabel("<b>UniBook</b> — wydawanie i przyjmowanie sprzętu")
        uklad.addWidget(naglowek)

        formularz = QFormLayout()
        self.adres = QLineEdit(self.konf.adres_api)
        self.adres.setToolTip("Adres API UniBook, np. http://localhost:8000/api/v1/")
        if self.konf.z_srodowiska:
            self.adres.setReadOnly(True)
            self.adres.setToolTip("Adres ustawiony zmienną środowiskową UNIBOOK_API_URL.")
        self.login = QLineEdit(self.konf.ostatni_login)
        self.haslo = QLineEdit()
        self.haslo.setEchoMode(QLineEdit.EchoMode.Password)
        for tekst, pole in (("&Adres serwera:", self.adres), ("&Login:", self.login),
                            ("&Hasło:", self.haslo)):
            etykieta = QLabel(tekst)
            etykieta.setBuddy(pole)
            formularz.addRow(etykieta, pole)
        uklad.addLayout(formularz)

        self.stan = QLabel(komunikat)
        self.stan.setWordWrap(True)
        if komunikat:
            self.stan.setStyleSheet(f"color: {KOLOR_BLEDU.name()}; font-weight: bold;")
        uklad.addWidget(self.stan)

        przyciski = QDialogButtonBox()
        self.przycisk = QPushButton("&Zaloguj")
        self.przycisk.setDefault(True)
        przyciski.addButton(self.przycisk, QDialogButtonBox.ButtonRole.AcceptRole)
        self.przycisk_zakoncz = przyciski.addButton("Za&kończ", QDialogButtonBox.ButtonRole.RejectRole)
        self.przycisk.clicked.connect(self._zaloguj)
        self.przycisk_zakoncz.clicked.connect(self.reject)
        uklad.addWidget(przyciski)

        (self.haslo if self.login.text() else self.login).setFocus()

    def _ustaw_zajety(self, zajety: bool) -> None:
        for w in (self.adres, self.login, self.haslo, self.przycisk):
            w.setEnabled(not zajety)
        self.setCursor(Qt.CursorShape.BusyCursor) if zajety else self.unsetCursor()

    def _blad(self, tekst: str) -> None:
        self.stan.setText(tekst)
        self.stan.setStyleSheet(f"color: {KOLOR_BLEDU.name()}; font-weight: bold;")

    def _zaloguj(self) -> None:
        try:
            adres = normalizuj_adres(self.adres.text())
        except BlednyAdres as exc:
            self._blad(str(exc))
            self.adres.setFocus()
            return
        login = self.login.text().strip()
        haslo = self.haslo.text()
        if not login or not haslo:
            self._blad("Podaj login i hasło.")
            (self.login if not login else self.haslo).setFocus()
            return

        self.adres.setText(adres)
        if not self.konf.z_srodowiska:
            self.konf.adres_api = adres
        self.konf.ostatni_login = login
        try:
            self.konf.zapisz()  # zapisuje adres i login, nigdy hasła
        except OSError:
            pass

        self._klient = KlientApi(adres, self.konf.limity)
        klient = self._klient
        self.stan.setStyleSheet("")
        self.stan.setText("Łączenie z serwerem…")
        self._ustaw_zajety(True)
        self.wykonawca.uruchom(lambda: klient.zaloguj(login, haslo),
                               self._po_zalogowaniu, self._po_bledzie, wlasciciel=self)
        # Hasło nie jest przechowywane dłużej niż to konieczne.
        self.haslo.clear()

    def _po_zalogowaniu(self, sesja: Sesja) -> None:
        self._ustaw_zajety(False)
        klient = self._klient
        if not sesja.uzytkownik.jest_obsluga:
            token = klient.odbierz_token()
            self.wykonawca.uruchom(lambda: klient.uniewaznij_token(token), lambda _: None, lambda _: None)
            self._blad(f"Konto {sesja.uzytkownik.username} ma rolę: {sesja.uzytkownik.opis_rol}. "
                       "Aplikacja desktopowa jest przeznaczona dla obsługi i administratora.")
            self.haslo.setFocus()
            return
        self.zalogowano.emit(klient, sesja)
        self.accept()

    def _po_bledzie(self, blad: BaseException) -> None:
        self._ustaw_zajety(False)
        self._blad(opis_bledu(blad))
        self.haslo.setFocus()
