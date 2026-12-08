from .models import Rezerwacja
from .roles import Rola, pobierz_role


def nawigacja_unibook(request):
    """
    Dostarcza do szablonu bazowego informacje o roli użytkownika i liczbie zgłoszeń
    oczekujących na decyzję administratora.
    Uwaga: to jest tylko pomoc dla widoku menu - właściwa kontrola dostępu siedzi w widokach i serwisach!
    """
    uzytkownik = getattr(request, "user", None)
    kod_roli = pobierz_role(uzytkownik)
    admin_biznesowy = kod_roli == Rola.ADMINISTRATOR
    etykieta_roli = "Gość" if kod_roli is None else Rola(kod_roli).label
    oczekujace_liczba = 0

    if admin_biznesowy:
        oczekujace_liczba = Rezerwacja.objects.filter(
            status=Rezerwacja.Status.OCZEKUJACA
        ).count()

    return {
        "kod_roli_uzytkownika": kod_roli,
        "etykieta_roli_uzytkownika": etykieta_roli,
        "czy_admin_biznesowy": admin_biznesowy,
        "liczba_oczekujacych_decyzji": oczekujace_liczba,
    }
