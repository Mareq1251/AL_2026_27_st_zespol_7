"""Zamiana błędów na komunikaty dla obsługi."""

from __future__ import annotations

from .api import bledy

KOMUNIKATY_KONFLIKTU = {
    "juz_wydano": "Ten sprzęt został już wydany na podstawie tej rezerwacji.",
    "REZERWACJA_WYDANA": "Ten sprzęt został już wydany na podstawie tej rezerwacji.",
    "juz_zwrocono": "Zwrot tego wypożyczenia został już zapisany.",
    "POWTORZONA_DECYZJA": "Ta operacja została już wcześniej zarejestrowana.",
    "rezerwacja_niezatwierdzona": "Rezerwacja nie jest zatwierdzona.",
    "NIEPOPRAWNY_STATUS": "Aktualny status rezerwacji nie pozwala na tę operację.",
    "egzemplarz_wypozyczony": "Egzemplarz ma otwarte wypożyczenie i nie został jeszcze zwrócony.",
    "poza_czasem_odbioru": "Wydanie jest możliwe tylko w dozwolonym czasie odbioru.",
    "REZERWACJA_ROZPOCZETA": "Termin rezerwacji nie pozwala na wykonanie tej operacji.",
    "zasob_nie_jest_sprzetem": "Rezerwacja dotyczy sali, a nie sprzętu.",
    "zasob_nieaktywny": "Zasób jest nieaktywny.",
    "stan_zmieniony": "Dane zostały zmienione przez inną osobę.",
    "KONFLIKT_STANU": "Stan danych na serwerze zmienił się.",
    "KOLIZJA_TERMINU": "Wybrany termin koliduje z inną rezerwacją.",
}


def opis_bledu(blad: BaseException) -> str:
    if isinstance(blad, bledy.Konflikt):
        znany = KOMUNIKATY_KONFLIKTU.get(blad.kod or "")
        tekst = blad.komunikat if blad.komunikat != bledy.Konflikt.domyslny_komunikat else ""
        tekst = tekst or znany or blad.komunikat
        return f"{tekst} Dane zostały odświeżone."
    if isinstance(blad, bledy.BladWalidacji):
        szczegoly = []
        for pole, opisy in blad.pola.items():
            if isinstance(opisy, list):
                opisy = " ".join(str(o) for o in opisy)
            szczegoly.append(f"{pole}: {opisy}")
        return blad.komunikat + ("\n" + "\n".join(szczegoly) if szczegoly else "")
    if isinstance(blad, bledy.BladApi):
        return blad.komunikat
    return f"Nieoczekiwany błąd programu: {blad.__class__.__name__}: {blad}"
