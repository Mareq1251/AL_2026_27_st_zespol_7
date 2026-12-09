from rest_framework.permissions import BasePermission

from katalog.roles import czy_administrator, czy_obsluga

from .exceptions import KontoNieaktywneException


class CzyAktywnyZalogowany(BasePermission):
    """Wymaga zalogowanego i aktywnego konta Django."""

    message = "Wymagane jest zalogowane i aktywne konto użytkownika."

    def has_permission(self, request, view):
        user = getattr(request, "user", None)
        if not user or not getattr(user, "is_authenticated", False):
            return False
        if not getattr(user, "is_active", False):
            raise KontoNieaktywneException(
                "Konto użytkownika jest nieaktywne i zostało zablokowane."
            )
        return True


class CzyAdministratorAPI(CzyAktywnyZalogowany):
    """Wymaga roli biznesowej administratora z katalog/roles.py (samo is_staff nie wystarcza)."""

    message = "Ta operacja wymaga roli administratora."

    def has_permission(self, request, view):
        if not super().has_permission(request, view):
            return False
        return czy_administrator(request.user)


class CzyObslugaLubAdministratorAPI(CzyAktywnyZalogowany):
    """Wymaga roli obsługi lub administratora (wydania, zwroty, lista zatwierdzonego sprzętu)."""

    message = "Ta operacja wymaga roli obsługi lub administratora."

    def has_permission(self, request, view):
        if not super().has_permission(request, view):
            return False
        return czy_obsluga(request.user) or czy_administrator(request.user)
