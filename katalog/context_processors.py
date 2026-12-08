from .models import Rezerwacja
from .roles import czy_administrator, pobierz_etykiete_roli, pobierz_role


def nawigacja_unibook(request):
    """
    Dostarcza do szablonu bazowego informacje o roli użytkownika i liczbie zgłoszeń
    oczekujących na decyzję administratora.
    Uwaga: to jest tylko pomoc dla widoku menu - właściwa kontrola dostępu siedzi w widokach i serwisach!
    """
    uzytkownik = getattr(request, "user", None)
    admin_biznesowy = czy_administrator(uzytkownik)
    oczekujace_liczba = 0

    if admin_biznesowy:
        oczekujace_liczba = Rezerwacja.objects.filter(
            status=Rezerwacja.Status.OCZEKUJACA
        ).count()

    return {
        "kod_roli_uzytkownika": pobierz_role(uzytkownik),
        "etykieta_roli_uzytkownika": pobierz_etykiete_roli(uzytkownik),
        "czy_admin_biznesowy": admin_biznesowy,
        "liczba_oczekujacych_decyzji": oczekujace_liczba,
    }
