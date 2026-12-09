"""Elementy interfejsu używane przez wiele widoków."""

from __future__ import annotations

from typing import Any, Callable

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..api.modele import Strona
from ..komunikaty import opis_bledu
from .watki import Wykonawca

KOLOR_BLEDU = QColor("#b00020")
KOLOR_OSTRZEZENIA = QColor("#a15c00")


def odmiana_pozycji(n: int) -> str:
    if n == 1:
        return "1 pozycja"
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return f"{n} pozycje"
    return f"{n} pozycji"


class WidokListy(QWidget):
    """Tabela z filtrami, stanem ładowania, obsługą błędów i paginacją.

    Klasy pochodne ustawiają KOLUMNY oraz implementują _pobierz i _wiersz.
    """

    KOLUMNY: list[str] = []
    KOMUNIKAT_PUSTEJ = "Brak wyników."
    zaznaczenie_zmienione = pyqtSignal()
    akcja_domyslna = pyqtSignal()

    def __init__(self, wykonawca: Wykonawca, parent: QWidget | None = None):
        super().__init__(parent)
        self.wykonawca = wykonawca
        self._elementy: list = []
        self._strona = 1
        self._numer_zadania = 0
        self._wczytano = False
        self.ladowanie = False

        uklad = QVBoxLayout(self)
        self.pasek_filtrow = QHBoxLayout()
        uklad.addLayout(self.pasek_filtrow)

        wiersz_stanu = QHBoxLayout()
        self.etykieta_stanu = QLabel()
        self.etykieta_stanu.setWordWrap(True)
        self.etykieta_stanu.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.przycisk_ponow = QPushButton("Spróbuj &ponownie")
        self.przycisk_ponow.clicked.connect(lambda: self.odswiez())
        self.przycisk_ponow.hide()
        wiersz_stanu.addWidget(self.etykieta_stanu, 1)
        wiersz_stanu.addWidget(self.przycisk_ponow)
        uklad.addLayout(wiersz_stanu)

        self.tabela = QTableWidget(0, len(self.KOLUMNY))
        self.tabela.setHorizontalHeaderLabels(self.KOLUMNY)
        self.tabela.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tabela.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tabela.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tabela.setAlternatingRowColors(True)
        self.tabela.verticalHeader().setVisible(False)
        self.tabela.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.tabela.horizontalHeader().setStretchLastSection(True)
        self.tabela.setTabKeyNavigation(False)
        self.tabela.itemSelectionChanged.connect(self.zaznaczenie_zmienione)
        self.tabela.itemActivated.connect(lambda _: self.akcja_domyslna.emit())
        uklad.addWidget(self.tabela, 1)

        dol = QHBoxLayout()
        self.pasek_akcji = QHBoxLayout()
        dol.addLayout(self.pasek_akcji)
        dol.addStretch(1)
        self.przycisk_poprzednia = QPushButton("◀ Poprzednia")
        self.przycisk_poprzednia.setToolTip("Poprzednia strona (Alt+Lewo)")
        self.przycisk_poprzednia.setShortcut("Alt+Left")
        self.etykieta_strony = QLabel()
        self.przycisk_nastepna = QPushButton("Następna ▶")
        self.przycisk_nastepna.setToolTip("Następna strona (Alt+Prawo)")
        self.przycisk_nastepna.setShortcut("Alt+Right")
        self.przycisk_poprzednia.clicked.connect(lambda: self.odswiez(self._strona - 1))
        self.przycisk_nastepna.clicked.connect(lambda: self.odswiez(self._strona + 1))
        for w in (self.przycisk_poprzednia, self.etykieta_strony, self.przycisk_nastepna):
            dol.addWidget(w)
        uklad.addLayout(dol)
        self._ustaw_pager(None)

    # --- do nadpisania ----------------------------------------------------

    def _pobierz(self, strona: int) -> Callable[[], Strona]:
        raise NotImplementedError

    def _wiersz(self, element: Any) -> list[str]:
        raise NotImplementedError

    def _kolor(self, element: Any) -> QColor | None:
        return None

    # --- API widoku -------------------------------------------------------

    @property
    def wczytano(self) -> bool:
        return self._wczytano

    def zaznaczony(self) -> Any:
        wiersze = self.tabela.selectionModel().selectedRows()
        if not wiersze:
            return None
        i = wiersze[0].row()
        return self._elementy[i] if 0 <= i < len(self._elementy) else None

    def odswiez(self, strona: int | None = None) -> None:
        if strona is None:
            strona = self._strona
        strona = max(1, strona)
        self._numer_zadania += 1
        numer = self._numer_zadania
        self.ladowanie = True
        self._pokaz_stan("Ładowanie danych z serwera…")
        self.przycisk_ponow.hide()
        self.przycisk_poprzednia.setEnabled(False)
        self.przycisk_nastepna.setEnabled(False)
        self.wykonawca.uruchom(
            self._pobierz(strona),
            lambda wynik: self._po_pobraniu(numer, wynik),
            lambda blad: self._po_bledzie(numer, strona, blad),
            wlasciciel=self,
        )

    def wyczysc(self) -> None:
        """Usuwa dane z widoku, np. po wylogowaniu."""
        self._numer_zadania += 1
        self._elementy = []
        self.tabela.setRowCount(0)
        self._wczytano = False
        self._strona = 1
        self._pokaz_stan("")
        self._ustaw_pager(None)

    # --- obsługa wyników --------------------------------------------------

    def _po_pobraniu(self, numer: int, strona: Strona) -> None:
        if numer != self._numer_zadania:
            return
        self.ladowanie = False
        self._wczytano = True
        self._strona = strona.numer
        zaznaczony_id = getattr(self.zaznaczony(), "id", None)
        self._elementy = list(strona.elementy)
        self.tabela.setRowCount(len(self._elementy))
        for i, element in enumerate(self._elementy):
            kolor = self._kolor(element)
            for j, tekst in enumerate(self._wiersz(element)):
                pozycja = QTableWidgetItem(tekst)
                pozycja.setToolTip(tekst)
                if kolor is not None:
                    pozycja.setForeground(kolor)
                self.tabela.setItem(i, j, pozycja)
            if zaznaczony_id is not None and getattr(element, "id", None) == zaznaczony_id:
                self.tabela.selectRow(i)
        if not self._elementy:
            self._pokaz_stan(self.KOMUNIKAT_PUSTEJ)
        else:
            self._pokaz_stan("")
        self._ustaw_pager(strona)
        self.zaznaczenie_zmienione.emit()

    def _po_bledzie(self, numer: int, strona: int, blad: BaseException) -> None:
        if numer != self._numer_zadania:
            return
        self.ladowanie = False
        # Błąd pobierania nie może wyglądać jak pusta lista.
        self._elementy = []
        self.tabela.setRowCount(0)
        self._strona = strona
        self._pokaz_stan(f"Nie udało się pobrać danych. {opis_bledu(blad)}", blad=True)
        self.przycisk_ponow.show()
        self._ustaw_pager(None)
        self.zaznaczenie_zmienione.emit()

    def _pokaz_stan(self, tekst: str, blad: bool = False) -> None:
        self.etykieta_stanu.setText(tekst)
        self.etykieta_stanu.setStyleSheet(f"color: {KOLOR_BLEDU.name()}; font-weight: bold;" if blad else "")
        self.etykieta_stanu.setVisible(bool(tekst))

    def _ustaw_pager(self, strona: Strona[Any] | None) -> None:
        if strona is None:
            self.etykieta_strony.setText("")
            self.przycisk_poprzednia.setEnabled(False)
            self.przycisk_nastepna.setEnabled(False)
            return
        self.etykieta_strony.setText(
            f"Strona {strona.numer} z {strona.liczba_stron} · {odmiana_pozycji(strona.liczba)}"
        )
        self.przycisk_poprzednia.setEnabled(strona.jest_poprzednia)
        self.przycisk_nastepna.setEnabled(strona.jest_nastepna)
