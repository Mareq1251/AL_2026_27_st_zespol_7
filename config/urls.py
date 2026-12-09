from django.contrib import admin
from django.contrib.auth.views import LoginView, LogoutView
from django.urls import include, path

from katalog.views import (
    anuluj_rezerwacje_widok,
    edytuj_rezerwacje_widok,
    lista_decyzji,
    lista_zasobow,
    moje_rezerwacje,
    nowa_rezerwacja,
    odrzuc_rezerwacje_widok,
    rejestracja,
    strona_glowna,
    szczegoly_decyzji,
    szczegoly_rezerwacji,
    szczegoly_zasobu,
    zatwierdz_rezerwacje_widok,
)

# Notatka na obronę: wszystkie dotychczasowe ścieżki (/admin/, /accounts/login/, /zasoby/,
# /zasoby/<id>/rezerwuj/, /moje-rezerwacje/) zachowują swoje dokładne adresy i nazwy URL,
# żeby nie zepsuć niczego z wcześniejszego etapu projektu.
urlpatterns = [
    path("", strona_glowna, name="strona_glowna"),
    path("admin/", admin.site.urls),
    path(
        "accounts/login/",
        LoginView.as_view(redirect_authenticated_user=True),
        name="login",
    ),
    # W Django 5 LogoutView przyjmuje wyłącznie żądania POST chronione CSRF.
    path("accounts/logout/", LogoutView.as_view(), name="logout"),
    path("accounts/rejestracja/", rejestracja, name="rejestracja"),
    path("zasoby/", lista_zasobow, name="lista_zasobow"),
    path(
        "zasoby/<int:zasob_id>/",
        szczegoly_zasobu,
        name="szczegoly_zasobu",
    ),
    path(
        "zasoby/<int:zasob_id>/rezerwuj/",
        nowa_rezerwacja,
        name="nowa_rezerwacja",
    ),
    path(
        "moje-rezerwacje/",
        moje_rezerwacje,
        name="moje_rezerwacje",
    ),
    path(
        "rezerwacje/<int:rezerwacja_id>/",
        szczegoly_rezerwacji,
        name="szczegoly_rezerwacji",
    ),
    path(
        "rezerwacje/<int:rezerwacja_id>/edytuj/",
        edytuj_rezerwacje_widok,
        name="edytuj_rezerwacje",
    ),
    path(
        "rezerwacje/<int:rezerwacja_id>/anuluj/",
        anuluj_rezerwacje_widok,
        name="anuluj_rezerwacje",
    ),
    path("decyzje/", lista_decyzji, name="lista_decyzji"),
    path(
        "decyzje/<int:rezerwacja_id>/",
        szczegoly_decyzji,
        name="szczegoly_decyzji",
    ),
    path(
        "decyzje/<int:rezerwacja_id>/zatwierdz/",
        zatwierdz_rezerwacje_widok,
        name="zatwierdz_rezerwacje",
    ),
    path(
        "decyzje/<int:rezerwacja_id>/odrzuc/",
        odrzuc_rezerwacje_widok,
        name="odrzuc_rezerwacje",
    ),
    path("api/v1/", include("api.urls")),
]