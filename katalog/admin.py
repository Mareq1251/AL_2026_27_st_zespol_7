from django.contrib import admin, messages
from django.utils import timezone

from .historia import zarejestruj_zdarzenie
from .models import Rezerwacja, Zasob, ZdarzenieHistorii


@admin.register(Zasob)
class ZasobAdmin(admin.ModelAdmin):
    """
    Konfiguracja zasobów w panelu Django Admin (F03).
    Notatka na obronę: reguła biznesowa nr 10 mówi, że dezaktywacja zasobu zachowuje historię,
    a administrator dostaje informację o przyszłych rezerwacjach wymagających rozstrzygnięcia.
    """

    list_display = ("nazwa", "typ", "lokalizacja", "aktywny")
    list_filter = ("typ", "aktywny", "lokalizacja")
    search_fields = ("nazwa", "lokalizacja", "opis")
    actions = ("dezaktywuj_wybrane_zasoby", "aktywuj_wybrane_zasoby")

    def save_model(self, request, obj, form, change):
        byl_aktywny = None
        if change and obj.pk:
            byl_aktywny = (
                Zasob.objects.filter(pk=obj.pk)
                .values_list("aktywny", flat=True)
                .first()
            )

        super().save_model(request, obj, form, change)

        if not change:
            zarejestruj_zdarzenie(
                rodzaj_operacji=ZdarzenieHistorii.RodzajOperacji.ZMIANA_ZASOBU,
                wykonawca=request.user,
                zasob=obj,
                opis=f"Dodano nowy zasób „{obj.nazwa}” ({obj.get_typ_display()}).",
            )
        elif byl_aktywny is True and not obj.aktywny:
            zarejestruj_zdarzenie(
                rodzaj_operacji=ZdarzenieHistorii.RodzajOperacji.ZMIANA_ZASOBU,
                wykonawca=request.user,
                zasob=obj,
                opis=f"Dezaktywowano zasób „{obj.nazwa}”.",
            )
            self._ostrzez_o_przyszlych_rezerwacjach(request, [obj])
        elif byl_aktywny is False and obj.aktywny:
            zarejestruj_zdarzenie(
                rodzaj_operacji=ZdarzenieHistorii.RodzajOperacji.ZMIANA_ZASOBU,
                wykonawca=request.user,
                zasob=obj,
                opis=f"Przywrócono aktywność zasobu „{obj.nazwa}”.",
            )

    @admin.action(description="Dezaktywuj wybrane zasoby (z kontrolą rezerwacji)")
    def dezaktywuj_wybrane_zasoby(self, request, queryset):
        zasoby_do_zmiany = list(queryset.filter(aktywny=True))
        for zasob in zasoby_do_zmiany:
            zasob.aktywny = False
            zasob.save(update_fields=["aktywny"])
            zarejestruj_zdarzenie(
                rodzaj_operacji=ZdarzenieHistorii.RodzajOperacji.ZMIANA_ZASOBU,
                wykonawca=request.user,
                zasob=zasob,
                opis=f"Dezaktywowano zasób „{zasob.nazwa}” z poziomu listy administratora.",
            )
        if zasoby_do_zmiany:
            self._ostrzez_o_przyszlych_rezerwacjach(request, zasoby_do_zmiany)

    @admin.action(description="Aktywuj wybrane zasoby")
    def aktywuj_wybrane_zasoby(self, request, queryset):
        for zasob in queryset.filter(aktywny=False):
            zasob.aktywny = True
            zasob.save(update_fields=["aktywny"])
            zarejestruj_zdarzenie(
                rodzaj_operacji=ZdarzenieHistorii.RodzajOperacji.ZMIANA_ZASOBU,
                wykonawca=request.user,
                zasob=zasob,
                opis=f"Aktywowano zasób „{zasob.nazwa}” z poziomu listy administratora.",
            )

    def _ostrzez_o_przyszlych_rezerwacjach(self, request, zasoby):
        przyszle = Rezerwacja.objects.filter(
            zasob__in=zasoby,
            status__in=Rezerwacja.STATUSY_BLOKUJACE,
            koniec__gt=timezone.now(),
        ).count()
        if przyszle:
            self.message_user(
                request,
                f"Uwaga: dezaktywowane zasoby mają {przyszle} przyszłych rezerwacji "
                f"(oczekujących lub zatwierdzonych) wymagających rozstrzygnięcia w panelu decyzji.",
                level=messages.WARNING,
            )


@admin.register(Rezerwacja)
class RezerwacjaAdmin(admin.ModelAdmin):
    """
    Podgląd rezerwacji w Django Admin.
    Pola statusu i decyzji są tylko do odczytu, aby nie dało się ominąć walidacji,
    zapisu decydenta/daty ani rejestracji zdarzenia w ZdarzenieHistorii (decyzje przez /decyzje/ lub API).
    """

    list_display = (
        "id",
        "zasob",
        "uzytkownik",
        "poczatek",
        "koniec",
        "status",
        "decydent",
        "data_decyzji",
    )
    list_filter = ("status", "zasob__typ", "zasob")
    search_fields = (
        "zasob__nazwa",
        "uzytkownik__username",
        "uzytkownik__email",
        "cel",
    )
    readonly_fields = (
        "utworzono",
        "status",
        "decydent",
        "data_decyzji",
        "uzasadnienie_odrzucenia",
    )


@admin.register(ZdarzenieHistorii)
class ZdarzenieHistoriiAdmin(admin.ModelAdmin):
    """Historia operacji jest w panelu tylko do odczytu, żeby zachować wiarygodność audytu."""

    list_display = (
        "czas",
        "rodzaj_operacji",
        "wykonawca",
        "rezerwacja",
        "zasob",
        "dotyczy_uzytkownika",
    )
    list_filter = ("rodzaj_operacji",)
    search_fields = ("opis", "wykonawca__username", "zasob__nazwa")
    readonly_fields = (
        "rodzaj_operacji",
        "czas",
        "opis",
        "wykonawca",
        "rezerwacja",
        "zasob",
        "dotyczy_uzytkownika",
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False