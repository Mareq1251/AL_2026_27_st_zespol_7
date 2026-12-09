from datetime import timedelta
from threading import Barrier, Thread
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connections
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from katalog.models import Rezerwacja, Zasob, ZdarzenieHistorii
from katalog.roles import Rola, zapewnij_grupy_rol
from katalog.services import BladPrzejsciowyBazy, utworz_rezerwacje, zatwierdz_rezerwacje

User = get_user_model()


def _utworz_uzytkownika(username, email, password, rola, *, is_staff=False, is_active=True):
    grupy = zapewnij_grupy_rol()
    uzytkownik = User.objects.create_user(
        username=username,
        email=email,
        password=password,
        first_name=username.capitalize(),
        last_name="Testowy",
        is_staff=is_staff,
        is_active=is_active,
    )
    if rola is not None:
        uzytkownik.groups.set([grupy[rola]])
    return uzytkownik


def _przyszly_termin(dni=2, godzina_start=10, dlugosc_godzin=2):
    start = timezone.localtime(timezone.now() + timedelta(days=dni)).replace(
        hour=godzina_start, minute=0, second=0, microsecond=0
    )
    koniec = start + timedelta(hours=dlugosc_godzin)
    return start, koniec


def _klient_z_tokenem(uzytkownik):
    token, _ = Token.objects.get_or_create(user=uzytkownik)
    klient = APIClient()
    klient.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")
    return klient


class BazowyTestAPI(TestCase):
    def setUp(self):
        self.haslo = "SilneHasloApi2026!"
        self.student = _utworz_uzytkownika(
            "student_api", "student_api@uczelnia.pl", self.haslo, Rola.STUDENT
        )
        self.student2 = _utworz_uzytkownika(
            "student2_api", "student2_api@uczelnia.pl", self.haslo, Rola.STUDENT
        )
        self.pracownik = _utworz_uzytkownika(
            "pracownik_api", "pracownik_api@uczelnia.pl", self.haslo, Rola.PRACOWNIK
        )
        self.obsluga = _utworz_uzytkownika(
            "obsluga_api", "obsluga_api@uczelnia.pl", self.haslo, Rola.OBSLUGA
        )
        self.admin = _utworz_uzytkownika(
            "admin_api",
            "admin_api@uczelnia.pl",
            self.haslo,
            Rola.ADMINISTRATOR,
            is_staff=True,
        )
        self.staff_bez_roli = _utworz_uzytkownika(
            "staff_bez_roli",
            "staff_bez_roli@uczelnia.pl",
            self.haslo,
            None,
            is_staff=True,
        )
        self.nieaktywny = _utworz_uzytkownika(
            "zablokowany_api",
            "zablokowany@uczelnia.pl",
            self.haslo,
            Rola.STUDENT,
            is_active=False,
        )

        self.sala = Zasob.objects.create(
            nazwa="Sala 101",
            typ=Zasob.Typ.SALA,
            lokalizacja="Budynek A",
            opis="Sala wykładowa z tablicą interaktywną",
            aktywny=True,
        )
        self.sprzet = Zasob.objects.create(
            nazwa="Projektor P01",
            typ=Zasob.Typ.SPRZET,
            lokalizacja="Magazyn A",
            opis="Projektor Full HD HDMI",
            aktywny=True,
        )
        self.nieaktywny_zasob = Zasob.objects.create(
            nazwa="Projektor P99",
            typ=Zasob.Typ.SPRZET,
            lokalizacja="Serwis",
            opis="W naprawie",
            aktywny=False,
        )

    def _sprawdz_format_bledu(self, response, expected_status, expected_kod=None):
        self.assertEqual(response.status_code, expected_status)
        dane = response.json()
        self.assertIn("kod", dane)
        self.assertIn("komunikat", dane)
        self.assertIn("bledy_pol", dane)
        self.assertIsInstance(dane["bledy_pol"], dict)
        if expected_kod is not None:
            self.assertEqual(dane["kod"], expected_kod)
        return dane


class UwierzytelnianieIRoleAPITests(BazowyTestAPI):
    def test_brak_logowania_zwraca_401_w_jednolitym_formacie(self):
        klient = APIClient()
        for url in (
            reverse("api:auth_me"),
            reverse("api:zasoby_lista"),
            reverse("api:rezerwacje_lista"),
            reverse("api:decyzje_lista"),
            reverse("api:obsluga_rezerwacje"),
            reverse("api:historia_lista"),
        ):
            odp = klient.get(url)
            self._sprawdz_format_bledu(odp, 401, "BRAK_UWIERZYTELNIENIA")

    def test_rejestracja_nadaje_studenta_i_blokuje_podniesienie_roli(self):
        klient = APIClient()
        proba_eskalacji = klient.post(
            reverse("api:auth_rejestracja"),
            {
                "username": "haker_api",
                "first_name": "Jan",
                "last_name": "Test",
                "email": "haker@uczelnia.pl",
                "password": "BezpieczneHaslo2026!",
                "password_confirm": "BezpieczneHaslo2026!",
                "rola": "administrator",
                "is_staff": True,
                "is_superuser": True,
            },
            format="json",
        )
        dane_bledu = self._sprawdz_format_bledu(proba_eskalacji, 400, "BLAD_WALIDACJI")
        self.assertIn("rola", dane_bledu["bledy_pol"])
        self.assertFalse(User.objects.filter(username="haker_api").exists())

        poprawna = klient.post(
            reverse("api:auth_rejestracja"),
            {
                "username": "nowy_student_api",
                "first_name": "Anna",
                "last_name": "Nowak",
                "email": "Anna.Nowak@uczelnia.pl",
                "password": "BezpieczneHaslo2026!",
                "password_confirm": "BezpieczneHaslo2026!",
            },
            format="json",
        )
        self.assertEqual(poprawna.status_code, 201)
        dane = poprawna.json()
        self.assertEqual(dane["rola"], Rola.STUDENT)
        self.assertEqual(dane["email"], "anna.nowak@uczelnia.pl")
        uzytkownik = User.objects.get(username="nowy_student_api")
        self.assertFalse(uzytkownik.is_staff)
        self.assertFalse(uzytkownik.is_superuser)
        self.assertTrue(
            ZdarzenieHistorii.objects.filter(
                dotyczy_uzytkownika=uzytkownik,
                rodzaj_operacji=ZdarzenieHistorii.RodzajOperacji.ZMIANA_KONTA,
            ).exists()
        )

    def test_logowanie_wylogowanie_uniewaznia_token_i_blokuje_nieaktywne_konto(self):
        klient = APIClient()
        zle_haslo = klient.post(
            reverse("api:auth_login"),
            {"username": self.student.username, "password": "ZleHaslo!"},
            format="json",
        )
        self._sprawdz_format_bledu(zle_haslo, 401, "NIEPOPRAWNE_DANE_LOGOWANIA")

        nieaktywne_logowanie = klient.post(
            reverse("api:auth_login"),
            {"username": self.nieaktywny.username, "password": self.haslo},
            format="json",
        )
        self._sprawdz_format_bledu(nieaktywne_logowanie, 403, "KONTO_NIEAKTYWNE")

        zaloguj = klient.post(
            reverse("api:auth_login"),
            {"username": self.student.username, "password": self.haslo},
            format="json",
        )
        self.assertEqual(zaloguj.status_code, 200)
        token_klucz = zaloguj.json()["token"]
        self.assertEqual(zaloguj.json()["uzytkownik"]["rola"], Rola.STUDENT)

        klient.credentials(HTTP_AUTHORIZATION=f"Token {token_klucz}")
        me = klient.get(reverse("api:auth_me"))
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.json()["username"], self.student.username)

        # Dezaktywacja konta natychmiast blokuje istniejący token.
        self.student.is_active = False
        self.student.save(update_fields=["is_active"])
        po_blokadzie = klient.get(reverse("api:auth_me"))
        self._sprawdz_format_bledu(po_blokadzie, 403, "KONTO_NIEAKTYWNE")

        # Po przywróceniu aktywności wylogowanie usuwa token z bazy.
        self.student.is_active = True
        self.student.save(update_fields=["is_active"])
        wyloguj = klient.post(reverse("api:auth_logout"))
        self.assertEqual(wyloguj.status_code, 204)
        self.assertFalse(Token.objects.filter(key=token_klucz).exists())

        po_wylogowaniu = klient.get(reverse("api:auth_me"))
        self._sprawdz_format_bledu(po_wylogowaniu, 401, "BRAK_UWIERZYTELNIENIA")

    def test_samo_is_staff_nie_nadaje_roli_administratora_w_api(self):
        klient = _klient_z_tokenem(self.staff_bez_roli)
        me = klient.get(reverse("api:auth_me"))
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.json()["rola"], Rola.STUDENT)

        decyzje = klient.get(reverse("api:decyzje_lista"))
        self._sprawdz_format_bledu(decyzje, 403, "BRAK_UPRAWNIEN")

        dodanie_zasobu = klient.post(
            reverse("api:zasoby_lista"),
            {
                "nazwa": "Sala 202",
                "typ": "SALA",
                "lokalizacja": "Budynek B",
            },
            format="json",
        )
        self._sprawdz_format_bledu(dodanie_zasobu, 403, "BRAK_UPRAWNIEN")

    def test_uwierzytelnianie_sesja_django_dziala_w_api(self):
        klient = APIClient()
        self.assertTrue(
            klient.login(username=self.student.username, password=self.haslo)
        )
        odp = klient.get(reverse("api:auth_me"))
        self.assertEqual(odp.status_code, 200)
        self.assertEqual(odp.json()["username"], self.student.username)


class KatalogIDostepnoscAPITests(BazowyTestAPI):
    def test_lista_zasobow_filtry_paginacja_i_ukrywanie_nieaktywnych(self):
        start, koniec = _przyszly_termin(dni=3, godzina_start=10, dlugosc_godzin=2)
        utworz_rezerwacje(
            uzytkownik=self.student,
            zasob=self.sprzet,
            poczatek=start,
            koniec=koniec,
            cel="Zajęty projektor",
        )

        klient_student = _klient_z_tokenem(self.student)
        odp = klient_student.get(
            reverse("api:zasoby_lista"),
            {"stan_aktywnosci": "wszystkie", "page_size": 10},
        )
        self.assertEqual(odp.status_code, 200)
        dane = odp.json()
        self.assertIn("count", dane)
        self.assertIn("results", dane)
        nazwy = [el["nazwa"] for el in dane["results"]]
        self.assertIn("Sala 101", nazwy)
        self.assertIn("Projektor P01", nazwy)
        self.assertNotIn("Projektor P99", nazwy)

        tylko_wolne = klient_student.get(
            reverse("api:zasoby_lista"),
            {
                "dostepny_od": start.isoformat(),
                "dostepny_do": koniec.isoformat(),
                "tylko_wolne": "true",
            },
        )
        self.assertEqual(tylko_wolne.status_code, 200)
        self.assertEqual(
            [el["nazwa"] for el in tylko_wolne.json()["results"]],
            ["Sala 101"],
        )

        # Administrator może podejrzeć zasoby nieaktywne.
        klient_admin = _klient_z_tokenem(self.admin)
        admin_odp = klient_admin.get(
            reverse("api:zasoby_lista"),
            {"stan_aktywnosci": "nieaktywne"},
        )
        self.assertEqual(admin_odp.status_code, 200)
        self.assertEqual(
            [el["nazwa"] for el in admin_odp.json()["results"]],
            ["Projektor P99"],
        )

    def test_szczegoly_zasobu_nie_wyciekaja_danych_osobowych_i_sprawdzanie_dostepnosci(self):
        start, koniec = _przyszly_termin(dni=3, godzina_start=10, dlugosc_godzin=1)
        utworz_rezerwacje(
            uzytkownik=self.student,
            zasob=self.sprzet,
            poczatek=start,
            koniec=koniec,
            cel="Poufny cel innego studenta",
        )

        klient2 = _klient_z_tokenem(self.student2)
        szczegoly = klient2.get(
            reverse("api:zasob_szczegoly", args=[self.sprzet.pk])
        )
        self.assertEqual(szczegoly.status_code, 200)
        przedzialy = szczegoly.json()["nadchodzace_zajete_przedzialy"]
        self.assertEqual(len(przedzialy), 1)
        self.assertNotIn("uzytkownik_username", przedzialy[0])
        self.assertNotIn("student_api", str(szczegoly.json()))

        # Sąsiadujący przedział [11:00, 12:00) jest dostępny.
        dost_ok = klient2.get(
            reverse("api:zasob_dostepnosc", args=[self.sprzet.pk]),
            {
                "od": koniec.isoformat(),
                "do": (koniec + timedelta(hours=1)).isoformat(),
            },
        )
        self.assertEqual(dost_ok.status_code, 200)
        self.assertTrue(dost_ok.json()["dostepny"])
        self.assertTrue(dost_ok.json()["charakter_orientacyjny"])

        # Data naiwna bez strefy czasowej jest odrzucana.
        dost_naiwna = klient2.get(
            reverse("api:zasob_dostepnosc", args=[self.sprzet.pk]),
            {
                "od": "2026-12-20T10:00:00",
                "do": "2026-12-20T11:00:00+01:00",
            },
        )
        self._sprawdz_format_bledu(dost_naiwna, 400, "BLAD_WALIDACJI")

    def test_zarzadzanie_zasobem_admin_f03_i_ostrzezenie_przy_dezaktywacji(self):
        start, koniec = _przyszly_termin(dni=4, godzina_start=12, dlugosc_godzin=2)
        utworz_rezerwacje(
            uzytkownik=self.student,
            zasob=self.sprzet,
            poczatek=start,
            koniec=koniec,
            cel="Zajęcia laboratoryjne",
        )

        klient_admin = _klient_z_tokenem(self.admin)
        dodany = klient_admin.post(
            reverse("api:zasoby_lista"),
            {
                "nazwa": "Laptop L01",
                "typ": "SPRZET",
                "lokalizacja": "Magazyn B",
                "opis": "Laptop prezentacyjny",
            },
            format="json",
        )
        self.assertEqual(dodany.status_code, 201)
        self.assertEqual(dodany.json()["nazwa"], "Laptop L01")

        dezaktywacja = klient_admin.patch(
            reverse("api:zasob_szczegoly", args=[self.sprzet.pk]),
            {"aktywny": False},
            format="json",
        )
        self.assertEqual(dezaktywacja.status_code, 200)
        dane = dezaktywacja.json()
        self.assertFalse(dane["aktywny"])
        self.assertIsNotNone(dane["ostrzezenie_przyszle_rezerwacje"])
        self.assertEqual(dane["ostrzezenie_przyszle_rezerwacje"]["liczba"], 1)
        self.assertTrue(
            ZdarzenieHistorii.objects.filter(
                zasob=self.sprzet,
                rodzaj_operacji=ZdarzenieHistorii.RodzajOperacji.ZMIANA_ZASOBU,
            ).exists()
        )


class RezerwacjeIDecyzjeAPITests(BazowyTestAPI):
    def test_tworzenie_odrzuca_niezaufane_pola_bledne_daty_i_kolizje(self):
        klient = _klient_z_tokenem(self.student)
        start, koniec = _przyszly_termin(dni=5, godzina_start=10, dlugosc_godzin=2)

        # Próba wskazania cudzego użytkownika lub statusu ZATWIERDZONA -> 400.
        podmiana = klient.post(
            reverse("api:rezerwacje_lista"),
            {
                "zasob_id": self.sprzet.pk,
                "poczatek": start.isoformat(),
                "koniec": koniec.isoformat(),
                "cel": "Próba ominięcia",
                "uzytkownik_id": self.student2.pk,
                "status": "ZATWIERDZONA",
            },
            format="json",
        )
        bledy = self._sprawdz_format_bledu(podmiana, 400, "BLAD_WALIDACJI")
        self.assertIn("status", bledy["bledy_pol"])
        self.assertIn("uzytkownik_id", bledy["bledy_pol"])

        # Data naiwna bez strefy -> 400.
        naiwna = klient.post(
            reverse("api:rezerwacje_lista"),
            {
                "zasob_id": self.sprzet.pk,
                "poczatek": "2026-12-20T10:00:00",
                "koniec": "2026-12-20T12:00:00+01:00",
                "cel": "Bez strefy",
            },
            format="json",
        )
        self._sprawdz_format_bledu(naiwna, 400, "BLAD_WALIDACJI")

        # Data w przeszłości -> 400.
        przeszla = klient.post(
            reverse("api:rezerwacje_lista"),
            {
                "zasob_id": self.sprzet.pk,
                "poczatek": (timezone.now() - timedelta(hours=2)).isoformat(),
                "koniec": (timezone.now() - timedelta(hours=1)).isoformat(),
                "cel": "W przeszłości",
            },
            format="json",
        )
        self._sprawdz_format_bledu(przeszla, 400, "BLAD_WALIDACJI")

        # Poprawne utworzenie.
        ok = klient.post(
            reverse("api:rezerwacje_lista"),
            {
                "zasob_id": self.sprzet.pk,
                "poczatek": start.isoformat(),
                "koniec": koniec.isoformat(),
                "cel": "Pokaz projektu",
            },
            format="json",
        )
        self.assertEqual(ok.status_code, 201)
        dane = ok.json()
        self.assertEqual(dane["status"], Rezerwacja.Status.OCZEKUJACA)
        self.assertEqual(dane["uzytkownik"]["id"], self.student.id)

        # Kolizja na tym samym zasobie -> 409 KOLIZJA_TERMINU.
        klient2 = _klient_z_tokenem(self.student2)
        kolizja = klient2.post(
            reverse("api:rezerwacje_lista"),
            {
                "zasob_id": self.sprzet.pk,
                "poczatek": (start + timedelta(minutes=30)).isoformat(),
                "koniec": (koniec + timedelta(minutes=30)).isoformat(),
                "cel": "Kolizyjny termin",
            },
            format="json",
        )
        self._sprawdz_format_bledu(kolizja, 409, "KOLIZJA_TERMINU")

        # Sąsiadujący przedział i inny zasób przechodzą.
        sasiednia = klient2.post(
            reverse("api:rezerwacje_lista"),
            {
                "zasob_id": self.sprzet.pk,
                "poczatek": koniec.isoformat(),
                "koniec": (koniec + timedelta(hours=1)).isoformat(),
                "cel": "Sąsiadujący przedział",
            },
            format="json",
        )
        self.assertEqual(sasiednia.status_code, 201)

        inny_zasob = klient2.post(
            reverse("api:rezerwacje_lista"),
            {
                "zasob_id": self.sala.pk,
                "poczatek": start.isoformat(),
                "koniec": koniec.isoformat(),
                "cel": "Równoległa sala",
            },
            format="json",
        )
        self.assertEqual(inny_zasob.status_code, 201)

    def test_ochrona_cudzego_id_list_edycji_rollbacku_i_anulowania(self):
        start1, koniec1 = _przyszly_termin(dni=6, godzina_start=10, dlugosc_godzin=2)
        start2, koniec2 = _przyszly_termin(dni=6, godzina_start=14, dlugosc_godzin=2)

        rez1 = utworz_rezerwacje(
            uzytkownik=self.student,
            zasob=self.sprzet,
            poczatek=start1,
            koniec=koniec1,
            cel="Rezerwacja studenta 1",
        )
        zatwierdz_rezerwacje(rezerwacja_id=rez1.pk, wykonawca=self.admin)

        rez2 = utworz_rezerwacje(
            uzytkownik=self.student2,
            zasob=self.sprzet,
            poczatek=start2,
            koniec=koniec2,
            cel="Rezerwacja studenta 2",
        )

        # Lista studenta 1 nie zawiera rezerwacji studenta 2.
        klient1 = _klient_z_tokenem(self.student)
        lista1 = klient1.get(reverse("api:rezerwacje_lista"))
        self.assertEqual(lista1.status_code, 200)
        self.assertEqual([r["id"] for r in lista1.json()["results"]], [rez1.pk])

        # Próba dostępu do cudzego ID (GET / PATCH / anuluj / historia) -> 403.
        self._sprawdz_format_bledu(
            klient1.get(reverse("api:rezerwacja_szczegoly", args=[rez2.pk])),
            403,
            "BRAK_UPRAWNIEN",
        )
        self._sprawdz_format_bledu(
            klient1.patch(
                reverse("api:rezerwacja_szczegoly", args=[rez2.pk]),
                {"cel": "Podmiana"},
                format="json",
            ),
            403,
            "BRAK_UPRAWNIEN",
        )
        self._sprawdz_format_bledu(
            klient1.post(reverse("api:rezerwacja_anuluj", args=[rez2.pk])),
            403,
            "BRAK_UPRAWNIEN",
        )
        self._sprawdz_format_bledu(
            klient1.get(reverse("api:rezerwacja_historia", args=[rez2.pk])),
            403,
            "BRAK_UPRAWNIEN",
        )

        # Próba zmiany statusu przez PATCH -> 400.
        self._sprawdz_format_bledu(
            klient1.patch(
                reverse("api:rezerwacja_szczegoly", args=[rez1.pk]),
                {"status": "ANULOWANA"},
                format="json",
            ),
            400,
            "BLAD_WALIDACJI",
        )

        # Nieudana edycja z kolizją zachowuje pierwotny termin i status ZATWIERDZONA (rollback).
        kolizja_edycji = klient1.patch(
            reverse("api:rezerwacja_szczegoly", args=[rez1.pk]),
            {
                "poczatek": start2.isoformat(),
                "koniec": koniec2.isoformat(),
            },
            format="json",
        )
        self._sprawdz_format_bledu(kolizja_edycji, 409, "KOLIZJA_TERMINU")
        rez1.refresh_from_db()
        self.assertEqual(rez1.status, Rezerwacja.Status.ZATWIERDZONA)
        self.assertEqual(rez1.poczatek, start1)

        # Poprawna edycja terminu zatwierdzonej rezerwacji cofa status na OCZEKUJACA.
        nowy_start = start1 + timedelta(days=1)
        nowy_koniec = koniec1 + timedelta(days=1)
        edycja_ok = klient1.patch(
            reverse("api:rezerwacja_szczegoly", args=[rez1.pk]),
            {
                "poczatek": nowy_start.isoformat(),
                "koniec": nowy_koniec.isoformat(),
            },
            format="json",
        )
        self.assertEqual(edycja_ok.status_code, 200)
        self.assertTrue(edycja_ok.json()["wymaga_ponownego_zatwierdzenia"])
        self.assertEqual(edycja_ok.json()["status"], Rezerwacja.Status.OCZEKUJACA)

        # Anulowanie i powtórzone anulowanie.
        anuluj = klient1.post(reverse("api:rezerwacja_anuluj", args=[rez1.pk]))
        self.assertEqual(anuluj.status_code, 200)
        self.assertEqual(anuluj.json()["status"], Rezerwacja.Status.ANULOWANA)

        ponowne_anulowanie = klient1.post(
            reverse("api:rezerwacja_anuluj", args=[rez1.pk])
        )
        self._sprawdz_format_bledu(ponowne_anulowanie, 409, "POWTORZONA_DECYZJA")

    def test_decyzje_administratora_odmowa_rol_uzasadnienie_i_powtorzenie(self):
        start, koniec = _przyszly_termin(dni=7, godzina_start=9, dlugosc_godzin=2)
        rez = utworz_rezerwacje(
            uzytkownik=self.student,
            zasob=self.sprzet,
            poczatek=start,
            koniec=koniec,
            cel="Obrona projektu",
        )

        # Student i obsługa nie mogą podejmować decyzji.
        for uzytkownik in (self.student, self.obsluga):
            kl = _klient_z_tokenem(uzytkownik)
            self._sprawdz_format_bledu(
                kl.post(reverse("api:rezerwacja_zatwierdz", args=[rez.pk])),
                403,
                "BRAK_UPRAWNIEN",
            )
            self._sprawdz_format_bledu(
                kl.post(
                    reverse("api:rezerwacja_odrzuc", args=[rez.pk]),
                    {"uzasadnienie": "Nie wolno"},
                    format="json",
                ),
                403,
                "BRAK_UPRAWNIEN",
            )

        klient_admin = _klient_z_tokenem(self.admin)

        # Puste uzasadnienie odrzucenia -> 400.
        puste = klient_admin.post(
            reverse("api:rezerwacja_odrzuc", args=[rez.pk]),
            {"uzasadnienie": "   "},
            format="json",
        )
        self._sprawdz_format_bledu(puste, 400, "BLAD_WALIDACJI")

        # Zatwierdzenie + powtórne zatwierdzenie bez duplikatu historii.
        zatwierdz = klient_admin.post(
            reverse("api:rezerwacja_zatwierdz", args=[rez.pk])
        )
        self.assertEqual(zatwierdz.status_code, 200)
        self.assertEqual(zatwierdz.json()["status"], Rezerwacja.Status.ZATWIERDZONA)
        self.assertEqual(zatwierdz.json()["decydent"]["id"], self.admin.id)
        self.assertIsNotNone(zatwierdz.json()["data_decyzji"])

        powtorne = klient_admin.post(
            reverse("api:rezerwacja_zatwierdz", args=[rez.pk])
        )
        self._sprawdz_format_bledu(powtorne, 409, "POWTORZONA_DECYZJA")
        self.assertEqual(
            ZdarzenieHistorii.objects.filter(
                rezerwacja=rez,
                rodzaj_operacji=ZdarzenieHistorii.RodzajOperacji.ZATWIERDZENIE_REZERWACJI,
            ).count(),
            1,
        )

        # Odrzucenie zwalnia termin w bazie.
        start2, koniec2 = _przyszly_termin(dni=8, godzina_start=9, dlugosc_godzin=2)
        rez_do_odrzucenia = utworz_rezerwacje(
            uzytkownik=self.student,
            zasob=self.sala,
            poczatek=start2,
            koniec=koniec2,
            cel="Spotkanie",
        )
        odrzuc = klient_admin.post(
            reverse("api:rezerwacja_odrzuc", args=[rez_do_odrzucenia.pk]),
            {"uzasadnienie": "Sala zajęta na remont"},
            format="json",
        )
        self.assertEqual(odrzuc.status_code, 200)
        self.assertEqual(odrzuc.json()["status"], Rezerwacja.Status.ODRZUCONA)

        klient2 = _klient_z_tokenem(self.student2)
        ponowna_w_terminie = klient2.post(
            reverse("api:rezerwacje_lista"),
            {
                "zasob_id": self.sala.pk,
                "poczatek": start2.isoformat(),
                "koniec": koniec2.isoformat(),
                "cel": "Nowa rezerwacja po zwolnieniu terminu",
            },
            format="json",
        )
        self.assertEqual(ponowna_w_terminie.status_code, 201)


class ObslugaHistoriaAdapterIBledyAPITests(BazowyTestAPI):
    def test_obsluga_widzi_tylko_zatwierdzony_sprzet_a_historia_filtruje_role(self):
        start, koniec = _przyszly_termin(dni=9, godzina_start=11, dlugosc_godzin=2)
        rez_sprzet_ok = utworz_rezerwacje(
            uzytkownik=self.student,
            zasob=self.sprzet,
            poczatek=start,
            koniec=koniec,
            cel="Projektor zatwierdzony",
        )
        zatwierdz_rezerwacje(rezerwacja_id=rez_sprzet_ok.pk, wykonawca=self.admin)

        rez_sprzet_oczek = utworz_rezerwacje(
            uzytkownik=self.student2,
            zasob=self.sprzet,
            poczatek=start + timedelta(days=1),
            koniec=koniec + timedelta(days=1),
            cel="Projektor oczekujący",
        )
        rez_sala_ok = utworz_rezerwacje(
            uzytkownik=self.student2,
            zasob=self.sala,
            poczatek=start,
            koniec=koniec,
            cel="Sala zatwierdzona",
        )
        zatwierdz_rezerwacje(rezerwacja_id=rez_sala_ok.pk, wykonawca=self.admin)

        # Student i pracownik nie mają dostępu do widoku obsługi.
        for rola_user in (self.student, self.pracownik):
            self._sprawdz_format_bledu(
                _klient_z_tokenem(rola_user).get(reverse("api:obsluga_rezerwacje")),
                403,
                "BRAK_UPRAWNIEN",
            )

        # Obsługa widzi wyłącznie zatwierdzony sprzęt (bez sal i bez oczekujących).
        klient_obsluga = _klient_z_tokenem(self.obsluga)
        lista_obslugi = klient_obsluga.get(reverse("api:obsluga_rezerwacje"))
        self.assertEqual(lista_obslugi.status_code, 200)
        ids = [r["id"] for r in lista_obslugi.json()["results"]]
        self.assertEqual(ids, [rez_sprzet_ok.pk])

        # Historia: student 1 widzi wyłącznie zdarzenia dotyczące swojej rezerwacji.
        historia_s1 = _klient_z_tokenem(self.student).get(
            reverse("api:historia_lista")
        )
        self.assertEqual(historia_s1.status_code, 200)
        rezerwacje_w_historii_s1 = {
            z["rezerwacja_id"] for z in historia_s1.json()["results"]
        }
        self.assertEqual(rezerwacje_w_historii_s1, {rez_sprzet_ok.pk})

        # Obsługa widzi w historii wyłącznie zdarzenia sprzętu (bez sali).
        historia_obslugi = klient_obsluga.get(reverse("api:historia_lista"))
        self.assertEqual(historia_obslugi.status_code, 200)
        zasoby_w_historii_obslugi = {
            z["zasob_id"] for z in historia_obslugi.json()["results"]
        }
        self.assertIn(self.sprzet.pk, zasoby_w_historii_obslugi)
        self.assertNotIn(self.sala.pk, zasoby_w_historii_obslugi)

        # Adapter wydań i zwrotów: kontrola ról, sali, statusu oraz 501 przed scaleniem MP.
        self._sprawdz_format_bledu(
            _klient_z_tokenem(self.student).post(
                reverse("api:rezerwacja_wydaj", args=[rez_sprzet_ok.pk]),
                {"uwagi_wydania": "Próba studenta"},
                format="json",
            ),
            403,
            "BRAK_UPRAWNIEN",
        )
        self._sprawdz_format_bledu(
            klient_obsluga.post(
                reverse("api:rezerwacja_wydaj", args=[rez_sala_ok.pk]),
                {},
                format="json",
            ),
            400,
            "BLAD_WALIDACJI",
        )
        self._sprawdz_format_bledu(
            klient_obsluga.post(
                reverse("api:rezerwacja_wydaj", args=[rez_sprzet_oczek.pk]),
                {},
                format="json",
            ),
            409,
            "NIEPOPRAWNY_STATUS",
        )
        self._sprawdz_format_bledu(
            klient_obsluga.post(
                reverse("api:rezerwacja_wydaj", args=[rez_sprzet_ok.pk]),
                {"uwagi_wydania": "Sprawny"},
                format="json",
            ),
            501,
            "MODUL_WYPOZYCZEN_NIEDOSTEPNY",
        )
        self._sprawdz_format_bledu(
            klient_obsluga.get(reverse("api:wypozyczenia_lista")),
            501,
            "MODUL_WYPOZYCZEN_NIEDOSTEPNY",
        )
        self._sprawdz_format_bledu(
            _klient_z_tokenem(self.student).post(
                reverse("api:wypozyczenie_zwrot", args=[1]),
                {},
                format="json",
            ),
            403,
            "BRAK_UPRAWNIEN",
        )
        self._sprawdz_format_bledu(
            klient_obsluga.post(
                reverse("api:wypozyczenie_zwrot", args=[1]),
                {"uwagi_zwrotu": "Bez uszkodzeń"},
                format="json",
            ),
            501,
            "MODUL_WYPOZYCZEN_NIEDOSTEPNY",
        )

    def test_deadlock_503_i_ukrywanie_tracebacku_przy_500_oraz_openapi(self):
        klient = _klient_z_tokenem(self.student)
        start, koniec = _przyszly_termin(dni=10, godzina_start=10, dlugosc_godzin=1)

        with patch(
            "api.views.utworz_rezerwacje",
            side_effect=BladPrzejsciowyBazy("Wyczerpano ponowienia po 40P01."),
        ):
            odp_503 = klient.post(
                reverse("api:rezerwacje_lista"),
                {
                    "zasob_id": self.sprzet.pk,
                    "poczatek": start.isoformat(),
                    "koniec": koniec.isoformat(),
                    "cel": "Test 40P01",
                },
                format="json",
            )
        self._sprawdz_format_bledu(odp_503, 503, "BLAD_WSPOLBIEZNOSCI")

        with patch(
            "api.views.filtruj_zasoby",
            side_effect=RuntimeError("SELECT * FROM tajna_tabela; SECRET=123"),
        ):
            odp_500 = klient.get(reverse("api:zasoby_lista"))
        dane_500 = self._sprawdz_format_bledu(odp_500, 500, "BLAD_WEWNETRZNY")
        self.assertNotIn("SELECT", dane_500["komunikat"])
        self.assertNotIn("SECRET", str(dane_500))
        self.assertNotIn("Traceback", str(dane_500))

        # Schemat OpenAPI i Swagger UI są dostępne.
        anon = APIClient()
        self.assertEqual(anon.get(reverse("api:schema")).status_code, 200)
        self.assertEqual(anon.get(reverse("api:docs")).status_code, 200)

    def test_pelny_scenariusz_dwoch_klientow_web_i_api(self):
        """
        Student rezerwuje sprzęt w aplikacji webowej (/zasoby/<id>/rezerwuj/),
        administrator zatwierdza zgłoszenie przez API, a obsługa pobiera je
        przez endpoint desktopowy /api/v1/obsluga/rezerwacje/.
        """
        start, koniec = _przyszly_termin(dni=11, godzina_start=13, dlugosc_godzin=2)

        # 1. Klient webowy (sesja Django + formularz HTML).
        self.client.login(username=self.student.username, password=self.haslo)
        odp_web = self.client.post(
            reverse("nowa_rezerwacja", args=[self.sprzet.pk]),
            {
                "poczatek": timezone.localtime(start).strftime("%Y-%m-%dT%H:%M"),
                "koniec": timezone.localtime(koniec).strftime("%Y-%m-%dT%H:%M"),
                "cel": "Rezerwacja z webu dla pokazu integracji",
            },
        )
        self.assertEqual(odp_web.status_code, 302)
        rezerwacja = Rezerwacja.objects.get(
            uzytkownik=self.student, zasob=self.sprzet
        )

        # 2. Administrator zatwierdza przez REST API.
        klient_admin = _klient_z_tokenem(self.admin)
        zatw = klient_admin.post(
            reverse("api:rezerwacja_zatwierdz", args=[rezerwacja.pk])
        )
        self.assertEqual(zatw.status_code, 200)

        # 3. Obsługa (desktop) pobiera zatwierdzoną rezerwację sprzętu przez REST API.
        klient_obsluga = _klient_z_tokenem(self.obsluga)
        lista_desktop = klient_obsluga.get(reverse("api:obsluga_rezerwacje"))
        self.assertEqual(lista_desktop.status_code, 200)
        wyniki = lista_desktop.json()["results"]
        self.assertEqual(len(wyniki), 1)
        self.assertEqual(wyniki[0]["id"], rezerwacja.pk)
        self.assertEqual(wyniki[0]["zasob"]["nazwa"], "Projektor P01")

        # 4. Web nadal widzi zaktualizowany status na /moje-rezerwacje/.
        moje_web = self.client.get(reverse("moje_rezerwacje"))
        self.assertEqual(moje_web.status_code, 200)
        self.assertContains(moje_web, "Zatwierdzona")

    def test_poprawki_coderabbit_daty_kalendarzowe_wylogowanie_filtry_i_naglowki(self):
        # 1. Nieprawidłowa data kalendarzowa (2026-02-30) -> 400 zamiast 500 (body i query).
        klient = _klient_z_tokenem(self.student)
        zla_data_body = klient.post(
            reverse("api:rezerwacje_lista"),
            {
                "zasob_id": self.sprzet.pk,
                "poczatek": "2026-02-30T10:00:00+01:00",
                "koniec": "2026-02-30T11:00:00+01:00",
                "cel": "Nieistniejąca data",
            },
            format="json",
        )
        self._sprawdz_format_bledu(zla_data_body, 400, "BLAD_WALIDACJI")

        zla_data_query = klient.get(
            reverse("api:zasoby_lista"),
            {
                "dostepny_od": "2026-02-30T10:00:00+01:00",
                "dostepny_do": "2026-03-01T11:00:00+01:00",
            },
        )
        self._sprawdz_format_bledu(zla_data_query, 400, "BLAD_WALIDACJI")

        # 2. Wylogowanie tokenem nie zamyka aktywnej sesji przeglądarki.
        klient_mieszany = APIClient()
        self.assertTrue(
            klient_mieszany.login(username=self.student.username, password=self.haslo)
        )
        token, _ = Token.objects.get_or_create(user=self.student)
        klient_mieszany.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")
        self.assertEqual(
            klient_mieszany.post(reverse("api:auth_logout")).status_code, 204
        )
        self.assertFalse(Token.objects.filter(pk=token.pk).exists())
        klient_mieszany.credentials()
        me_po_wylogowaniu_tokenem = klient_mieszany.get(reverse("api:auth_me"))
        self.assertEqual(me_po_wylogowaniu_tokenem.status_code, 200)
        self.assertEqual(
            me_po_wylogowaniu_tokenem.headers.get("Cache-Control"), "no-store"
        )

        # 3. Normalizacja username NFKC (ﬁ -> fi) oraz max_length=254 emaila.
        anon = APIClient()
        rejestracja_ok = anon.post(
            reverse("api:auth_rejestracja"),
            {
                "username": "filip_nfkc",
                "first_name": "Filip",
                "last_name": "Test",
                "email": "filip@uczelnia.pl",
                "password": "BezpieczneHaslo2026!",
                "password_confirm": "BezpieczneHaslo2026!",
            },
            format="json",
        )
        self.assertEqual(rejestracja_ok.status_code, 201)
        duplikat_nfkc = anon.post(
            reverse("api:auth_rejestracja"),
            {
                "username": "\ufb01lip_nfkc",
                "first_name": "Filip",
                "last_name": "Drugi",
                "email": "filip2@uczelnia.pl",
                "password": "BezpieczneHaslo2026!",
                "password_confirm": "BezpieczneHaslo2026!",
            },
            format="json",
        )
        self._sprawdz_format_bledu(duplikat_nfkc, 400, "BLAD_WALIDACJI")
        logowanie_nfkc = anon.post(
            reverse("api:auth_login"),
            {"username": "\ufb01lip_nfkc", "password": "BezpieczneHaslo2026!"},
            format="json",
        )
        self.assertEqual(logowanie_nfkc.status_code, 200)
        self.assertEqual(logowanie_nfkc.headers.get("Cache-Control"), "no-store")

        za_dlugi_email = anon.post(
            reverse("api:auth_rejestracja"),
            {
                "username": "dlugi_mail",
                "first_name": "Jan",
                "last_name": "Test",
                "email": f"{'a' * 245}@uczelnia.pl",
                "password": "BezpieczneHaslo2026!",
                "password_confirm": "BezpieczneHaslo2026!",
            },
            format="json",
        )
        self._sprawdz_format_bledu(za_dlugi_email, 400, "BLAD_WALIDACJI")

        # 4. tylko_wolne=true wymaga przedziału oraz filtry ID odrzucają znak '²' i 0.
        klient_admin = _klient_z_tokenem(self.admin)
        self._sprawdz_format_bledu(
            klient_admin.get(reverse("api:zasoby_lista"), {"tylko_wolne": "true"}),
            400,
            "BLAD_WALIDACJI",
        )
        self._sprawdz_format_bledu(
            klient_admin.get(reverse("api:rezerwacje_lista"), {"zasob_id": "²"}),
            400,
            "BLAD_WALIDACJI",
        )
        self._sprawdz_format_bledu(
            klient_admin.get(reverse("api:rezerwacje_lista"), {"uzytkownik_id": "0"}),
            400,
            "BLAD_WALIDACJI",
        )
        self._sprawdz_format_bledu(
            klient_admin.get(reverse("api:wypozyczenia_lista"), {"zasob_id": "²"}),
            400,
            "BLAD_WALIDACJI",
        )

        # 5. Decyzje z tylko_nieaktywne_zasoby=true uwzględniają jawny filtr status.
        start, koniec = _przyszly_termin(dni=13, godzina_start=10, dlugosc_godzin=2)
        rez_oczek = utworz_rezerwacje(
            uzytkownik=self.student,
            zasob=self.sprzet,
            poczatek=start,
            koniec=koniec,
            cel="Oczekująca przed dezaktywacją",
        )
        rez_zatw = utworz_rezerwacje(
            uzytkownik=self.student2,
            zasob=self.sprzet,
            poczatek=start + timedelta(hours=3),
            koniec=koniec + timedelta(hours=3),
            cel="Zatwierdzona przed dezaktywacją",
        )
        zatwierdz_rezerwacje(rezerwacja_id=rez_zatw.pk, wykonawca=self.admin)
        self.sprzet.aktywny = False
        self.sprzet.save(update_fields=["aktywny"])

        tylko_zatw = klient_admin.get(
            reverse("api:decyzje_lista"),
            {"tylko_nieaktywne_zasoby": "true", "status": "ZATWIERDZONA"},
        )
        self.assertEqual(tylko_zatw.status_code, 200)
        wyniki_ids = [r["id"] for r in tylko_zatw.json()["results"]]
        self.assertEqual(wyniki_ids, [rez_zatw.pk])
        self.assertNotIn(rez_oczek.pk, wyniki_ids)

        # 6. Pola uprzywilejowane w zapisie rezerwacji (rola, is_staff) są odrzucane.
        self.sprzet.aktywny = True
        self.sprzet.save(update_fields=["aktywny"])
        klient_s1 = _klient_z_tokenem(self.student)
        odp_uprz = klient_s1.post(
            reverse("api:rezerwacje_lista"),
            {
                "zasob_id": self.sprzet.pk,
                "poczatek": (start + timedelta(days=1)).isoformat(),
                "koniec": (koniec + timedelta(days=1)).isoformat(),
                "cel": "Test pól uprzywilejowanych",
                "rola": "administrator",
                "is_staff": True,
            },
            format="json",
        )
        bledy_uprz = self._sprawdz_format_bledu(odp_uprz, 400, "BLAD_WALIDACJI")
        self.assertIn("rola", bledy_uprz["bledy_pol"])
        self.assertIn("is_staff", bledy_uprz["bledy_pol"])


class WspolbieznoscAPIPostgresTests(TransactionTestCase):
    def setUp(self):
        self.haslo = "SilneHasloApi2026!"
        self.student1 = _utworz_uzytkownika(
            "wspol1", "wspol1@uczelnia.pl", self.haslo, Rola.STUDENT
        )
        self.student2 = _utworz_uzytkownika(
            "wspol2", "wspol2@uczelnia.pl", self.haslo, Rola.STUDENT
        )
        self.sprzet = Zasob.objects.create(
            nazwa="Projektor P01",
            typ=Zasob.Typ.SPRZET,
            lokalizacja="Magazyn A",
            aktywny=True,
        )

    def test_dwie_rownoczesne_rezerwacje_przez_api_na_postgres(self):
        start, koniec = _przyszly_termin(dni=12, godzina_start=10, dlugosc_godzin=2)
        token1, _ = Token.objects.get_or_create(user=self.student1)
        token2, _ = Token.objects.get_or_create(user=self.student2)
        bariera = Barrier(2)
        statusy = []
        kody = []

        def _wyslij(token_klucz):
            connections.close_all()
            try:
                klient = APIClient()
                klient.credentials(HTTP_AUTHORIZATION=f"Token {token_klucz}")
                bariera.wait(timeout=5)
                odp = klient.post(
                    reverse("api:rezerwacje_lista"),
                    {
                        "zasob_id": self.sprzet.pk,
                        "poczatek": start.isoformat(),
                        "koniec": koniec.isoformat(),
                        "cel": "Równoczesna rezerwacja API",
                    },
                    format="json",
                )
                statusy.append(odp.status_code)
                if odp.status_code != 201:
                    kody.append(odp.json().get("kod"))
            finally:
                connections.close_all()

        watki = [
            Thread(target=_wyslij, args=(token1.key,)),
            Thread(target=_wyslij, args=(token2.key,)),
        ]
        for w in watki:
            w.start()
        for w in watki:
            w.join(timeout=15)

        self.assertEqual(sorted(statusy), [201, 409])
        self.assertEqual(kody, ["KOLIZJA_TERMINU"])
        self.assertEqual(Rezerwacja.objects.filter(zasob=self.sprzet).count(), 1)
        self.assertEqual(
            ZdarzenieHistorii.objects.filter(
                zasob=self.sprzet,
                rodzaj_operacji=ZdarzenieHistorii.RodzajOperacji.UTWORZENIE_REZERWACJI,
            ).count(),
            1,
        )

    def test_dwa_rownoczesne_czesciowe_patch_nie_nadpisuja_sie_nawzajem(self):
        start, koniec = _przyszly_termin(dni=14, godzina_start=10, dlugosc_godzin=2)
        nowy_start = start + timedelta(hours=3)
        nowy_koniec = koniec + timedelta(hours=3)
        rezerwacja = utworz_rezerwacje(
            uzytkownik=self.student1,
            zasob=self.sprzet,
            poczatek=start,
            koniec=koniec,
            cel="Cel początkowy",
        )
        token1, _ = Token.objects.get_or_create(user=self.student1)
        bariera = Barrier(2)
        statusy = []

        def _patchuj(payload):
            connections.close_all()
            try:
                klient = APIClient()
                klient.credentials(HTTP_AUTHORIZATION=f"Token {token1.key}")
                bariera.wait(timeout=5)
                odp = klient.patch(
                    reverse("api:rezerwacja_szczegoly", args=[rezerwacja.pk]),
                    payload,
                    format="json",
                )
                statusy.append(odp.status_code)
            finally:
                connections.close_all()

        watki = [
            Thread(target=_patchuj, args=({"cel": "Nowy cel po równoczesnym PATCH"},)),
            Thread(
                target=_patchuj,
                args=(
                    {
                        "poczatek": nowy_start.isoformat(),
                        "koniec": nowy_koniec.isoformat(),
                    },
                ),
            ),
        ]
        for w in watki:
            w.start()
        for w in watki:
            w.join(timeout=15)

        self.assertEqual(statusy, [200, 200])
        rezerwacja.refresh_from_db()
        self.assertEqual(rezerwacja.cel, "Nowy cel po równoczesnym PATCH")
        self.assertEqual(rezerwacja.poczatek, nowy_start)
        self.assertEqual(rezerwacja.koniec, nowy_koniec)
