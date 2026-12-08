from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Exists, OuterRef
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .forms import (
    EdycjaRezerwacjiForm,
    FiltrZasobowForm,
    OdrzucenieRezerwacjiForm,
    RejestracjaForm,
    RezerwacjaForm,
)
from .historia import pobierz_historie_rezerwacji
from .models import Rezerwacja, Zasob, ZdarzenieHistorii
from .roles import czy_administrator
from .services import (
    BladDomenaUniBook,
    BladKolizjiTerminu,
    BladPrzejsciowyBazy,
    BladStanRezerwacji,
    BladUprawnienRezerwacji,
    BladWalidacjiRezerwacji,
    anuluj_rezerwacje,
    czy_mozna_modyfikowac_rezerwacje,
    czy_rezerwacja_wydana,
    edytuj_rezerwacje,
    filtruj_zasoby,
    odrzuc_rezerwacje,
    utworz_rezerwacje,
    zatwierdz_rezerwacje,
)


def _wymagaj_administratora(uzytkownik):
    """
    Pomocnicza straż uprawnień dla widoków administracyjnych.
    Notatka na obronę: nie opieramy się na ukryciu linku w nawigacji - każde wejście
    zwykłego użytkownika na URL /decyzje/... kończy się błędem HTTP 403 Forbidden.
    """
    if not czy_administrator(uzytkownik):
        raise PermissionDenied(
            "Dostęp do panelu decyzji wymaga roli administratora."
        )


def _dopisz_bledy_serwisu_do_formularza(form, blad):
    """Przenosi błędy pól lub błąd ogólny z wyjątku serwisowego do formularza Django."""
    bledy_pol = getattr(blad, "bledy_pol", None) or {}
    dodano_do_pola = False
    for pole, komunikat in bledy_pol.items():
        if pole in form.fields:
            form.add_error(pole, komunikat)
            dodano_do_pola = True
    if not dodano_do_pola:
        form.add_error(None, blad.komunikat)


def strona_glowna(request):
    """Przekierowanie ze strony głównej / do katalogu zasobów (zachowuje kompatybilność ścieżek)."""
    return redirect("lista_zasobow")


def rejestracja(request):
    """
    Publiczna rejestracja zwykłego konta (PAU-04, F01).
    Nowe konto dostaje automatycznie rolę Student bez możliwości wyboru roli uprzywilejowanej.
    """
    if request.user.is_authenticated:
        return redirect("lista_zasobow")

    form = RejestracjaForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        uzytkownik = form.save()
        login(request, uzytkownik)
        messages.success(
            request,
            "Konto zostało utworzone. Zalogowano z domyślną rolą: Student.",
        )
        return redirect("lista_zasobow")

    return render(request, "registration/rejestracja.html", {"form": form})


@login_required
def lista_zasobow(request):
    """
    Katalog zasobów z filtrowaniem i orientacyjnym sprawdzaniem dostępności przedziału (PAU-03, F04, F05).
    """
    admin = czy_administrator(request.user)
    form = FiltrZasobowForm(request.GET or None, czy_admin=admin)

    baza_lokalizacji = Zasob.objects.all() if admin else Zasob.objects.filter(aktywny=True)
    dostepne_lokalizacje = (
        baza_lokalizacji.order_by("lokalizacja")
        .values_list("lokalizacja", flat=True)
        .distinct()
    )

    sprawdzono_przedzial = False
    query_terminu = ""

    if form.is_valid():
        dane = form.cleaned_data
        od = dane.get("dostepny_od")
        do = dane.get("dostepny_do")
        sprawdzono_przedzial = bool(od and do)

        zasoby = filtruj_zasoby(
            uzytkownik=request.user,
            typ=dane.get("typ") or "",
            lokalizacja=dane.get("lokalizacja") or "",
            fraza=dane.get("fraza") or "",
            stan_aktywnosci=dane.get("stan_aktywnosci") or "aktywne",
            dostepny_od=od,
            dostepny_do=do,
            tylko_wolne=bool(dane.get("tylko_wolne")),
        )

        if sprawdzono_przedzial:
            query_terminu = urlencode(
                {
                    "poczatek": timezone.localtime(od).strftime("%Y-%m-%dT%H:%M"),
                    "koniec": timezone.localtime(do).strftime("%Y-%m-%dT%H:%M"),
                }
            )
    else:
        zasoby = filtruj_zasoby(uzytkownik=request.user)

    return render(
        request,
        "katalog/zasoby.html",
        {
            "zasoby": zasoby,
            "filtr_form": form,
            "dostepne_lokalizacje": dostepne_lokalizacje,
            "sprawdzono_przedzial": sprawdzono_przedzial,
            "query_terminu": query_terminu,
        },
    )


@login_required
def szczegoly_zasobu(request, zasob_id):
    """
    Podgląd szczegółów zasobu wraz z najbliższymi zajętymi przedziałami czasu (F04, F05).
    Zwykły użytkownik widzi tylko same zajęte godziny (bez danych osobowych innych rezerwujących!).
    """
    admin = czy_administrator(request.user)
    if admin:
        zasob = get_object_or_404(Zasob, pk=zasob_id)
    else:
        zasob = get_object_or_404(Zasob, pk=zasob_id, aktywny=True)

    nadchodzace_rezerwacje = (
        Rezerwacja.objects.filter(
            zasob=zasob,
            status__in=Rezerwacja.STATUSY_BLOKUJACE,
            koniec__gt=timezone.now(),
        )
        .select_related("uzytkownik")
        .order_by("poczatek")[:25]
    )

    return render(
        request,
        "katalog/zasob_szczegoly.html",
        {
            "zasob": zasob,
            "nadchodzace_rezerwacje": nadchodzace_rezerwacje,
        },
    )


@login_required
def nowa_rezerwacja(request, zasob_id):
    """
    Tworzenie nowej rezerwacji wybranego zasobu (F06, F07, PAU-08).
    Parametry GET mogą jedynie wstępnie uzupełnić pola dat z wyszukiwarki dostępności,
    natomiast sam zapis działa wyłącznie przez POST chroniony tokenem CSRF.
    """
    zasob = get_object_or_404(Zasob, pk=zasob_id, aktywny=True)
    rezerwacja_szkic = Rezerwacja(
        zasob=zasob,
        uzytkownik=request.user,
    )

    initial = {}
    if request.method == "GET":
        if request.GET.get("poczatek"):
            initial["poczatek"] = request.GET["poczatek"]
        if request.GET.get("koniec"):
            initial["koniec"] = request.GET["koniec"]

    form = RezerwacjaForm(
        request.POST if request.method == "POST" else None,
        instance=rezerwacja_szkic,
        initial=initial,
    )

    if request.method == "POST" and form.is_valid():
        try:
            utworzona = utworz_rezerwacje(
                uzytkownik=request.user,
                zasob=zasob,
                poczatek=form.cleaned_data["poczatek"],
                koniec=form.cleaned_data["koniec"],
                cel=form.cleaned_data["cel"],
            )
        except (
            BladKolizjiTerminu,
            BladWalidacjiRezerwacji,
            BladPrzejsciowyBazy,
            BladDomenaUniBook,
        ) as blad:
            _dopisz_bledy_serwisu_do_formularza(form, blad)
        else:
            messages.success(
                request,
                f"Złożono rezerwację zasobu „{utworzona.zasob.nazwa}”. Status: Oczekująca.",
            )
            return redirect("moje_rezerwacje")

    return render(
        request,
        "katalog/rezerwacja_form.html",
        {"form": form, "zasob": zasob},
    )


@login_required
def moje_rezerwacje(request):
    """
    Lista własnych rezerwacji zalogowanego użytkownika wraz ze szczegółami decyzji i akcjami (PAU-07, F11).
    Zapytanie zawsze filtruje po `uzytkownik=request.user`.
    """
    wybrany_status = (request.GET.get("status") or "").strip()
    rezerwacje_qs = (
        Rezerwacja.objects.filter(uzytkownik=request.user)
        .select_related("zasob", "decydent")
        .annotate(
            _ma_wpis_wydania=Exists(
                ZdarzenieHistorii.objects.filter(
                    rezerwacja_id=OuterRef("pk"),
                    rodzaj_operacji=ZdarzenieHistorii.RodzajOperacji.WYDANIE_SPRZETU,
                )
            )
        )
        .order_by("-poczatek")
    )

    dozwolone_statusy = {kod for kod, _ in Rezerwacja.Status.choices}
    if wybrany_status in dozwolone_statusy:
        rezerwacje_qs = rezerwacje_qs.filter(status=wybrany_status)
    else:
        wybrany_status = ""

    rezerwacje = list(rezerwacje_qs)
    for rez in rezerwacje:
        rez.mozna_modyfikowac = czy_mozna_modyfikowac_rezerwacje(
            rez, request.user
        )
        rez.sprzet_wydany = czy_rezerwacja_wydana(rez)

    return render(
        request,
        "katalog/moje_rezerwacje.html",
        {
            "rezerwacje": rezerwacje,
            "wybrany_status": wybrany_status,
            "statusy_wyboru": Rezerwacja.Status.choices,
        },
    )


@login_required
def szczegoly_rezerwacji(request, rezerwacja_id):
    """
    Szczegóły pojedynczej rezerwacji i jej historia operacji (PAU-07, F11).
    Sprawdzamy własność po stronie serwera — podmiana ID w adresie przez obcego studenta zwraca 403.
    """
    rezerwacja = get_object_or_404(
        Rezerwacja.objects.select_related("zasob", "uzytkownik", "decydent"),
        pk=rezerwacja_id,
    )

    if rezerwacja.uzytkownik_id != request.user.id and not czy_administrator(
        request.user
    ):
        raise PermissionDenied("Nie masz dostępu do szczegółów cudzej rezerwacji.")

    historia = pobierz_historie_rezerwacji(
        rezerwacja, przegladajacy=request.user
    )
    mozna_modyfikowac = czy_mozna_modyfikowac_rezerwacje(
        rezerwacja, request.user
    )
    sprzet_wydany = czy_rezerwacja_wydana(rezerwacja)

    return render(
        request,
        "katalog/rezerwacja_szczegoly.html",
        {
            "rezerwacja": rezerwacja,
            "historia": historia,
            "mozna_modyfikowac": mozna_modyfikowac,
            "sprzet_wydany": sprzet_wydany,
        },
    )


@login_required
def edytuj_rezerwacje_widok(request, rezerwacja_id):
    """
    Edycja własnej przyszłej rezerwacji (PAU-06, F08).
    Notatka na obronę: trzymamy `oryginalna_rezerwacja` jako osobny obiekt od `instancja_formularza`,
    bo ModelForm w trakcie `is_valid()` nadpisuje pola na swoim `instance` w pamięci Pythona.
    Dzięki rozdzieleniu tych dwóch zmiennych przy błędzie kolizji szablon nadal pokazuje prawdziwy
    zapisany w bazie termin i status sprzed nieudanej próby edycji.
    """
    oryginalna_rezerwacja = get_object_or_404(
        Rezerwacja.objects.select_related("zasob", "uzytkownik", "decydent"),
        pk=rezerwacja_id,
    )

    if oryginalna_rezerwacja.uzytkownik_id != request.user.id:
        raise PermissionDenied("Nie możesz edytować cudzej rezerwacji.")

    if not czy_mozna_modyfikowac_rezerwacje(
        oryginalna_rezerwacja, request.user
    ):
        if czy_rezerwacja_wydana(oryginalna_rezerwacja):
            powod = "Nie można edytować rezerwacji po fizycznym wydaniu sprzętu."
        elif oryginalna_rezerwacja.poczatek <= timezone.now():
            powod = "Nie można edytować rezerwacji, której termin już się rozpoczął."
        else:
            powod = f"Rezerwacji w statusie „{oryginalna_rezerwacja.get_status_display()}” nie można edytować."
        messages.error(request, powod)
        return redirect("szczegoly_rezerwacji", rezerwacja_id=oryginalna_rezerwacja.pk)

    instancja_formularza = Rezerwacja.objects.select_related("zasob").get(
        pk=rezerwacja_id
    )
    form = EdycjaRezerwacjiForm(
        request.POST if request.method == "POST" else None,
        instance=instancja_formularza,
    )

    if request.method == "POST" and form.is_valid():
        try:
            zaktualizowana, ponownie_do_akceptacji = edytuj_rezerwacje(
                rezerwacja_id=oryginalna_rezerwacja.pk,
                wykonawca=request.user,
                zasob=form.cleaned_data["zasob"],
                poczatek=form.cleaned_data["poczatek"],
                koniec=form.cleaned_data["koniec"],
                cel=form.cleaned_data["cel"],
            )
        except BladUprawnienRezerwacji as blad:
            raise PermissionDenied(blad.komunikat) from blad
        except (
            BladKolizjiTerminu,
            BladWalidacjiRezerwacji,
            BladStanRezerwacji,
            BladPrzejsciowyBazy,
            BladDomenaUniBook,
        ) as blad:
            _dopisz_bledy_serwisu_do_formularza(form, blad)
        else:
            if ponownie_do_akceptacji:
                messages.warning(
                    request,
                    f"Zapisano zmiany w rezerwacji zasobu „{zaktualizowana.zasob.nazwa}”. "
                    "Ze względu na zmianę terminu lub zasobu zgłoszenie wymaga ponownego zatwierdzenia.",
                )
            else:
                messages.success(
                    request,
                    f"Zaktualizowano rezerwację zasobu „{zaktualizowana.zasob.nazwa}”.",
                )
            return redirect("moje_rezerwacje")

    return render(
        request,
        "katalog/rezerwacja_edycja.html",
        {
            "form": form,
            "rezerwacja": oryginalna_rezerwacja,
        },
    )


@login_required
@require_POST
def anuluj_rezerwacje_widok(request, rezerwacja_id):
    """
    Anulowanie własnej przyszłej rezerwacji (PAU-06, F08).
    Dekorator @require_POST blokuje zmianę stanu przez zwykły link GET (zwraca 405).
    """
    rezerwacja = get_object_or_404(Rezerwacja, pk=rezerwacja_id)
    if rezerwacja.uzytkownik_id != request.user.id:
        raise PermissionDenied("Nie możesz anulować cudzej rezerwacji.")

    try:
        anulowana = anuluj_rezerwacje(
            rezerwacja_id=rezerwacja.pk,
            wykonawca=request.user,
        )
    except BladUprawnienRezerwacji as blad:
        raise PermissionDenied(blad.komunikat) from blad
    except (BladStanRezerwacji, BladPrzejsciowyBazy, BladDomenaUniBook) as blad:
        messages.error(request, blad.komunikat)
    else:
        messages.success(
            request,
            f"Anulowano rezerwację zasobu „{anulowana.zasob.nazwa}”. Termin został zwolniony.",
        )

    return redirect("moje_rezerwacje")


@login_required
def lista_decyzji(request):
    """
    Panel administratora z listą oczekujących rezerwacji do rozpatrzenia (PAU-05, F09).
    Dodatkowo wyłapuje przyszłe rezerwacje na dezaktywowanych zasobach (reguła biznesowa nr 10).
    """
    _wymagaj_administratora(request.user)

    oczekujace = (
        Rezerwacja.objects.filter(status=Rezerwacja.Status.OCZEKUJACA)
        .select_related("zasob", "uzytkownik")
        .order_by("poczatek")
    )

    na_nieaktywnych_zasobach = (
        Rezerwacja.objects.filter(
            zasob__aktywny=False,
            status__in=Rezerwacja.STATUSY_BLOKUJACE,
            koniec__gt=timezone.now(),
        )
        .select_related("zasob", "uzytkownik")
        .order_by("poczatek")
    )

    ostatnio_rozpatrzone = (
        Rezerwacja.objects.filter(
            status__in=[
                Rezerwacja.Status.ZATWIERDZONA,
                Rezerwacja.Status.ODRZUCONA,
            ]
        )
        .select_related("zasob", "uzytkownik", "decydent")
        .order_by("-data_decyzji", "-id")[:15]
    )

    return render(
        request,
        "katalog/decyzje_lista.html",
        {
            "oczekujace": oczekujace,
            "na_nieaktywnych_zasobach": na_nieaktywnych_zasobach,
            "ostatnio_rozpatrzone": ostatnio_rozpatrzone,
        },
    )


def _pobierz_sasiednie_rezerwacje_dnia(rezerwacja):
    """Zwraca inne blokujące rezerwacje tego samego zasobu w dniu rozpatrywanego zgłoszenia."""
    start_dnia = timezone.localtime(rezerwacja.poczatek).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    koniec_dnia = start_dnia.replace(hour=23, minute=59, second=59)
    return (
        Rezerwacja.objects.filter(
            zasob=rezerwacja.zasob,
            status__in=Rezerwacja.STATUSY_BLOKUJACE,
            poczatek__lte=koniec_dnia,
            koniec__gte=start_dnia,
        )
        .exclude(pk=rezerwacja.pk)
        .select_related("uzytkownik")
        .order_by("poczatek")
    )


@login_required
def szczegoly_decyzji(request, rezerwacja_id):
    """
    Szczegółowy podgląd zgłoszenia dla administratora przed podjęciem decyzji (PAU-05, F09, F10).
    """
    _wymagaj_administratora(request.user)

    rezerwacja = get_object_or_404(
        Rezerwacja.objects.select_related("zasob", "uzytkownik", "decydent"),
        pk=rezerwacja_id,
    )
    historia = pobierz_historie_rezerwacji(
        rezerwacja, przegladajacy=request.user
    )
    odrzucenie_form = OdrzucenieRezerwacjiForm()
    sasiednie_rezerwacje = _pobierz_sasiednie_rezerwacje_dnia(rezerwacja)

    return render(
        request,
        "katalog/decyzja_szczegoly.html",
        {
            "rezerwacja": rezerwacja,
            "historia": historia,
            "odrzucenie_form": odrzucenie_form,
            "sasiednie_rezerwacje": sasiednie_rezerwacje,
        },
    )


@login_required
@require_POST
def zatwierdz_rezerwacje_widok(request, rezerwacja_id):
    """
    Zatwierdzenie oczekującej rezerwacji przez administratora (PAU-05, F09).
    Działa wyłącznie przez POST z ochroną CSRF i kontrolą roli po stronie backendu.
    """
    _wymagaj_administratora(request.user)
    get_object_or_404(Rezerwacja, pk=rezerwacja_id)

    try:
        zatwierdzona = zatwierdz_rezerwacje(
            rezerwacja_id=rezerwacja_id,
            wykonawca=request.user,
        )
    except BladUprawnienRezerwacji as blad:
        raise PermissionDenied(blad.komunikat) from blad
    except BladStanRezerwacji as blad:
        messages.warning(request, blad.komunikat)
        return redirect("szczegoly_decyzji", rezerwacja_id=rezerwacja_id)
    except (
        BladWalidacjiRezerwacji,
        BladKolizjiTerminu,
        BladPrzejsciowyBazy,
        BladDomenaUniBook,
    ) as blad:
        messages.error(request, blad.komunikat)
        return redirect("szczegoly_decyzji", rezerwacja_id=rezerwacja_id)

    messages.success(
        request,
        f"Zatwierdzono rezerwację #{zatwierdzona.pk} ({zatwierdzona.zasob.nazwa}).",
    )
    return redirect("lista_decyzji")


@login_required
@require_POST
def odrzuc_rezerwacje_widok(request, rezerwacja_id):
    """
    Odrzucenie oczekującej rezerwacji z wymaganym uzasadnieniem (PAU-05, F09, F10).
    Puste uzasadnienie zatrzymuje operację i wyświetla błąd walidacji bez zmiany statusu w bazie.
    """
    _wymagaj_administratora(request.user)

    rezerwacja = get_object_or_404(
        Rezerwacja.objects.select_related("zasob", "uzytkownik", "decydent"),
        pk=rezerwacja_id,
    )
    odrzucenie_form = OdrzucenieRezerwacjiForm(request.POST)

    if not odrzucenie_form.is_valid():
        historia = pobierz_historie_rezerwacji(
            rezerwacja, przegladajacy=request.user
        )
        messages.error(
            request,
            "Nie odrzucono rezerwacji — podanie uzasadnienia jest wymagane.",
        )
        return render(
            request,
            "katalog/decyzja_szczegoly.html",
            {
                "rezerwacja": rezerwacja,
                "historia": historia,
                "odrzucenie_form": odrzucenie_form,
                "sasiednie_rezerwacje": _pobierz_sasiednie_rezerwacje_dnia(
                    rezerwacja
                ),
            },
        )

    try:
        odrzucona = odrzuc_rezerwacje(
            rezerwacja_id=rezerwacja.pk,
            wykonawca=request.user,
            uzasadnienie=odrzucenie_form.cleaned_data["uzasadnienie"],
        )
    except BladUprawnienRezerwacji as blad:
        raise PermissionDenied(blad.komunikat) from blad
    except BladStanRezerwacji as blad:
        messages.warning(request, blad.komunikat)
        return redirect("szczegoly_decyzji", rezerwacja_id=rezerwacja.pk)
    except (
        BladWalidacjiRezerwacji,
        BladPrzejsciowyBazy,
        BladDomenaUniBook,
    ) as blad:
        messages.error(request, blad.komunikat)
        return redirect("szczegoly_decyzji", rezerwacja_id=rezerwacja.pk)

    messages.success(
        request,
        f"Odrzucono rezerwację #{odrzucona.pk} ({odrzucona.zasob.nazwa}). Termin został zwolniony.",
    )
    return redirect("lista_decyzji")