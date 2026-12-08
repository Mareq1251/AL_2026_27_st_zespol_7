import threading
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import OperationalError, connection, connections
from django.test import Client, TestCase, TransactionTestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from .historia import zarejestruj_zdarzenie
from .models import Rezerwacja, Zasob, ZdarzenieHistorii
from .roles import Rola, czy_administrator, pobierz_role, zapewnij_grupy_rol
from .services import (
    BladKolizjiTerminu,
    BladPrzejsciowyBazy,
    BladStanRezerwacji,
    BladWalidacjiRezerwacji,
    anuluj_rezerwacje,
    edytuj_rezerwacje,
    odrzuc_rezerwacje,
    utworz_rezerwacje,
    wykonaj_z_ponowieniem_deadlocku,
    zatwierdz_rezerwacje,
)

User = get_user_model()


class SymulowanyDeadlockCause(Exception):
    """Pomocnicza przyczyna błędu udająca sterownik psycopg z kodem SQLSTATE 40P01."""

    sqlstate = "40P01"


class SymulowanyInnyBladBazyCause(Exception):
    """Pomocnicza przyczyna błędu z innym SQLSTATE (np. błąd połączenia 08006)."""

    sqlstate = "08006"


class BazowyTestUniBookMixin:
    """Wspólne dane pomocnicze dla testów funkcjonalnych aplikacji webowej."""

    def przygotuj_dane_bazowe(self):
        grupy = zapewnij_grupy_rol()

        self.student = User.objects.create_user(
            username="student_anna",
            email="anna@student.uczelnia.pl",
            password="BezpieczneHaslo123!",
            first_name="Anna",
            last_name="Kowalska",
        )
        self.student.groups.add(grupy[Rola.STUDENT])

        self.inny_student = User.objects.create_user(
            username="student_piotr",
            email="piotr@student.uczelnia.pl",
            password="BezpieczneHaslo123!",
            first_name="Piotr",
            last_name="Nowak",
        )
        self.inny_student.groups.add(grupy[Rola.STUDENT])

        self.admin = User.objects.create_user(
            username="admin_dziekanat",
            email="admin@uczelnia.pl",
            password="BezpieczneHaslo123!",
            first_name="Marta",
            last_name="Wiśniewska",
            is_staff=True,
        )
        self.admin.groups.add(grupy[Rola.ADMINISTRATOR])

        self.sala = Zasob.objects.create(
            nazwa="Sala 101",
            typ=Zasob.Typ.SALA,
            lokalizacja="Budynek A",
            opis="Sala wykładowa na 40 miejsc, tablica i złącze HDMI",
            aktywny=True,
        )
        self.projektor = Zasob.objects.create(
            nazwa="Projektor P01",
            typ=Zasob.Typ.SPRZET,
            lokalizacja="Magazyn A",
            opis="Projektor przenośny FullHD z pilotem",
            aktywny=True,
        )
        self.zasob_nieaktywny = Zasob.objects.create(
            nazwa="Laptop serwisowany L09",
            typ=Zasob.Typ.SPRZET,
            lokalizacja="Magazyn B",
            opis="W naprawie gwarancyjnej",
            aktywny=False,
        )

        # Bazowy przyszły termin (jutro 10:00–12:00), zaokrąglony do pełnych minut
        jutro = (timezone.now() + timedelta(days=2)).replace(
            hour=10, minute=0, second=0, microsecond=0
        )
        self.jutro_10 = jutro
        self.jutro_12 = jutro + timedelta(hours=2)
        self.jutro_14 = jutro + timedelta(hours=4)

    @staticmethod
    def fmt_dt(wartosc):
        return timezone.localtime(wartosc).strftime("%Y-%m-%dT%H:%M")


class RoleRejestracjaKontaTests(BazowyTestUniBookMixin, TestCase):
    """Testy PAU-04: rejestracja, domyślna rola, brak eskalacji uprawnień, blokada konta i wylogowanie."""

    def setUp(self):
        self.przygotuj_dane_bazowe()

    def test_rejestracja_tworzy_konto_z_domyslna_rola_student_i_historia(self):
        odpowiedz = self.client.post(
            reverse("rejestracja"),
            {
                "username": "nowy_student",
                "first_name": "Kamil",
                "last_name": "Zieliński",
                "email": "kamil.z@uczelnia.pl",
                "password1": "TrudneHasloTest99!",
                "password2": "TrudneHasloTest99!",
            },
        )
        self.assertRedirects(odpowiedz, reverse("lista_zasobow"))

        konto = User.objects.get(username="nowy_student")
        self.assertEqual(pobierz_role(konto), Rola.STUDENT)
        self.assertFalse(czy_administrator(konto))
        self.assertFalse(konto.is_staff)
        self.assertFalse(konto.is_superuser)
        self.assertTrue(
            ZdarzenieHistorii.objects.filter(
                dotyczy_uzytkownika=konto,
                rodzaj_operacji=ZdarzenieHistorii.RodzajOperacji.ZMIANA_KONTA,
            ).exists()
        )

    def test_proba_samodzielnego_nadania_roli_administratora_przy_rejestracji_jest_ignorowana(
        self,
    ):
        grupa_admin = Group.objects.get(name=Rola.ADMINISTRATOR)
        odpowiedz = self.client.post(
            reverse("rejestracja"),
            {
                "username": "sprytny_user",
                "first_name": "Jan",
                "last_name": "Testowy",
                "email": "jan.testowy@uczelnia.pl",
                "password1": "TrudneHasloTest99!",
                "password2": "TrudneHasloTest99!",
                # Próba wstrzyknięcia pól podnoszących uprawnienia:
                "rola": "administrator",
                "is_staff": "True",
                "is_superuser": "True",
                "groups": [grupa_admin.pk],
            },
        )
        self.assertRedirects(odpowiedz, reverse("lista_zasobow"))

        konto = User.objects.get(username="sprytny_user")
        self.assertEqual(pobierz_role(konto), Rola.STUDENT)
        self.assertFalse(czy_administrator(konto))
        self.assertFalse(konto.is_staff)
        self.assertFalse(konto.is_superuser)

    def test_rejestracja_blokuje_powtorzony_email_bez_wzgledu_na_wielkosc_liter(self):
        odpowiedz = self.client.post(
            reverse("rejestracja"),
            {
                "username": "duplikat_maila",
                "first_name": "Anna",
                "last_name": "Inna",
                "email": "ANNA@STUDENT.UCZELNIA.PL",
                "password1": "TrudneHasloTest99!",
                "password2": "TrudneHasloTest99!",
            },
        )
        self.assertEqual(odpowiedz.status_code, 200)
        self.assertFalse(User.objects.filter(username="duplikat_maila").exists())
        self.assertContains(odpowiedz, "już istnieje")

    def test_samo_is_staff_nie_daje_uprawnien_administratora_biznesowego(self):
        obsluga = User.objects.create_user(
            username="technik_magazyn",
            email="magazyn@uczelnia.pl",
            password="BezpieczneHaslo123!",
            is_staff=True,
        )
        obsluga.groups.add(Group.objects.get(name=Rola.OBSLUGA))

        self.assertFalse(czy_administrator(obsluga))
        self.client.force_login(obsluga)
        odpowiedz = self.client.get(reverse("lista_decyzji"))
        self.assertEqual(odpowiedz.status_code, 403)

    def test_zablokowane_konto_nie_moze_korzystac_z_aplikacji(self):
        self.client.force_login(self.student)
        self.student.is_active = False
        self.student.save(update_fields=["is_active"])

        odpowiedz = self.client.get(reverse("lista_zasobow"))
        self.assertEqual(odpowiedz.status_code, 302)
        self.assertIn(reverse("login"), odpowiedz["Location"])


class KatalogIDostepnoscTests(BazowyTestUniBookMixin, TestCase):
    """Testy PAU-03: filtrowanie katalogu, dostępność przedziału i widoczność nieaktywnych zasobów."""

    def setUp(self):
        self.przygotuj_dane_bazowe()
        utworz_rezerwacje(
            uzytkownik=self.student,
            zasob=self.sala,
            poczatek=self.jutro_10,
            koniec=self.jutro_12,
            cel="Wykład próbny",
        )

    def test_filtrowanie_po_typie_lokalizacji_i_parametrach(self):
        self.client.force_login(self.student)

        odp_sala = self.client.get(reverse("lista_zasobow"), {"typ": "SALA"})
        self.assertContains(odp_sala, "Sala 101")
        self.assertNotContains(odp_sala, "Projektor P01")

        odp_magazyn = self.client.get(
            reverse("lista_zasobow"), {"lokalizacja": "Magazyn A"}
        )
        self.assertContains(odp_magazyn, "Projektor P01")
        self.assertNotContains(odp_magazyn, "Sala 101")

        odp_parametr = self.client.get(
            reverse("lista_zasobow"), {"fraza": "HDMI"}
        )
        self.assertContains(odp_parametr, "Sala 101")
        self.assertNotContains(odp_parametr, "Projektor P01")

    def test_widocznosc_nieaktywnych_zasobow_zgodna_z_rola(self):
        # Student nie widzi nieaktywnego zasobu ani nie wejdzie w jego szczegóły
        self.client.force_login(self.student)
        odp_student = self.client.get(
            reverse("lista_zasobow"), {"stan_aktywnosci": "wszystkie"}
        )
        self.assertNotContains(odp_student, "Laptop serwisowany L09")
        self.assertEqual(
            self.client.get(
                reverse("szczegoly_zasobu", args=[self.zasob_nieaktywny.id])
            ).status_code,
            404,
        )

        # Administrator może wyświetlić nieaktywne zasoby z wyraźnym oznaczeniem
        self.client.force_login(self.admin)
        odp_admin = self.client.get(
            reverse("lista_zasobow"), {"stan_aktywnosci": "wszystkie"}
        )
        self.assertContains(odp_admin, "Laptop serwisowany L09")
        self.assertContains(odp_admin, "Nieaktywny")

    def test_sprawdzanie_dostepnosci_w_przedziale_i_filtr_tylko_wolne(self):
        self.client.force_login(self.student)

        # Przedział kolidujący z 10:00–12:00 na Sali 101
        odp = self.client.get(
            reverse("lista_zasobow"),
            {
                "dostepny_od": self.fmt_dt(self.jutro_10 + timedelta(minutes=30)),
                "dostepny_do": self.fmt_dt(self.jutro_12 + timedelta(minutes=30)),
            },
        )
        self.assertContains(odp, "Zajęty w terminie")
        self.assertContains(odp, "Wolny w terminie")

        # Z zaznaczonym "tylko_wolne" Sala 101 znika, zostaje Projektor P01
        odp_wolne = self.client.get(
            reverse("lista_zasobow"),
            {
                "dostepny_od": self.fmt_dt(self.jutro_10),
                "dostepny_do": self.fmt_dt(self.jutro_12),
                "tylko_wolne": "on",
            },
        )
        self.assertNotContains(odp_wolne, "Sala 101")
        self.assertContains(odp_wolne, "Projektor P01")

        # Przedział sąsiadujący 12:00–14:00: Sala 101 jest już wolna!
        odp_styk = self.client.get(
            reverse("lista_zasobow"),
            {
                "dostepny_od": self.fmt_dt(self.jutro_12),
                "dostepny_do": self.fmt_dt(self.jutro_14),
                "tylko_wolne": "on",
            },
        )
        self.assertContains(odp_styk, "Sala 101")


class TworzenieRezerwacjiIKolizjeTests(BazowyTestUniBookMixin, TestCase):
    """Testy PAU-09: zapis poprawny, daty odwrócone i przeszłe, nieaktywny zasób, kolizje i sąsiedztwo."""

    def setUp(self):
        self.przygotuj_dane_bazowe()
        self.client.force_login(self.student)

    def test_zapis_poprawny_przypisuje_zalogowanego_uzytkownika_i_historie(self):
        odpowiedz = self.client.post(
            reverse("nowa_rezerwacja", args=[self.sala.id]),
            {
                "poczatek": self.fmt_dt(self.jutro_10),
                "koniec": self.fmt_dt(self.jutro_12),
                "cel": "Spotkanie zespołu projektowego",
                "uzytkownik": self.inny_student.id,  # próba podmiany autora w POST
                "status": "ZATWIERDZONA",  # próba wymuszenia statusu
            },
        )
        self.assertRedirects(odpowiedz, reverse("moje_rezerwacje"))

        rez = Rezerwacja.objects.get()
        self.assertEqual(rez.uzytkownik, self.student)
        self.assertEqual(rez.status, Rezerwacja.Status.OCZEKUJACA)
        self.assertEqual(
            ZdarzenieHistorii.objects.filter(
                rezerwacja=rez,
                rodzaj_operacji=ZdarzenieHistorii.RodzajOperacji.UTWORZENIE_REZERWACJI,
            ).count(),
            1,
        )

    def test_daty_odwrocone_oraz_przeszle_sa_odrzucane(self):
        # 1) Koniec przed początkiem
        odp_odwrocone = self.client.post(
            reverse("nowa_rezerwacja", args=[self.sala.id]),
            {
                "poczatek": self.fmt_dt(self.jutro_12),
                "koniec": self.fmt_dt(self.jutro_10),
                "cel": "Błędna kolejność dat",
            },
        )
        self.assertEqual(odp_odwrocone.status_code, 200)
        self.assertEqual(Rezerwacja.objects.count(), 0)

        # 2) Termin w przeszłości
        wczoraj_10 = timezone.now() - timedelta(days=1, hours=2)
        wczoraj_12 = timezone.now() - timedelta(days=1)
        odp_przeszle = self.client.post(
            reverse("nowa_rezerwacja", args=[self.sala.id]),
            {
                "poczatek": self.fmt_dt(wczoraj_10),
                "koniec": self.fmt_dt(wczoraj_12),
                "cel": "Wsteczna rezerwacja",
            },
        )
        self.assertEqual(odp_przeszle.status_code, 200)
        self.assertEqual(Rezerwacja.objects.count(), 0)
        self.assertEqual(ZdarzenieHistorii.objects.count(), 0)

    def test_nieaktywny_zasob_odrzuca_zapis_w_widoku_i_serwisie(self):
        odp = self.client.post(
            reverse("nowa_rezerwacja", args=[self.zasob_nieaktywny.id]),
            {
                "poczatek": self.fmt_dt(self.jutro_10),
                "koniec": self.fmt_dt(self.jutro_12),
                "cel": "Próba na nieaktywnym sprzęcie",
            },
        )
        self.assertEqual(odp.status_code, 404)

        with self.assertRaises(BladWalidacjiRezerwacji):
            utworz_rezerwacje(
                uzytkownik=self.student,
                zasob=self.zasob_nieaktywny,
                poczatek=self.jutro_10,
                koniec=self.jutro_12,
                cel="Próba bezpośrednio przez serwis",
            )
        self.assertEqual(Rezerwacja.objects.count(), 0)

    def test_kolizja_odrzucona_a_termin_sasiadujacy_i_inny_zasob_zapisane(self):
        utworz_rezerwacje(
            uzytkownik=self.student,
            zasob=self.sala,
            poczatek=self.jutro_10,
            koniec=self.jutro_12,
            cel="Pierwsza rezerwacja sali 10-12",
        )

        # Nakładający się termin tej samej sali (11:00–13:00) -> odmowa
        self.client.force_login(self.inny_student)
        odp_kolizja = self.client.post(
            reverse("nowa_rezerwacja", args=[self.sala.id]),
            {
                "poczatek": self.fmt_dt(self.jutro_10 + timedelta(hours=1)),
                "koniec": self.fmt_dt(self.jutro_12 + timedelta(hours=1)),
                "cel": "Kolidujące spotkanie",
            },
        )
        self.assertEqual(odp_kolizja.status_code, 200)
        self.assertEqual(Rezerwacja.objects.count(), 1)

        # Sąsiadujący przedział tej samej sali (12:00–14:00) -> sukces!
        odp_sasiad = self.client.post(
            reverse("nowa_rezerwacja", args=[self.sala.id]),
            {
                "poczatek": self.fmt_dt(self.jutro_12),
                "koniec": self.fmt_dt(self.jutro_14),
                "cel": "Kolejne zajęcia od 12:00",
            },
        )
        self.assertRedirects(odp_sasiad, reverse("moje_rezerwacje"))
        self.assertEqual(Rezerwacja.objects.count(), 2)

        # Ten sam termin (10:00–12:00), ale INNY zasób (Projektor P01) -> sukces!
        odp_inny_zasob = self.client.post(
            reverse("nowa_rezerwacja", args=[self.projektor.id]),
            {
                "poczatek": self.fmt_dt(self.jutro_10),
                "koniec": self.fmt_dt(self.jutro_12),
                "cel": "Projektor na zajęcia równoległe",
            },
        )
        self.assertRedirects(odp_inny_zasob, reverse("moje_rezerwacje"))
        self.assertEqual(Rezerwacja.objects.count(), 3)


class WlasnoscEdycjaIAnulowanieTests(BazowyTestUniBookMixin, TestCase):
    """Testy PAU-06 i PAU-07: cudza rezerwacja, edycja zatwierdzonej, kolizja przy edycji, blokada po wydaniu."""

    def setUp(self):
        self.przygotuj_dane_bazowe()
        self.rezerwacja = utworz_rezerwacje(
            uzytkownik=self.student,
            zasob=self.projektor,
            poczatek=self.jutro_10,
            koniec=self.jutro_12,
            cel="Prezentacja na seminarium",
        )

    def test_obcy_student_nie_ma_dostepu_do_cudzej_rezerwacji(self):
        self.client.force_login(self.inny_student)

        # Lista własnych rezerwacji nie ujawnia zgłoszenia Anny
        odp_lista = self.client.get(reverse("moje_rezerwacje"))
        self.assertNotContains(odp_lista, "Prezentacja na seminarium")

        # Podmiana ID w szczegółach, edycji i anulowaniu zwraca 403 Forbidden
        self.assertEqual(
            self.client.get(
                reverse("szczegoly_rezerwacji", args=[self.rezerwacja.id])
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(
                reverse("edytuj_rezerwacje", args=[self.rezerwacja.id])
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                reverse("edytuj_rezerwacje", args=[self.rezerwacja.id]),
                {
                    "zasob": self.projektor.id,
                    "poczatek": self.fmt_dt(self.jutro_12),
                    "koniec": self.fmt_dt(self.jutro_14),
                    "cel": "Włamanie",
                },
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                reverse("anuluj_rezerwacje", args=[self.rezerwacja.id])
            ).status_code,
            403,
        )

        self.rezerwacja.refresh_from_db()
        self.assertEqual(self.rezerwacja.cel, "Prezentacja na seminarium")
        self.assertEqual(
            self.rezerwacja.status, Rezerwacja.Status.OCZEKUJACA
        )

    def test_zmiana_terminu_zatwierdzonej_rezerwacji_kieruje_ja_ponownie_do_akceptacji(
        self,
    ):
        zatwierdz_rezerwacje(
            rezerwacja_id=self.rezerwacja.id, wykonawca=self.admin
        )
        self.rezerwacja.refresh_from_db()
        self.assertEqual(
            self.rezerwacja.status, Rezerwacja.Status.ZATWIERDZONA
        )

        self.client.force_login(self.student)
        odp = self.client.post(
            reverse("edytuj_rezerwacje", args=[self.rezerwacja.id]),
            {
                "zasob": self.projektor.id,
                "poczatek": self.fmt_dt(self.jutro_12),
                "koniec": self.fmt_dt(self.jutro_14),
                "cel": "Przesunięte seminarium",
            },
        )
        self.assertRedirects(odp, reverse("moje_rezerwacje"))

        self.rezerwacja.refresh_from_db()
        self.assertEqual(
            self.rezerwacja.status, Rezerwacja.Status.OCZEKUJACA
        )
        self.assertIsNone(self.rezerwacja.decydent)
        self.assertIsNone(self.rezerwacja.data_decyzji)
        self.assertEqual(self.rezerwacja.poczatek, self.jutro_12)

    def test_nieudana_edycja_z_kolizja_pozostawia_pierwotny_termin_i_status_zatwierdzona(
        self,
    ):
        zatwierdz_rezerwacje(
            rezerwacja_id=self.rezerwacja.id, wykonawca=self.admin
        )
        self.rezerwacja.refresh_from_db()
        pierwotna_data_decyzji = self.rezerwacja.data_decyzji

        # Drugi student rezerwuje sąsiedni termin 12:00–14:00 na tym samym projektorze
        utworz_rezerwacje(
            uzytkownik=self.inny_student,
            zasob=self.projektor,
            poczatek=self.jutro_12,
            koniec=self.jutro_14,
            cel="Inne zajęcia 12-14",
        )
        liczba_zdarzen_przed = ZdarzenieHistorii.objects.filter(
            rezerwacja=self.rezerwacja
        ).count()

        # Anna próbuje przesunąć swoją ZATWIERDZONĄ rezerwację na zajęte 12:00–14:00
        self.client.force_login(self.student)
        odp = self.client.post(
            reverse("edytuj_rezerwacje", args=[self.rezerwacja.id]),
            {
                "zasob": self.projektor.id,
                "poczatek": self.fmt_dt(self.jutro_12),
                "koniec": self.fmt_dt(self.jutro_14),
                "cel": "Próba wejścia na zajęty termin",
            },
        )
        self.assertEqual(odp.status_code, 200)
        # Szablon nadal informuje, że aktualny zapisany status to Zatwierdzona
        self.assertContains(odp, "Zatwierdzona")

        self.rezerwacja.refresh_from_db()
        self.assertEqual(self.rezerwacja.poczatek, self.jutro_10)
        self.assertEqual(self.rezerwacja.koniec, self.jutro_12)
        self.assertEqual(self.rezerwacja.cel, "Prezentacja na seminarium")
        self.assertEqual(
            self.rezerwacja.status, Rezerwacja.Status.ZATWIERDZONA
        )
        self.assertEqual(self.rezerwacja.decydent, self.admin)
        self.assertEqual(
            self.rezerwacja.data_decyzji, pierwotna_data_decyzji
        )
        self.assertEqual(
            ZdarzenieHistorii.objects.filter(
                rezerwacja=self.rezerwacja
            ).count(),
            liczba_zdarzen_przed,
        )

    def test_odmowa_edycji_i_anulowania_po_fizycznym_wydaniu_sprzetu(self):
        zatwierdz_rezerwacje(
            rezerwacja_id=self.rezerwacja.id, wykonawca=self.admin
        )
        # Symulujemy zarejestrowane wydanie egzemplarza przez obsługę
        zarejestruj_zdarzenie(
            rodzaj_operacji=ZdarzenieHistorii.RodzajOperacji.WYDANIE_SPRZETU,
            wykonawca=self.admin,
            rezerwacja=self.rezerwacja,
            zasob=self.projektor,
            opis="Wydano Projektor P01 studentce.",
        )

        with self.assertRaises(BladStanRezerwacji) as ctx_edit:
            edytuj_rezerwacje(
                rezerwacja_id=self.rezerwacja.id,
                wykonawca=self.student,
                zasob=self.projektor,
                poczatek=self.jutro_12,
                koniec=self.jutro_14,
                cel="Zmiana po odbiorze sprzętu",
            )
        self.assertEqual(ctx_edit.exception.kod, "REZERWACJA_WYDANA")

        with self.assertRaises(BladStanRezerwacji) as ctx_cancel:
            anuluj_rezerwacje(
                rezerwacja_id=self.rezerwacja.id,
                wykonawca=self.student,
            )
        self.assertEqual(ctx_cancel.exception.kod, "REZERWACJA_WYDANA")

    def test_brak_przejscia_ze_statusu_nieblokujacego_do_blokujacego_oraz_zwolnienie_po_anulowaniu(
        self,
    ):
        self.client.force_login(self.student)
        odp = self.client.post(
            reverse("anuluj_rezerwacje", args=[self.rezerwacja.id])
        )
        self.assertRedirects(odp, reverse("moje_rezerwacje"))

        self.rezerwacja.refresh_from_db()
        self.assertEqual(
            self.rezerwacja.status, Rezerwacja.Status.ANULOWANA
        )

        # Anulowanej (nieblokującej) rezerwacji nie można z powrotem wyedytować do OCZEKUJACA
        with self.assertRaises(BladStanRezerwacji):
            edytuj_rezerwacje(
                rezerwacja_id=self.rezerwacja.id,
                wykonawca=self.student,
                zasob=self.projektor,
                poczatek=self.jutro_10,
                koniec=self.jutro_12,
                cel="Próba wskrzeszenia anulowanej rezerwacji",
            )

        # Zwolniony termin 10:00–12:00 może teraz zająć inny student
        nowa = utworz_rezerwacje(
            uzytkownik=self.inny_student,
            zasob=self.projektor,
            poczatek=self.jutro_10,
            koniec=self.jutro_12,
            cel="Nowa rezerwacja na zwolniony termin",
        )
        self.assertEqual(nowa.status, Rezerwacja.Status.OCZEKUJACA)


class DecyzjeAdministratoraTests(BazowyTestUniBookMixin, TestCase):
    """Testy PAU-05: uprawnienia decyzji, puste uzasadnienie, zwolnienie terminu po odrzuceniu, powtórzenia."""

    def setUp(self):
        self.przygotuj_dane_bazowe()
        self.rezerwacja = utworz_rezerwacje(
            uzytkownik=self.student,
            zasob=self.sala,
            poczatek=self.jutro_10,
            koniec=self.jutro_12,
            cel="Koło naukowe AI",
        )

    def test_student_nie_moze_zatwierdzic_ani_odrzucic_zgloszenia(self):
        self.client.force_login(self.student)

        self.assertEqual(
            self.client.get(reverse("lista_decyzji")).status_code, 403
        )
        self.assertEqual(
            self.client.post(
                reverse("zatwierdz_rezerwacje", args=[self.rezerwacja.id])
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                reverse("odrzuc_rezerwacje", args=[self.rezerwacja.id]),
                {"uzasadnienie": "Sam sobie odrzucam"},
            ).status_code,
            403,
        )

        self.rezerwacja.refresh_from_db()
        self.assertEqual(
            self.rezerwacja.status, Rezerwacja.Status.OCZEKUJACA
        )
        self.assertIsNone(self.rezerwacja.decydent)

    def test_puste_uzasadnienie_blokuje_odrzucenie(self):
        self.client.force_login(self.admin)
        odp = self.client.post(
            reverse("odrzuc_rezerwacje", args=[self.rezerwacja.id]),
            {"uzasadnienie": "     "},
        )
        self.assertEqual(odp.status_code, 200)
        self.assertContains(odp, "uzasadnienia")

        self.rezerwacja.refresh_from_db()
        self.assertEqual(
            self.rezerwacja.status, Rezerwacja.Status.OCZEKUJACA
        )
        self.assertIsNone(self.rezerwacja.decydent)
        self.assertEqual(
            ZdarzenieHistorii.objects.filter(
                rezerwacja=self.rezerwacja,
                rodzaj_operacji=ZdarzenieHistorii.RodzajOperacji.ODRZUCENIE_REZERWACJI,
            ).count(),
            0,
        )

    def test_odrzucenie_z_uzasadnieniem_zapisuje_decyzje_i_zwalnia_termin(self):
        self.client.force_login(self.admin)
        powod = "W tym terminie w Sali 101 odbywa się egzamin poprawkowy."
        odp = self.client.post(
            reverse("odrzuc_rezerwacje", args=[self.rezerwacja.id]),
            {"uzasadnienie": powod},
        )
        self.assertRedirects(odp, reverse("lista_decyzji"))

        self.rezerwacja.refresh_from_db()
        self.assertEqual(
            self.rezerwacja.status, Rezerwacja.Status.ODRZUCONA
        )
        self.assertEqual(self.rezerwacja.decydent, self.admin)
        self.assertIsNotNone(self.rezerwacja.data_decyzji)
        self.assertEqual(self.rezerwacja.uzasadnienie_odrzucenia, powod)

        # Właściciel widzi powód odrzucenia na swojej liście
        self.client.force_login(self.student)
        odp_moje = self.client.get(reverse("moje_rezerwacje"))
        self.assertContains(odp_moje, powod)

        # Odrzucenie zwolniło termin w PostgreSQL — druga osoba może go zarezerwować
        nowa = utworz_rezerwacje(
            uzytkownik=self.inny_student,
            zasob=self.sala,
            poczatek=self.jutro_10,
            koniec=self.jutro_12,
            cel="Egzamin poprawkowy",
        )
        self.assertEqual(nowa.status, Rezerwacja.Status.OCZEKUJACA)

    def test_powtorzenie_decyzji_nie_duplikuje_historii_ani_nie_nadpisuje_czasu(self):
        zatwierdz_rezerwacje(
            rezerwacja_id=self.rezerwacja.id, wykonawca=self.admin
        )
        self.rezerwacja.refresh_from_db()
        pierwotny_czas = self.rezerwacja.data_decyzji

        with self.assertRaises(BladStanRezerwacji) as ctx:
            zatwierdz_rezerwacje(
                rezerwacja_id=self.rezerwacja.id, wykonawca=self.admin
            )
        self.assertEqual(ctx.exception.kod, "POWTORZONA_DECYZJA")

        self.rezerwacja.refresh_from_db()
        self.assertEqual(self.rezerwacja.data_decyzji, pierwotny_czas)
        self.assertEqual(
            ZdarzenieHistorii.objects.filter(
                rezerwacja=self.rezerwacja,
                rodzaj_operacji=ZdarzenieHistorii.RodzajOperacji.ZATWIERDZENIE_REZERWACJI,
            ).count(),
            1,
        )

    def test_dezaktywacja_zasobu_blokuje_zatwierdzenie_ale_pozwala_odrzucic_zgloszenie(
        self,
    ):
        self.sala.aktywny = False
        self.sala.save(update_fields=["aktywny"])

        with self.assertRaises(BladWalidacjiRezerwacji):
            zatwierdz_rezerwacje(
                rezerwacja_id=self.rezerwacja.id, wykonawca=self.admin
            )

        odrzucona = odrzuc_rezerwacje(
            rezerwacja_id=self.rezerwacja.id,
            wykonawca=self.admin,
            uzasadnienie="Sala została wyłączona na czas remontu instalacji.",
        )
        self.assertEqual(odrzucona.status, Rezerwacja.Status.ODRZUCONA)

    def test_zatwierdzenie_przeterminowanego_zgloszenia_jest_zablokowane(self):
        wczoraj_start = timezone.now() - timedelta(hours=3)
        wczoraj_koniec = timezone.now() - timedelta(hours=1)
        zalegla = Rezerwacja.objects.create(
            uzytkownik=self.student,
            zasob=self.sala,
            poczatek=wczoraj_start,
            koniec=wczoraj_koniec,
            cel="Zaległe nierozpatrzone zgłoszenie",
            status=Rezerwacja.Status.OCZEKUJACA,
        )

        with self.assertRaises(BladStanRezerwacji) as ctx:
            zatwierdz_rezerwacje(
                rezerwacja_id=zalegla.id, wykonawca=self.admin
            )
        self.assertEqual(ctx.exception.kod, "REZERWACJA_ROZPOCZETA")

    def test_historia_wypozyczenia_automatycznie_dociaga_rezerwacje_i_zasob(self):
        class AtrapaWypozyczenia:
            def __init__(self, rezerwacja):
                self.rezerwacja = rezerwacja

        zdarzenie = zarejestruj_zdarzenie(
            rodzaj_operacji=ZdarzenieHistorii.RodzajOperacji.WYDANIE_SPRZETU,
            wykonawca=self.admin,
            opis="Wydano sprzęt z atrapy wypożyczenia.",
            wypozyczenie=AtrapaWypozyczenia(self.rezerwacja),
        )
        self.assertEqual(zdarzenie.rezerwacja, self.rezerwacja)
        self.assertEqual(zdarzenie.zasob, self.sala)

    def test_lista_moje_rezerwacje_nie_generuje_zapytan_n_plus_1(self):
        self.client.force_login(self.student)
        with CaptureQueriesContext(connection) as zapytania_dla_jednej:
            odp_1 = self.client.get(reverse("moje_rezerwacje"))
        self.assertEqual(odp_1.status_code, 200)

        for i in range(4):
            start = self.jutro_14 + timedelta(hours=2 * i)
            utworz_rezerwacje(
                uzytkownik=self.student,
                zasob=self.projektor,
                poczatek=start,
                koniec=start + timedelta(hours=1),
                cel=f"Seria rezerwacji {i}",
            )

        with CaptureQueriesContext(connection) as zapytania_dla_pieciu:
            odp_5 = self.client.get(reverse("moje_rezerwacje"))
        self.assertEqual(odp_5.status_code, 200)
        self.assertEqual(len(zapytania_dla_pieciu), len(zapytania_dla_jednej))


class BezpieczenstwoCsrfIGetTests(BazowyTestUniBookMixin, TestCase):
    """Testy PAU-09: brak zmiany stanu przez GET oraz wymuszenie tokenu CSRF przy POST."""

    def setUp(self):
        self.przygotuj_dane_bazowe()
        self.rezerwacja = utworz_rezerwacje(
            uzytkownik=self.student,
            zasob=self.sala,
            poczatek=self.jutro_10,
            koniec=self.jutro_12,
            cel="Test CSRF i GET",
        )

    def test_brak_zmiany_stanu_przez_metode_get(self):
        self.client.force_login(self.admin)
        self.assertEqual(
            self.client.get(
                reverse("zatwierdz_rezerwacje", args=[self.rezerwacja.id])
            ).status_code,
            405,
        )
        self.assertEqual(
            self.client.get(
                reverse("odrzuc_rezerwacje", args=[self.rezerwacja.id])
            ).status_code,
            405,
        )

        self.client.force_login(self.student)
        self.assertEqual(
            self.client.get(
                reverse("anuluj_rezerwacje", args=[self.rezerwacja.id])
            ).status_code,
            405,
        )
        self.assertEqual(
            self.client.get(reverse("logout")).status_code,
            405,
        )

        self.rezerwacja.refresh_from_db()
        self.assertEqual(
            self.rezerwacja.status, Rezerwacja.Status.OCZEKUJACA
        )

    def test_wymuszenie_csrf_odrzuca_post_bez_tokenu(self):
        klient_csrf = Client(enforce_csrf_checks=True)
        klient_csrf.force_login(self.admin)

        odp_zatwierdz = klient_csrf.post(
            reverse("zatwierdz_rezerwacje", args=[self.rezerwacja.id])
        )
        self.assertEqual(odp_zatwierdz.status_code, 403)

        odp_odrzuc = klient_csrf.post(
            reverse("odrzuc_rezerwacje", args=[self.rezerwacja.id]),
            {"uzasadnienie": "Próba CSRF bez tokenu"},
        )
        self.assertEqual(odp_odrzuc.status_code, 403)

        klient_csrf.force_login(self.student)
        odp_anuluj = klient_csrf.post(
            reverse("anuluj_rezerwacje", args=[self.rezerwacja.id])
        )
        self.assertEqual(odp_anuluj.status_code, 403)

        odp_nowa = klient_csrf.post(
            reverse("nowa_rezerwacja", args=[self.projektor.id]),
            {
                "poczatek": self.fmt_dt(self.jutro_10),
                "koniec": self.fmt_dt(self.jutro_12),
                "cel": "CSRF zapis",
            },
        )
        self.assertEqual(odp_nowa.status_code, 403)

        self.rezerwacja.refresh_from_db()
        self.assertEqual(
            self.rezerwacja.status, Rezerwacja.Status.OCZEKUJACA
        )
        self.assertEqual(Rezerwacja.objects.count(), 1)


class DeadlockIWspolbieznoscPostgresTests(
    BazowyTestUniBookMixin, TransactionTestCase
):
    """
    Testy PAU-08 i PAU-09 na prawdziwych transakcjach PostgreSQL (TransactionTestCase):
    - ponowienie CAŁEJ transakcji po błędzie SQLSTATE 40P01 bez dublowania historii,
    - kontrolowana odmowa po wyczerpaniu limitu ponowień,
    - brak maskowania innych błędów OperationalError,
    - równoczesne próby zapisu z wielu wątków i osobnych połączeń do PostgreSQL z kontrolą liczby rekordów.
    """

    def setUp(self):
        self.przygotuj_dane_bazowe()

    def test_ponowienie_po_40p01_wycofuje_pierwsza_transakcje_i_nie_dubluje_historii(
        self,
    ):
        licznik_wywolan = {"n": 0}

        def operacja_z_przejsciowym_deadlockiem():
            licznik_wywolan["n"] += 1
            rez = Rezerwacja.objects.create(
                uzytkownik=self.student,
                zasob=self.sala,
                poczatek=self.jutro_10,
                koniec=self.jutro_12,
                cel="Test ponowienia całej transakcji",
                status=Rezerwacja.Status.OCZEKUJACA,
            )
            zarejestruj_zdarzenie(
                rodzaj_operacji=ZdarzenieHistorii.RodzajOperacji.UTWORZENIE_REZERWACJI,
                wykonawca=self.student,
                rezerwacja=rez,
                zasob=self.sala,
                opis="Wpis historii wewnątrz próby",
            )
            if licznik_wywolan["n"] == 1:
                blad = OperationalError("symulowany deadlock 40P01")
                blad.__cause__ = SymulowanyDeadlockCause()
                raise blad
            return rez

        wynik = wykonaj_z_ponowieniem_deadlocku(
            operacja_z_przejsciowym_deadlockiem,
            max_prob=3,
            backoff_sekundy=0.005,
        )
        self.assertIsNotNone(wynik.pk)
        self.assertEqual(licznik_wywolan["n"], 2)
        # Pierwsza próba musiała się w całości wycofać — w bazie jest dokładnie 1 rezerwacja i 1 zdarzenie historii!
        self.assertEqual(Rezerwacja.objects.count(), 1)
        self.assertEqual(
            ZdarzenieHistorii.objects.filter(
                rodzaj_operacji=ZdarzenieHistorii.RodzajOperacji.UTWORZENIE_REZERWACJI
            ).count(),
            1,
        )

    def test_wyczerpanie_ponowien_40p01_zwraca_kontrolowany_blad_i_zero_rekordow(
        self,
    ):
        licznik = {"n": 0}

        def ciagly_deadlock():
            licznik["n"] += 1
            rez = Rezerwacja.objects.create(
                uzytkownik=self.student,
                zasob=self.sala,
                poczatek=self.jutro_10,
                koniec=self.jutro_12,
                cel="Ciągły deadlock",
                status=Rezerwacja.Status.OCZEKUJACA,
            )
            zarejestruj_zdarzenie(
                rodzaj_operacji=ZdarzenieHistorii.RodzajOperacji.UTWORZENIE_REZERWACJI,
                wykonawca=self.student,
                rezerwacja=rez,
                zasob=self.sala,
                opis="Nie może przetrwać rollbacku",
            )
            blad = OperationalError("ciągły deadlock 40P01")
            blad.__cause__ = SymulowanyDeadlockCause()
            raise blad

        with self.assertRaises(BladPrzejsciowyBazy):
            wykonaj_z_ponowieniem_deadlocku(
                ciagly_deadlock, max_prob=3, backoff_sekundy=0.002
            )

        self.assertEqual(licznik["n"], 3)
        self.assertEqual(Rezerwacja.objects.count(), 0)
        self.assertEqual(ZdarzenieHistorii.objects.count(), 0)

    def test_inny_operational_error_nie_jest_ponawiany_ani_uznawany_za_kolizje(
        self,
    ):
        licznik = {"n": 0}

        def awaria_polaczenia():
            licznik["n"] += 1
            blad = OperationalError("utracono połączenie z serwerem")
            blad.__cause__ = SymulowanyInnyBladBazyCause()
            raise blad

        with self.assertRaises(OperationalError):
            wykonaj_z_ponowieniem_deadlocku(
                awaria_polaczenia, max_prob=3, backoff_sekundy=0.002
            )

        self.assertEqual(licznik["n"], 1)

    def test_rownoczesne_rezerwacje_tego_samego_zasobu_i_terminu_na_postgresql(
        self,
    ):
        liczba_watkow = 6
        bariera = threading.Barrier(liczba_watkow)
        sukcesy = []
        odmowy_kontrolowane = []
        nieoczekiwane_bledy = []
        blokada_wynikow = threading.Lock()

        uzytkownicy = [
            User.objects.create_user(
                username=f"wspolbiezny_uzytkownik_{i}",
                email=f"wspolbiezny_{i}@uczelnia.pl",
                password="BezpieczneHaslo123!",
            )
            for i in range(liczba_watkow)
        ]

        def zadanie_watku(uzytkownik_watku):
            try:
                bariera.wait(timeout=10)
                rez = utworz_rezerwacje(
                    uzytkownik=uzytkownik_watku,
                    zasob=self.sala,
                    poczatek=self.jutro_10,
                    koniec=self.jutro_12,
                    cel=f"Równoczesny zapis {uzytkownik_watku.username}",
                )
                with blokada_wynikow:
                    sukcesy.append(rez.pk)
            except (BladKolizjiTerminu, BladPrzejsciowyBazy) as kontrolowany:
                with blokada_wynikow:
                    odmowy_kontrolowane.append(kontrolowany.kod)
            except Exception as niespodziewany:  # pragma: no cover
                with blokada_wynikow:
                    nieoczekiwane_bledy.append(niespodziewany)
            finally:
                # Każdy wątek zamyka własne połączenie do PostgreSQL przed zakończeniem testu
                connections.close_all()

        watki = [
            threading.Thread(target=zadanie_watku, args=(u,))
            for u in uzytkownicy
        ]
        for w in watki:
            w.start()
        for w in watki:
            w.join(timeout=20)

        self.assertEqual(nieoczekiwane_bledy, [])
        self.assertEqual(len(sukcesy), 1)
        self.assertEqual(len(odmowy_kontrolowane), liczba_watkow - 1)

        # Kontrola końcowej liczby rekordów w PostgreSQL: dokładnie 1 rezerwacja i 1 wpis historii
        self.assertEqual(Rezerwacja.objects.count(), 1)
        self.assertEqual(
            ZdarzenieHistorii.objects.filter(
                rodzaj_operacji=ZdarzenieHistorii.RodzajOperacji.UTWORZENIE_REZERWACJI
            ).count(),
            1,
        )

    def test_rownoczesne_decyzje_dwoch_administratorow_nie_duplikuja_wpisu(
        self,
    ):
        drugi_admin = User.objects.create_user(
            username="admin_drugi",
            email="admin2@uczelnia.pl",
            password="BezpieczneHaslo123!",
            is_staff=True,
        )
        drugi_admin.groups.add(Group.objects.get(name=Rola.ADMINISTRATOR))

        rezerwacja = utworz_rezerwacje(
            uzytkownik=self.student,
            zasob=self.projektor,
            poczatek=self.jutro_10,
            koniec=self.jutro_12,
            cel="Zgłoszenie rozpatrywane równocześnie",
        )

        bariera = threading.Barrier(2)
        wyniki = []
        konflikty = []
        nieoczekiwane = []
        lock = threading.Lock()

        def zatwierdz_w_watku(admin_user):
            try:
                bariera.wait(timeout=10)
                rez = zatwierdz_rezerwacje(
                    rezerwacja_id=rezerwacja.pk,
                    wykonawca=admin_user,
                )
                with lock:
                    wyniki.append(rez.decydent_id)
            except BladStanRezerwacji as exc:
                with lock:
                    konflikty.append(exc.kod)
            except Exception as exc:  # pragma: no cover
                with lock:
                    nieoczekiwane.append(exc)
            finally:
                connections.close_all()

        w1 = threading.Thread(target=zatwierdz_w_watku, args=(self.admin,))
        w2 = threading.Thread(target=zatwierdz_w_watku, args=(drugi_admin,))
        w1.start()
        w2.start()
        w1.join(timeout=15)
        w2.join(timeout=15)

        self.assertEqual(nieoczekiwane, [])
        self.assertEqual(len(wyniki), 1)
        self.assertEqual(konflikty, ["POWTORZONA_DECYZJA"])
        self.assertEqual(
            ZdarzenieHistorii.objects.filter(
                rezerwacja=rezerwacja,
                rodzaj_operacji=ZdarzenieHistorii.RodzajOperacji.ZATWIERDZENIE_REZERWACJI,
            ).count(),
            1,
        )

    def test_wyscig_bezposredniego_zapisu_chroniony_przez_exclusion_constraint(
        self,
    ):
        """
        Sprawdza sytuację, w której dwa wątki ominęły już walidację w Pythonie (TOCTOU)
        i w tej samej chwili wysyłają INSERT do PostgreSQL — btree_gist `rezerwacja_bez_kolizji`
        wpuszcza tylko jedną transakcję i cofa drugą razem z jej wpisem historii.
        """
        bariera = threading.Barrier(2)
        zapisane = []
        kolizje_bazy = []
        inne_bledy = []
        lock = threading.Lock()

        def bezposredni_zapis(uzytkownik_watku):
            def _insert():
                rez = Rezerwacja.objects.create(
                    uzytkownik=uzytkownik_watku,
                    zasob=self.sala,
                    poczatek=self.jutro_10,
                    koniec=self.jutro_12,
                    cel="Bezpośredni INSERT bez pre-checku w Pythonie",
                    status=Rezerwacja.Status.OCZEKUJACA,
                )
                zarejestruj_zdarzenie(
                    rodzaj_operacji=ZdarzenieHistorii.RodzajOperacji.UTWORZENIE_REZERWACJI,
                    wykonawca=uzytkownik_watku,
                    rezerwacja=rez,
                    zasob=self.sala,
                    opis="Historia w tej samej transakcji co INSERT",
                )
                return rez

            try:
                bariera.wait(timeout=10)
                utworzona = wykonaj_z_ponowieniem_deadlocku(_insert)
                with lock:
                    zapisane.append(utworzona.pk)
            except (BladKolizjiTerminu, BladPrzejsciowyBazy) as exc:
                with lock:
                    kolizje_bazy.append(exc.kod)
            except Exception as exc:  # pragma: no cover
                with lock:
                    inne_bledy.append(exc)
            finally:
                connections.close_all()

        t1 = threading.Thread(target=bezposredni_zapis, args=(self.student,))
        t2 = threading.Thread(
            target=bezposredni_zapis, args=(self.inny_student,)
        )
        t1.start()
        t2.start()
        t1.join(timeout=15)
        t2.join(timeout=15)

        self.assertEqual(inne_bledy, [])
        self.assertEqual(len(zapisane), 1)
        self.assertEqual(len(kolizje_bazy), 1)
        self.assertEqual(Rezerwacja.objects.count(), 1)
        self.assertEqual(ZdarzenieHistorii.objects.count(), 1)

