from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework import serializers

from katalog.services import BladWalidacjiRezerwacji


class StrefowyDateTimeField(serializers.DateTimeField):
    """
    Pole DateTimeField wymagające jawnej informacji o strefie czasowej w formacie ISO 8601.
    Odrzuca daty naiwne, aby uniknąć niejednoznaczności przy zmianie czasu letniego i zimowego.
    """

    def to_internal_value(self, value):
        if isinstance(value, str):
            tekst = value.strip()
            sparsowana = parse_datetime(tekst)
            if sparsowana is None:
                self.fail("invalid", format="ISO 8601 ze strefą czasową")
            if timezone.is_naive(sparsowana):
                raise serializers.ValidationError(
                    "Data musi zawierać strefę czasową w formacie ISO 8601 "
                    "(np. 2026-12-15T10:00:00+01:00)."
                )
            return sparsowana
        wynik = super().to_internal_value(value)
        if wynik is not None and timezone.is_naive(wynik):
            raise serializers.ValidationError(
                "Data musi zawierać strefę czasową w formacie ISO 8601."
            )
        return wynik


def parsuj_date_iso_query(wartosc, nazwa_parametru):
    """Parsuje opcjonalny parametr query jako strefową datę ISO 8601 lub zgłasza BladWalidacjiRezerwacji."""
    if wartosc is None:
        return None
    tekst = str(wartosc).strip()
    if not tekst:
        return None
    sparsowana = parse_datetime(tekst)
    if sparsowana is None:
        raise BladWalidacjiRezerwacji(
            f"Parametr „{nazwa_parametru}” musi być datą w formacie ISO 8601 ze strefą czasową.",
            bledy_pol={
                nazwa_parametru: (
                    "Podaj poprawną datę ISO 8601 ze strefą czasową "
                    "(np. 2026-12-15T10:00:00+01:00)."
                )
            },
        )
    if timezone.is_naive(sparsowana):
        raise BladWalidacjiRezerwacji(
            f"Parametr „{nazwa_parametru}” musi zawierać strefę czasową.",
            bledy_pol={
                nazwa_parametru: (
                    "Data musi zawierać przesunięcie strefowe "
                    "(np. +01:00 lub Z)."
                )
            },
        )
    return sparsowana


def parsuj_bool_query(wartosc, domyslna=False):
    if wartosc is None or str(wartosc).strip() == "":
        return domyslna
    tekst = str(wartosc).strip().lower()
    if tekst in ("1", "true", "tak", "yes"):
        return True
    if tekst in ("0", "false", "nie", "no"):
        return False
    return None
