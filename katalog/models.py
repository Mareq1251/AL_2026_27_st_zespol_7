from django.conf import settings
from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import (
    DateTimeRangeField,
    RangeBoundary,
    RangeOperators,
)
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.utils import timezone


class Zasob(models.Model):
    class Typ(models.TextChoices):
        SALA = "SALA", "Sala"
        SPRZET = "SPRZET", "Sprzęt"

    nazwa = models.CharField(max_length=150)
    typ = models.CharField(max_length=10, choices=Typ.choices)
    lokalizacja = models.CharField(max_length=200)
    opis = models.TextField(blank=True)
    aktywny = models.BooleanField(default=True)

    class Meta:
        verbose_name = "zasób"
        verbose_name_plural = "zasoby"

    def __str__(self):
        return self.nazwa


class Rezerwacja(models.Model):
    class Status(models.TextChoices):
        OCZEKUJACA = "OCZEKUJACA", "Oczekująca"
        ZATWIERDZONA = "ZATWIERDZONA", "Zatwierdzona"
        ODRZUCONA = "ODRZUCONA", "Odrzucona"
        ANULOWANA = "ANULOWANA", "Anulowana"

    uzytkownik = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="rezerwacje",
        verbose_name="użytkownik",
    )
    zasob = models.ForeignKey(
        Zasob,
        on_delete=models.PROTECT,
        related_name="rezerwacje",
        verbose_name="zasób",
    )
    poczatek = models.DateTimeField("początek")
    koniec = models.DateTimeField("koniec")
    cel = models.TextField("cel wykorzystania", max_length=1000)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.OCZEKUJACA,
    )
    # Pola decyzji administratora zgodne z diagramem bazy (opcjonalne dopóki zgłoszenie czeka na rozpatrzenie).
    # Ważne: te pola wypełnia wyłącznie serwer w serwisie decyzji, nigdy bezpośrednio z formularza od użytkownika.
    decydent = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="rozpatrzone_rezerwacje",
        verbose_name="decydent",
    )
    data_decyzji = models.DateTimeField(
        "data decyzji",
        null=True,
        blank=True,
    )
    uzasadnienie_odrzucenia = models.TextField(
        "uzasadnienie odrzucenia",
        blank=True,
        default="",
    )
    utworzono = models.DateTimeField(auto_now_add=True)

    STATUSY_BLOKUJACE = (Status.OCZEKUJACA, Status.ZATWIERDZONA)

    class Meta:
        verbose_name = "rezerwacja"
        verbose_name_plural = "rezerwacje"
        ordering = ["-poczatek"]
        constraints = [
            models.CheckConstraint(
                condition=Q(poczatek__lt=F("koniec")),
                name="rezerwacja_poprawny_termin",
                violation_error_message=(
                    "Koniec rezerwacji musi być późniejszy od początku."
                ),
            ),
            models.CheckConstraint(
                condition=Q(
                    status__in=[
                        "OCZEKUJACA",
                        "ZATWIERDZONA",
                        "ODRZUCONA",
                        "ANULOWANA",
                    ]
                ),
                name="rezerwacja_poprawny_status",
            ),
            # Notatka na obronę: ExclusionConstraint korzysta z rozszerzenia btree_gist w PostgreSQL.
            # Domyślny RangeBoundary() to '[)', czyli początek włącznie, koniec wyłącznie - dzięki temu
            # rezerwacje sąsiadujące np. 10:00-11:00 i 11:00-12:00 są dozwolone, a statusy ODRZUCONA/ANULOWANA
            # wypadają z warunku condition i od razu zwalniają termin.
            ExclusionConstraint(
                name="rezerwacja_bez_kolizji",
                expressions=[
                    ("zasob", RangeOperators.EQUAL),
                    (
                        models.Func(
                            "poczatek",
                            "koniec",
                            RangeBoundary(),
                            function="TSTZRANGE",
                            output_field=DateTimeRangeField(),
                        ),
                        RangeOperators.OVERLAPS,
                    ),
                ],
                condition=Q(
                    status__in=["OCZEKUJACA", "ZATWIERDZONA"]
                ),
                violation_error_message=(
                    "Ten zasób jest już zarezerwowany w wybranym terminie."
                ),
            ),
            # Dodatkowe zabezpieczenie w bazie dla wymagania F10: status ODRZUCONA nie przejdzie z pustym uzasadnieniem.
            models.CheckConstraint(
                condition=~Q(status="ODRZUCONA") | ~Q(uzasadnienie_odrzucenia=""),
                name="rezerwacja_odrzucenie_wymaga_uzasadnienia",
                violation_error_message=(
                    "Odrzucenie rezerwacji wymaga podania uzasadnienia."
                ),
            ),
        ]

    @property
    def czy_blokuje_termin(self):
        return self.status in self.STATUSY_BLOKUJACE

    @property
    def czy_w_przyszlosci(self):
        return bool(self.poczatek and self.poczatek > timezone.now())

    def clean(self):
        super().clean()
        errors = {}

        if self.poczatek and self.koniec:
            if self.poczatek >= self.koniec:
                errors["koniec"] = (
                    "Koniec musi być późniejszy od początku."
                )

        if self._state.adding and self.poczatek:
            if self.poczatek < timezone.now():
                errors["poczatek"] = (
                    "Rezerwacja nie może rozpoczynać się w przeszłości."
                )

        # Uwaga: zasób musi być aktywny przy tworzeniu, edycji i zatwierdzaniu (statusy blokujące),
        # ale jeśli admin dezaktywował zasób później, to trzeba nadal pozwolić odrzucić lub anulować stare zgłoszenie.
        if (
            self.zasob_id
            and self.status in self.STATUSY_BLOKUJACE
            and not self.zasob.aktywny
        ):
            errors["zasob"] = "Wybrany zasób jest nieaktywny."

        if self.status == self.Status.ODRZUCONA:
            if not (self.uzasadnienie_odrzucenia or "").strip():
                errors["uzasadnienie_odrzucenia"] = (
                    "Odrzucenie rezerwacji wymaga podania uzasadnienia."
                )

        if errors:
            raise ValidationError(errors)

    def validate_constraints(self, exclude=None):
        # Notatka na obronę: w Django 5.2 ModelForm (np. formularz edycji, gdzie użytkownik nie edytuje ręcznie pola status)
        # dodaje 'status' do listy exclude, a wtedy walidator ExclusionConstraint nie widzi pola 'status' z warunku condition.
        # Usuwamy 'status' z exclude na czas walidacji ograniczeń, bo obiekt zawsze ma ustawiony aktualny status.
        if exclude and "status" in exclude:
            exclude = [pole for pole in exclude if pole != "status"]
        return super().validate_constraints(exclude=exclude)

    def __str__(self):
        return f"{self.zasob} — {self.poczatek:%d.%m.%Y %H:%M}"


class ZdarzenieHistorii(models.Model):
    """
    Model historii operacji zgodny z encją ZDARZENIE HISTORII na diagramie logicznym.
    Wszystkie klucze obce mają on_delete=PROTECT, żeby żadna kaskada nie skasowała śladu audytowego.
    """

    class RodzajOperacji(models.TextChoices):
        UTWORZENIE_REZERWACJI = "UTWORZENIE_REZERWACJI", "Utworzenie rezerwacji"
        EDYCJA_REZERWACJI = "EDYCJA_REZERWACJI", "Edycja rezerwacji"
        ANULOWANIE_REZERWACJI = "ANULOWANIE_REZERWACJI", "Anulowanie rezerwacji"
        ZATWIERDZENIE_REZERWACJI = "ZATWIERDZENIE_REZERWACJI", "Zatwierdzenie rezerwacji"
        ODRZUCENIE_REZERWACJI = "ODRZUCENIE_REZERWACJI", "Odrzucenie rezerwacji"
        # Typy przygotowane pod wspólną integrację z modułem wypożyczeń (Mateusz Perkowski):
        WYDANIE_SPRZETU = "WYDANIE_SPRZETU", "Wydanie sprzętu"
        ZWROT_SPRZETU = "ZWROT_SPRZETU", "Zwrot sprzętu"
        ZMIANA_ZASOBU = "ZMIANA_ZASOBU", "Zmiana zasobu"
        ZMIANA_KONTA = "ZMIANA_KONTA", "Operacja na koncie"

    rodzaj_operacji = models.CharField(
        "rodzaj operacji",
        max_length=40,
        choices=RodzajOperacji.choices,
    )
    czas = models.DateTimeField("czas", default=timezone.now)
    opis = models.TextField("opis")
    wykonawca = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="wykonane_zdarzenia_historii",
        verbose_name="wykonawca",
    )
    rezerwacja = models.ForeignKey(
        Rezerwacja,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="zdarzenia_historii",
        verbose_name="rezerwacja",
    )
    zasob = models.ForeignKey(
        Zasob,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="zdarzenia_historii",
        verbose_name="zasób",
    )
    dotyczy_uzytkownika = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="zdarzenia_dotyczace_konta",
        verbose_name="dotyczy użytkownika",
    )

    class Meta:
        verbose_name = "zdarzenie historii"
        verbose_name_plural = "zdarzenia historii"
        ordering = ["-czas", "-id"]
        constraints = [
            # Reguła z diagramu: nie może powstać zdarzenie historii bez wskazanego przedmiotu zmiany.
            models.CheckConstraint(
                condition=(
                    Q(rezerwacja__isnull=False)
                    | Q(zasob__isnull=False)
                    | Q(dotyczy_uzytkownika__isnull=False)
                ),
                name="historia_wymaga_obiektu",
                violation_error_message=(
                    "Zdarzenie historii musi wskazywać co najmniej jeden obiekt zmiany."
                ),
            ),
        ]

    def __str__(self):
        return f"{self.get_rodzaj_operacji_display()} ({self.czas:%d.%m.%Y %H:%M})"