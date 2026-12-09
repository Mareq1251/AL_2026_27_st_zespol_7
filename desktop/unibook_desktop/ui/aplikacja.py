"""Sterowanie cyklem życia programu: logowanie, praca, wylogowanie."""

from __future__ import annotations

import sys

from PyQt6.QtCore import QObject, Qt
from PyQt6.QtWidgets import QApplication

from .. import __version__
from ..api import KlientApi, Sesja
from ..api.bledy import BladApi
from ..konfiguracja import Konfiguracja
from .logowanie import OknoLogowania
from .okno_glowne import OknoGlowne
from .watki import Wykonawca


class Aplikacja(QObject):
    def __init__(self, qapp: QApplication):
        super().__init__()
        self.qapp = qapp
        self.konf = Konfiguracja.wczytaj()
        self.wykonawca = Wykonawca(self)
        self.wykonawca.sesja_wygasla.connect(self._sesja_wygasla)
        self.klient: KlientApi | None = None
        self.okno: OknoGlowne | None = None
        self.logowanie: OknoLogowania | None = None

    def start(self) -> None:
        self._pokaz_logowanie()

    def _pokaz_logowanie(self, komunikat: str = "") -> None:
        self.logowanie = OknoLogowania(self.konf, self.wykonawca, komunikat)
        self.logowanie.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.logowanie.zalogowano.connect(self._po_zalogowaniu)
        self.logowanie.rejected.connect(self._logowanie_anulowane)
        self.logowanie.show()

    def _logowanie_anulowane(self) -> None:
        if self.okno is None:
            self.qapp.quit()

    def _po_zalogowaniu(self, klient: KlientApi, sesja: Sesja) -> None:
        self.klient = klient
        self.okno = OknoGlowne(klient, sesja, self.wykonawca)
        self.okno.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.okno.wylogowanie.connect(self._wyloguj)
        self.okno.zamknieto.connect(self._zamknieto_okno)
        self.okno.show()

    def _zakoncz_sesje(self, uniewaznij: bool, komunikat: str) -> None:
        # Spóźnione wyniki żądań poprzedniej sesji zostaną odrzucone.
        self.wykonawca.nowe_pokolenie()
        klient, self.klient = self.klient, None
        okno, self.okno = self.okno, None
        token = klient.odbierz_token() if klient else None
        # Okno logowania pojawia się przed zamknięciem głównego, aby Qt nie
        # zakończył programu po zamknięciu ostatniego okna.
        self._pokaz_logowanie(komunikat)
        if okno is not None:
            okno.wyczysc()
            okno.zamknij_po_wylogowaniu()
        if uniewaznij and klient is not None and token:
            self.wykonawca.uruchom(lambda: klient.uniewaznij_token(token), lambda _: None, lambda _: None)

    def _wyloguj(self) -> None:
        self._zakoncz_sesje(True, "Wylogowano.")

    def _sesja_wygasla(self, komunikat: str) -> None:
        if self.okno is None:
            return
        self._zakoncz_sesje(False, komunikat or "Sesja wygasła. Zaloguj się ponownie.")

    def _zamknieto_okno(self) -> None:
        """Zamknięcie programu: krótka próba unieważnienia tokenu na serwerze."""
        klient, self.klient = self.klient, None
        self.okno = None
        if klient is not None:
            token = klient.odbierz_token()
            klient.limity = (1.0, 1.0)
            try:
                klient.uniewaznij_token(token)
            except BladApi:
                pass


def uruchom(argv: list[str]) -> int:
    qapp = QApplication(argv)
    qapp.setApplicationName("UniBook Desktop")
    qapp.setOrganizationName("UniBook")
    qapp.setApplicationVersion(__version__)
    aplikacja = Aplikacja(qapp)
    aplikacja.start()
    return qapp.exec()


if __name__ == "__main__":
    sys.exit(uruchom(sys.argv))
