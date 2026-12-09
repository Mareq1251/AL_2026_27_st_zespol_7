"""Wykonywanie żądań API poza głównym wątkiem interfejsu.

Każde wywołanie klienta API uruchamia się w puli wątków Qt. Wynik wraca do
wątku interfejsu przez połączenie kolejkowane sygnału. Dzięki temu okno nie
zamarza podczas oczekiwania na serwer.

Po wylogowaniu lub wygaśnięciu sesji numer pokolenia rośnie, a spóźnione
wyniki poprzedniej sesji są odrzucane i nie trafiają do nowych widoków.
"""

from __future__ import annotations

import itertools
from typing import Any, Callable

from PyQt6 import sip
from PyQt6.QtCore import QObject, QRunnable, Qt, QThreadPool, pyqtSignal, pyqtSlot

from ..api import bledy


class _Sygnaly(QObject):
    zakonczono = pyqtSignal(int, bool, object)


class _Zadanie(QRunnable):
    def __init__(self, numer: int, funkcja: Callable[[], Any]):
        super().__init__()
        # Obiekt żyje do odebrania wyniku, ponieważ referencję trzyma Wykonawca.
        self.setAutoDelete(False)
        self.numer = numer
        self.funkcja = funkcja
        self.sygnaly = _Sygnaly()

    def run(self) -> None:  # wątek roboczy
        try:
            wynik = self.funkcja()
        except Exception as exc:  # noqa: BLE001 - każdy błąd trafia do interfejsu
            self.sygnaly.zakonczono.emit(self.numer, False, exc)
        else:
            self.sygnaly.zakonczono.emit(self.numer, True, wynik)


class Wykonawca(QObject):
    """Uruchamia funkcje w tle i przekazuje wyniki do wątku interfejsu."""

    sesja_wygasla = pyqtSignal(str)
    liczba_aktywnych = pyqtSignal(int)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._pula = QThreadPool.globalInstance()
        self._numery = itertools.count(1)
        self._oczekujace: dict[int, tuple] = {}
        self._pokolenie = 0

    def nowe_pokolenie(self) -> None:
        """Unieważnia wyniki wszystkich trwających żądań."""
        self._pokolenie += 1
        self._oczekujace.clear()
        self.liczba_aktywnych.emit(0)

    def uruchom(self, funkcja: Callable[[], Any], przy_sukcesie: Callable[[Any], None],
                przy_bledzie: Callable[[BaseException], None],
                wlasciciel: QObject | None = None) -> None:
        numer = next(self._numery)
        zadanie = _Zadanie(numer, funkcja)
        zadanie.sygnaly.zakonczono.connect(self._zakonczono, Qt.ConnectionType.QueuedConnection)
        self._oczekujace[numer] = (zadanie, przy_sukcesie, przy_bledzie, wlasciciel, self._pokolenie)
        self.liczba_aktywnych.emit(len(self._oczekujace))
        self._pula.start(zadanie)

    @pyqtSlot(int, bool, object)
    def _zakonczono(self, numer: int, sukces: bool, wynik: object) -> None:
        wpis = self._oczekujace.pop(numer, None)
        self.liczba_aktywnych.emit(len(self._oczekujace))
        if wpis is None:
            return
        _, przy_sukcesie, przy_bledzie, wlasciciel, pokolenie = wpis
        if pokolenie != self._pokolenie:
            return
        if wlasciciel is not None and sip.isdeleted(wlasciciel):
            return
        if not sukces and isinstance(wynik, bledy.SesjaWygasla):
            self.sesja_wygasla.emit(wynik.komunikat)
            return
        try:
            (przy_sukcesie if sukces else przy_bledzie)(wynik)
        except RuntimeError as exc:
            # Widok mógł zostać zamknięty w trakcie żądania.
            if "has been deleted" not in str(exc):
                raise
