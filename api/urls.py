from django.urls import path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView
from rest_framework.permissions import AllowAny

from .auth_views import (
    LogowanieAPIView,
    ProfilMeAPIView,
    RejestracjaAPIView,
    WylogowanieAPIView,
)
from .obsluga_views import (
    HistoriaOperacjiListaAPIView,
    ObslugaRezerwacjeListaAPIView,
    WydanieSprzetuAPIView,
    WypozyczeniaListaAPIView,
    WypozyczenieSzczegolyAPIView,
    ZwrotSprzetuAPIView,
)
from .views import (
    DecyzjeListaAPIView,
    RezerwacjaAnulujAPIView,
    RezerwacjaHistoriaAPIView,
    RezerwacjaOdrzucAPIView,
    RezerwacjaSzczegolyAPIView,
    RezerwacjaZatwierdzAPIView,
    RezerwacjeListaAPIView,
    ZasobDostepnoscAPIView,
    ZasobSzczegolyAPIView,
    ZasobyListaAPIView,
)

app_name = "api"

urlpatterns = [
    # Uwierzytelnianie i profil (MD-02)
    path("auth/rejestracja/", RejestracjaAPIView.as_view(), name="auth_rejestracja"),
    path("auth/login/", LogowanieAPIView.as_view(), name="auth_login"),
    path("auth/logout/", WylogowanieAPIView.as_view(), name="auth_logout"),
    path("auth/me/", ProfilMeAPIView.as_view(), name="auth_me"),
    # Katalog zasobów i dostępność (MD-04, F03-F05)
    path("zasoby/", ZasobyListaAPIView.as_view(), name="zasoby_lista"),
    path(
        "zasoby/<int:zasob_id>/",
        ZasobSzczegolyAPIView.as_view(),
        name="zasob_szczegoly",
    ),
    path(
        "zasoby/<int:zasob_id>/dostepnosc/",
        ZasobDostepnoscAPIView.as_view(),
        name="zasob_dostepnosc",
    ),
    # Rezerwacje i decyzje (MD-04, MD-05, F06-F11)
    path("rezerwacje/", RezerwacjeListaAPIView.as_view(), name="rezerwacje_lista"),
    path(
        "rezerwacje/<int:rezerwacja_id>/",
        RezerwacjaSzczegolyAPIView.as_view(),
        name="rezerwacja_szczegoly",
    ),
    path(
        "rezerwacje/<int:rezerwacja_id>/anuluj/",
        RezerwacjaAnulujAPIView.as_view(),
        name="rezerwacja_anuluj",
    ),
    path(
        "rezerwacje/<int:rezerwacja_id>/historia/",
        RezerwacjaHistoriaAPIView.as_view(),
        name="rezerwacja_historia",
    ),
    path(
        "rezerwacje/<int:rezerwacja_id>/zatwierdz/",
        RezerwacjaZatwierdzAPIView.as_view(),
        name="rezerwacja_zatwierdz",
    ),
    path(
        "rezerwacje/<int:rezerwacja_id>/odrzuc/",
        RezerwacjaOdrzucAPIView.as_view(),
        name="rezerwacja_odrzuc",
    ),
    path("decyzje/", DecyzjeListaAPIView.as_view(), name="decyzje_lista"),
    # Obsługa, historia i adapter wypożyczeń (MD-06, F12-F14)
    path(
        "obsluga/rezerwacje/",
        ObslugaRezerwacjeListaAPIView.as_view(),
        name="obsluga_rezerwacje",
    ),
    path(
        "rezerwacje/<int:rezerwacja_id>/wydaj/",
        WydanieSprzetuAPIView.as_view(),
        name="rezerwacja_wydaj",
    ),
    path(
        "wypozyczenia/",
        WypozyczeniaListaAPIView.as_view(),
        name="wypozyczenia_lista",
    ),
    path(
        "wypozyczenia/<int:wypozyczenie_id>/",
        WypozyczenieSzczegolyAPIView.as_view(),
        name="wypozyczenie_szczegoly",
    ),
    path(
        "wypozyczenia/<int:wypozyczenie_id>/zwrot/",
        ZwrotSprzetuAPIView.as_view(),
        name="wypozyczenie_zwrot",
    ),
    path("historia/", HistoriaOperacjiListaAPIView.as_view(), name="historia_lista"),
    # Specyfikacja OpenAPI i Swagger UI (MD-08)
    path(
        "schema/",
        SpectacularAPIView.as_view(
            permission_classes=[AllowAny],
            authentication_classes=[],
        ),
        name="schema",
    ),
    path(
        "docs/",
        SpectacularSwaggerView.as_view(
            url_name="api:schema",
            permission_classes=[AllowAny],
            authentication_classes=[],
        ),
        name="docs",
    ),
]
