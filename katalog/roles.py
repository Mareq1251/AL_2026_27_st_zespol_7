from django.contrib.auth.models import Group
from django.db import models


# Notatka na obronę: nie podmieniamy wbudowanego AUTH_USER_MODEL po migracji 0002 i nie tworzymy
# drugiej tabeli z kontami/hasłami. Role biznesowe trzymamy w standardowych grupach Django (auth_group).
# Dzięki temu ten sam mechanizm zadziała w widokach webowych, w Django Adminie oraz w REST API Mateusza D.
class Rola(models.TextChoices):
    STUDENT = "student", "Student"
    PRACOWNIK = "pracownik", "Pracownik"
    ADMINISTRATOR = "administrator", "Administrator"
    OBSLUGA = "obsluga", "Obsługa"


# Kolejność sprawdzania grup, gdyby ktoś w panelu admina przypisał użytkownikowi więcej niż jedną grupę.
PRIORYTET_ROL = (
    Rola.ADMINISTRATOR,
    Rola.OBSLUGA,
    Rola.PRACOWNIK,
    Rola.STUDENT,
)


def zapewnij_grupy_rol():
    """Tworzy brakujące grupy ról w bazie (bezpieczne do wielokrotnego wywołania)."""
    utworzone = {}
    for rola in Rola.values:
        grupa, _ = Group.objects.get_or_create(name=rola)
        utworzone[rola] = grupa
    return utworzone


def przypisz_domyslna_role(uzytkownik):
    """
    Przypisuje nowo zarejestrowanemu użytkownikowi wyłącznie domyślną rolę Studenta.
    Na wszelki wypadek zeruje też flagi techniczne, żeby nikt przy rejestracji
    nie mógł podnieść sobie uprawnień.
    """
    if uzytkownik.is_staff or uzytkownik.is_superuser:
        uzytkownik.is_staff = False
        uzytkownik.is_superuser = False
        uzytkownik.save(update_fields=["is_staff", "is_superuser"])

    grupa_student, _ = Group.objects.get_or_create(name=Rola.STUDENT)
    uzytkownik.groups.set([grupa_student])
    return Rola.STUDENT


def pobierz_role(uzytkownik):
    """
    Zwraca główną rolę biznesową użytkownika (kod z klasy Rola) albo None dla gościa / konta zablokowanego.
    Ważne do wyjaśnienia prowadzącemu: samo is_staff=True NIE daje roli administratora biznesowego!
    Rolę administratora ma osoba w grupie 'administrator' (lub konto superusera z createsuperuser).
    Stare konta utworzone przed dodaniem grup (np. student_demo) traktujemy domyślnie jako 'student'.
    """
    if not uzytkownik or not getattr(uzytkownik, "is_authenticated", False):
        return None
    if not getattr(uzytkownik, "is_active", False):
        return None

    if getattr(uzytkownik, "is_superuser", False):
        return Rola.ADMINISTRATOR

    nazwy_grup = set(uzytkownik.groups.values_list("name", flat=True))
    for kandydat in PRIORYTET_ROL:
        if kandydat in nazwy_grup:
            return kandydat

    return Rola.STUDENT


def pobierz_etykiete_roli(uzytkownik):
    """Zwraca czytelną polską nazwę roli do wyświetlenia w interfejsie (np. 'Administrator')."""
    kod = pobierz_role(uzytkownik)
    if kod is None:
        return "Gość"
    return Rola(kod).label


def czy_administrator(uzytkownik):
    """Sprawdza po stronie backendu, czy użytkownik może podejmować decyzje i widzieć panel admina webowego."""
    return pobierz_role(uzytkownik) == Rola.ADMINISTRATOR


def czy_obsluga(uzytkownik):
    """Sprawdza rolę obsługi technicznej (wydania i zwroty sprzętu)."""
    return pobierz_role(uzytkownik) == Rola.OBSLUGA


def czy_pracownik(uzytkownik):
    return pobierz_role(uzytkownik) == Rola.PRACOWNIK


def czy_student(uzytkownik):
    return pobierz_role(uzytkownik) == Rola.STUDENT
