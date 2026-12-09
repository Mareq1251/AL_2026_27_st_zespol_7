"""Okna wydania i zwrotu sprzętu.

Zasady wspólne:
- szczegóły są pobierane z serwera przy otwarciu okna, a nie kopiowane z listy;
- przycisk zapisu jest zablokowany na czas żądania, a okna nie można wtedy zamknąć;
- sukces jest pokazywany dopiero po odpowiedzi serwera, z czasem zapisanym przez serwer;
- jedno okno używa jednego klucza operacji, więc ponowienie nie tworzy duplikatu.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QCloseEvent
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..api import KlientApi, bledy, nowy_klucz_operacji
from ..api.modele import STANY_TECHNICZNE, Rezerwacja, Wypozyczenie, pokaz_date
from ..komunikaty import opis_bledu
from ..operacje import (
    OperacjaOdrzucona,
    StanNieznany,
    WynikOperacji,
    ZapisNiepotwierdzony,
    przyjmij_zwrot,
    wydaj_sprzet,
)
from .watki import Wykonawca
from .wspolne import KOLOR_BLEDU

MAKS_UWAG = 1000


class _DialogOperacji(QDialog):
    TYTUL = ""
    TEKST_PRZYCISKU = ""

    def __init__(self, klient: KlientApi, wykonawca: Wykonawca, parent: QWidget | None = None):
        super().__init__(parent)
        self.klient = klient
        self.wykonawca = wykonawca
        self.klucz_operacji = nowy_klucz_operacji()
        self.zapisano = False
        self._zajety = False
        self.setWindowTitle(self.TYTUL)
        self.setMinimumWidth(520)

        self.uklad = QVBoxLayout(self)
        self.formularz = QFormLayout()
        self.uklad.addLayout(self.formularz)

        self.uwagi = QPlainTextEdit()
        self.uwagi.setTabChangesFocus(True)
        self.uwagi.setPlaceholderText("Opcjonalne uwagi, np. kompletność zestawu")
        self.uwagi.setFixedHeight(80)

        self.stan = QLabel()
        self.stan.setWordWrap(True)
        self.uklad.addWidget(self.stan)

        self.przyciski = QDialogButtonBox()
        self.przycisk_zapisu = QPushButton(self.TEKST_PRZYCISKU)
        self.przycisk_zapisu.setDefault(True)
        self.przycisk_zapisu.setEnabled(False)
        self.przyciski.addButton(self.przycisk_zapisu, QDialogButtonBox.ButtonRole.AcceptRole)
        self.przycisk_zamknij = self.przyciski.addButton("Zamknij", QDialogButtonBox.ButtonRole.RejectRole)
        self.przycisk_zapisu.clicked.connect(self._potwierdz)
        self.przycisk_zamknij.clicked.connect(self.reject)
        self.uklad.addWidget(self.przyciski)

    # --- stan okna --------------------------------------------------------

    def _ustaw_zajety(self, zajety: bool, tekst: str = "") -> None:
        self._zajety = zajety
        self.przycisk_zamknij.setEnabled(not zajety)
        self.uwagi.setReadOnly(zajety)
        if zajety:
            self.przycisk_zapisu.setEnabled(False)
            self._komunikat(tekst or "Trwa komunikacja z serwerem…")
            self.setCursor(Qt.CursorShape.BusyCursor)
        else:
            self.unsetCursor()

    def _komunikat(self, tekst: str, blad: bool = False) -> None:
        self.stan.setText(tekst)
        self.stan.setStyleSheet(f"color: {KOLOR_BLEDU.name()}; font-weight: bold;" if blad else "")

    def reject(self) -> None:
        if self._zajety:
            self._komunikat("Trwa zapis. Poczekaj na odpowiedź serwera przed zamknięciem okna.")
            return
        super().reject()

    def closeEvent(self, zdarzenie: QCloseEvent) -> None:
        if self._zajety:
            zdarzenie.ignore()
            self._komunikat("Trwa zapis. Poczekaj na odpowiedź serwera przed zamknięciem okna.")
            return
        super().closeEvent(zdarzenie)

    def _tekst_uwag(self) -> str | None:
        tekst = self.uwagi.toPlainText().strip()
        if len(tekst) > MAKS_UWAG:
            self._komunikat(f"Uwagi mogą mieć najwyżej {MAKS_UWAG} znaków.", blad=True)
            return None
        return tekst

    def _wiersz(self, etykieta: str, tekst: str = "") -> QLabel:
        wartosc = QLabel(tekst)
        wartosc.setWordWrap(True)
        wartosc.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.formularz.addRow(etykieta, wartosc)
        return wartosc

    # --- do nadpisania ----------------------------------------------------

    def _potwierdz(self) -> None:
        raise NotImplementedError

    # --- wspólna obsługa wyniku zapisu ---------------------------------------

    def _blad_zapisu(self, blad: BaseException, odswiez) -> None:
        self._ustaw_zajety(False)
        if isinstance(blad, ZapisNiepotwierdzony):
            self.przycisk_zapisu.setText("&Ponów " + self.TEKST_PRZYCISKU.replace("&", "").lower())
            self.przycisk_zapisu.setEnabled(True)
            self._komunikat(opis_bledu(blad), blad=True)
            QMessageBox.warning(self, "Brak potwierdzenia zapisu", opis_bledu(blad))
        elif isinstance(blad, StanNieznany):
            self._komunikat(opis_bledu(blad), blad=True)
            QMessageBox.warning(self, "Nieznany stan operacji", opis_bledu(blad))
            odswiez()
        elif isinstance(blad, OperacjaOdrzucona):
            QMessageBox.warning(self, "Operacja odrzucona", opis_bledu(blad))
            if blad.aktualne is not None:
                self._pokaz(blad.aktualne)
            else:
                odswiez()
        elif isinstance(blad, bledy.BrakPolaczenia):
            # Żądanie nie dotarło do serwera, ponowienie jest bezpieczne.
            self.przycisk_zapisu.setEnabled(True)
            self._komunikat(opis_bledu(blad), blad=True)
        else:
            self.przycisk_zapisu.setEnabled(True)
            self._komunikat(opis_bledu(blad), blad=True)
            if isinstance(blad, bledy.BrakUprawnien):
                QMessageBox.warning(self, "Brak uprawnień", opis_bledu(blad))

    def _pokaz(self, obiekt) -> None:
        raise NotImplementedError


class DialogWydania(_DialogOperacji):
    TYTUL = "Wydanie sprzętu"
    TEKST_PRZYCISKU = "&Wydaj sprzęt"

    def __init__(self, klient: KlientApi, wykonawca: Wykonawca, rezerwacja_id: int,
                 parent: QWidget | None = None):
        super().__init__(klient, wykonawca, parent)
        self.rezerwacja_id = rezerwacja_id
        self.rezerwacja: Rezerwacja | None = None
        self.wynik: WynikOperacji | None = None
        self._ponow_ladowanie = False

        self.p_nr = self._wiersz("Rezerwacja:")
        self.p_osoba = self._wiersz("Osoba:")
        self.p_zasob = self._wiersz("Sprzęt:")
        self.p_egz = self._wiersz("Egzemplarz do wydania:")
        self.p_termin = self._wiersz("Termin rezerwacji:")
        self.p_cel = self._wiersz("Cel:")
        self.p_stan = self._wiersz("Stan:")
        etykieta = QLabel("&Uwagi do wydania:")
        etykieta.setBuddy(self.uwagi)
        self.formularz.addRow(etykieta, self.uwagi)
        self._zaladuj()

    def _zaladuj(self) -> None:
        self._ustaw_zajety(True, "Pobieranie aktualnych danych rezerwacji…")
        self.wykonawca.uruchom(
            lambda: self.klient.rezerwacja(self.rezerwacja_id),
            self._po_zaladowaniu, self._blad_ladowania, wlasciciel=self)

    def _po_zaladowaniu(self, r: Rezerwacja) -> None:
        self._ustaw_zajety(False)
        self._pokaz(r)

    def _blad_ladowania(self, blad: BaseException) -> None:
        self._ustaw_zajety(False)
        self._komunikat(f"Nie udało się pobrać rezerwacji. {opis_bledu(blad)}", blad=True)
        self.przycisk_zapisu.setText("&Wczytaj ponownie")
        self.przycisk_zapisu.setEnabled(True)
        self._ponow_ladowanie = True

    def _pokaz(self, r: Rezerwacja) -> None:
        self.rezerwacja = r
        self.p_nr.setText(f"nr {r.id}, status: {r.status.lower()}")
        self.p_osoba.setText(r.uzytkownik.nazwa)
        self.p_zasob.setText(f"{r.zasob.nazwa}, {r.zasob.lokalizacja}".strip(", "))
        if r.egzemplarz:
            stan = STANY_TECHNICZNE.get(r.egzemplarz.stan_techniczny, r.egzemplarz.stan_techniczny)
            self.p_egz.setText(f"<b>{r.egzemplarz.numer_inwentarzowy}</b> {r.egzemplarz.model}"
                               + (f" (stan: {stan})" if stan else ""))
        else:
            self.p_egz.setText("brak przypisanego egzemplarza")
        self.p_termin.setText(f"{pokaz_date(r.poczatek)} – {pokaz_date(r.koniec)}")
        self.p_cel.setText(r.cel or "—")
        self.p_stan.setText(r.opis_stanu)
        if r.wypozyczenie is not None:
            self.przycisk_zapisu.setEnabled(False)
            self._komunikat(f"Sprzęt wydano {pokaz_date(r.wypozyczenie.wydano, True)}. "
                            "Ponowne wydanie nie jest możliwe.")
        elif not r.mozna_wydac:
            self.przycisk_zapisu.setEnabled(False)
            self._komunikat(f"Wydanie niemożliwe. {r.powod_blokady}".strip(), blad=True)
        else:
            self.przycisk_zapisu.setEnabled(True)
            self._komunikat("Sprawdź egzemplarz i potwierdź wydanie.")
            self.uwagi.setFocus()

    def _potwierdz(self) -> None:
        if self._ponow_ladowanie:
            self._ponow_ladowanie = False
            self.przycisk_zapisu.setText(self.TEKST_PRZYCISKU)
            self._zaladuj()
            return
        r = self.rezerwacja
        if r is None:
            return
        uwagi = self._tekst_uwag()
        if uwagi is None:
            return
        opis_sprzetu = (
            f"egzemplarz {r.egzemplarz.numer_inwentarzowy} ({r.zasob.nazwa})"
            if r.egzemplarz is not None
            else f"zasób {r.zasob.nazwa}"
        )
        nr_inw = r.egzemplarz.numer_inwentarzowy if r.egzemplarz is not None else ""
        odpowiedz = QMessageBox.question(
            self, "Potwierdzenie wydania",
            f"Wydać {opis_sprzetu}\n"
            f"osobie: {r.uzytkownik.nazwa}?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True, "Zapisywanie wydania na serwerze…")
        klucz = self.klucz_operacji
        self.wykonawca.uruchom(
            lambda: wydaj_sprzet(self.klient, r.id, uwagi, klucz, numer_inwentarzowy=nr_inw),
            self._po_wydaniu, lambda b: self._blad_zapisu(b, self._zaladuj), wlasciciel=self)

    def _po_wydaniu(self, wynik: WynikOperacji) -> None:
        self._ustaw_zajety(False)
        self.zapisano = True
        self.wynik = wynik
        w = wynik.wypozyczenie
        tekst = (f"Wydano egzemplarz {w.egzemplarz.numer_inwentarzowy}.\n"
                 f"Czas wydania zapisany przez serwer: {pokaz_date(w.wydano, True)}\n"
                 f"Wydał: {w.wydal.nazwa if w.wydal else '—'}\n"
                 f"Termin zwrotu: {pokaz_date(w.termin_zwrotu)}")
        if wynik.potwierdzono_odczytem:
            tekst += "\n\nOdpowiedź na zapis nie dotarła, ale wydanie potwierdzono odczytem stanu z serwera."
        QMessageBox.information(self, "Wydano sprzęt", tekst)
        self.accept()


class DialogZwrotu(_DialogOperacji):
    TYTUL = "Zwrot sprzętu"
    TEKST_PRZYCISKU = "&Zapisz zwrot"

    def __init__(self, klient: KlientApi, wykonawca: Wykonawca, wypozyczenie_id: int,
                 parent: QWidget | None = None):
        super().__init__(klient, wykonawca, parent)
        self.wypozyczenie_id = wypozyczenie_id
        self.wypozyczenie: Wypozyczenie | None = None
        self.wynik: WynikOperacji | None = None

        self.p_nr = self._wiersz("Wypożyczenie:")
        self.p_osoba = self._wiersz("Osoba:")
        self.p_egz = self._wiersz("Egzemplarz:")
        self.p_wydano = self._wiersz("Wydano:")
        self.p_termin = self._wiersz("Termin zwrotu:")
        self.p_uwagi_wyd = self._wiersz("Uwagi przy wydaniu:")

        self.numer = QLineEdit()
        self.numer.setPlaceholderText("Wpisz lub zeskanuj numer z naklejki")
        self.numer.textChanged.connect(self._sprawdz_numer)
        e1 = QLabel("&Numer inwentarzowy:")
        e1.setBuddy(self.numer)
        self.formularz.addRow(e1, self.numer)

        self.stan_techniczny = QComboBox()
        for kod, nazwa in STANY_TECHNICZNE.items():
            self.stan_techniczny.addItem(nazwa, kod)
        self.stan_techniczny.currentIndexChanged.connect(lambda _: self._sprawdz_numer())
        e2 = QLabel("S&tan po zwrocie:")
        e2.setBuddy(self.stan_techniczny)
        self.formularz.addRow(e2, self.stan_techniczny)

        self.uwagi.setPlaceholderText("Wymagane przy usterce lub przeglądzie")
        self.uwagi.textChanged.connect(self._sprawdz_numer)
        e3 = QLabel("&Uwagi do zwrotu:")
        e3.setBuddy(self.uwagi)
        self.formularz.addRow(e3, self.uwagi)
        self._zaladuj()

    def _zaladuj(self) -> None:
        self._ustaw_zajety(True, "Pobieranie aktualnych danych wypożyczenia…")
        self.wykonawca.uruchom(
            lambda: self.klient.wypozyczenie(self.wypozyczenie_id),
            self._po_zaladowaniu, self._blad_ladowania, wlasciciel=self)

    def _po_zaladowaniu(self, w: Wypozyczenie) -> None:
        self._ustaw_zajety(False)
        self._pokaz(w)

    def _blad_ladowania(self, blad: BaseException) -> None:
        self._ustaw_zajety(False)
        self._komunikat(f"Nie udało się pobrać wypożyczenia. {opis_bledu(blad)} "
                        "Zamknij okno i odśwież listę.", blad=True)

    def _pokaz(self, w: Wypozyczenie) -> None:
        self.wypozyczenie = w
        self.p_nr.setText(f"nr {w.id} (rezerwacja nr {w.rezerwacja_id})")
        self.p_osoba.setText(w.uzytkownik.nazwa)
        self.p_egz.setText(f"<b>{w.egzemplarz.numer_inwentarzowy}</b> {w.egzemplarz.model} — {w.zasob.nazwa}")
        self.p_wydano.setText(f"{pokaz_date(w.wydano)}, wydał: {w.wydal.nazwa if w.wydal else '—'}")
        termin = pokaz_date(w.termin_zwrotu)
        self.p_termin.setText(f"{termin} (koniec rezerwacji)" + ("  — OPÓŹNIONE" if w.opoznione else ""))
        self.p_uwagi_wyd.setText(w.uwagi_wydania or "—")
        if w.zwrocono is not None:
            self.przycisk_zapisu.setEnabled(False)
            self.numer.setEnabled(False)
            self._komunikat(
                f"Zwrot zapisano {pokaz_date(w.zwrocono, True)}, przyjął: "
                f"{w.przyjal.nazwa if w.przyjal else '—'}. Ponowny zwrot nie jest możliwy.")
        else:
            self._sprawdz_numer()
            self.numer.setFocus()

    def _sprawdz_numer(self) -> None:
        w = self.wypozyczenie
        if w is None or w.zwrocono is not None or self._zajety:
            return
        zgodny = self.numer.text().strip().casefold() == w.egzemplarz.numer_inwentarzowy.casefold()
        wymaga_uwag = self.stan_techniczny.currentData() != "SPRAWNY"
        brak_uwag = wymaga_uwag and not self.uwagi.toPlainText().strip()
        self.przycisk_zapisu.setEnabled(zgodny and not brak_uwag)
        if not self.numer.text().strip():
            self._komunikat("Potwierdź numer inwentarzowy zwracanego egzemplarza.")
        elif not zgodny:
            self._komunikat("Numer inwentarzowy nie zgadza się z wydanym egzemplarzem.", blad=True)
        elif brak_uwag:
            self._komunikat("Opisz usterkę lub powód przeglądu w uwagach.", blad=True)
        else:
            self._komunikat("Numer zgodny. Można zapisać zwrot.")

    def _ustaw_zajety(self, zajety: bool, tekst: str = "") -> None:
        super()._ustaw_zajety(zajety, tekst)
        if hasattr(self, "numer"):
            self.numer.setReadOnly(zajety)
            self.stan_techniczny.setEnabled(not zajety)

    def _potwierdz(self) -> None:
        w = self.wypozyczenie
        if w is None:
            return
        uwagi = self._tekst_uwag()
        if uwagi is None:
            return
        stan = self.stan_techniczny.currentData()
        odpowiedz = QMessageBox.question(
            self, "Potwierdzenie zwrotu",
            f"Zapisać zwrot egzemplarza {w.egzemplarz.numer_inwentarzowy}\n"
            f"w stanie: {self.stan_techniczny.currentText().lower()}?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True, "Zapisywanie zwrotu na serwerze…")
        klucz = self.klucz_operacji
        self.wykonawca.uruchom(
            lambda: przyjmij_zwrot(self.klient, w.id, uwagi, stan, klucz),
            self._po_zwrocie, lambda b: self._blad_zapisu(b, self._zaladuj), wlasciciel=self)

    def _po_zwrocie(self, wynik: WynikOperacji) -> None:
        self._ustaw_zajety(False)
        self.zapisano = True
        self.wynik = wynik
        w = wynik.wypozyczenie
        tekst = (f"Przyjęto zwrot egzemplarza {w.egzemplarz.numer_inwentarzowy}.\n"
                 f"Czas zwrotu zapisany przez serwer: {pokaz_date(w.zwrocono, True)}\n"
                 f"Przyjął: {w.przyjal.nazwa if w.przyjal else '—'}\n"
                 f"Termin z rezerwacji: {pokaz_date(w.termin_zwrotu)}")
        if w.zwrocono and w.zwrocono > w.termin_zwrotu:
            tekst += "\nZwrot po terminie rezerwacji."
        if wynik.potwierdzono_odczytem:
            tekst += "\n\nOdpowiedź na zapis nie dotarła, ale zwrot potwierdzono odczytem stanu z serwera."
        QMessageBox.information(self, "Zapisano zwrot", tekst)
        self.accept()
