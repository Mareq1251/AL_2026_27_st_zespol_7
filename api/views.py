import random
import time

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Exists, OuterRef
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from katalog.historia import pobierz_historie_rezerwacji, zarejestruj_zdarzenie
from katalog.models import Rezerwacja, Zasob, ZdarzenieHistorii
from katalog.roles import czy_administrator, czy_obsluga
from katalog.services import (
    BladPrzejsciowyBazy,
    BladWalidacjiRezerwacji,
    anuluj_rezerwacje,
    czy_blad_deadlock,
    edytuj_rezerwacje,
    filtruj_zasoby,
    odrzuc_rezerwacje,
    utworz_rezerwacje,
    zatwierdz_rezerwacje,
    znajdz_kolidujace_rezerwacje,
)

from .auth_serializers import BladOdpowiedzSerializer
from .fields import parsuj_bool_query, parsuj_date_iso_query, parsuj_id_query
from .pagination import UniBookPageNumberPagination, stronicowana_odpowiedz
from .permissions import CzyAdministratorAPI, CzyAktywnyZalogowany
from .serializers import (
    DostepnoscOdpowiedzSerializer,
    OdrzucenieDecyzjaSerializer,
    RezerwacjaEdycjaOdpowiedzSerializer,
    RezerwacjaEdycjaSerializer,
    RezerwacjaSerializer,
    RezerwacjaUtworzSerializer,
    ZasobListaSerializer,
    ZasobSzczegolySerializer,
    ZasobZapisOdpowiedzSerializer,
    ZasobZapisSerializer,
    ZdarzenieHistoriiSerializer,
)

DOZWOLONE_SORTOWANIE_ZASOBOW = {
    "nazwa",
    "-nazwa",
    "lokalizacja",
    "-lokalizacja",
    "typ",
    "-typ",
}

DOZWOLONE_SORTOWANIE_REZERWACJI = {
    "poczatek",
    "-poczatek",
    "utworzono",
    "-utworzono",
}


def _oznacz_wydania_w_qs(qs):
    """Dodaje adnotację `_ma_wpis_wydania`, aby uniknąć zapytań N+1 przy serializacji list."""
    return qs.annotate(
        _ma_wpis_wydania=Exists(
            ZdarzenieHistorii.objects.filter(
                rezerwacja_id=OuterRef("pk"),
                rodzaj_operacji=ZdarzenieHistorii.RodzajOperacji.WYDANIE_SPRZETU,
            )
        )
    )


def _paginuj_odpowiedz(request, queryset, serializer_cls, *, context=None):
    paginator = UniBookPageNumberPagination()
    strona = paginator.paginate_queryset(queryset, request)
    ctx = {"request": request}
    if context:
        ctx.update(context)
    serializer = serializer_cls(strona, many=True, context=ctx)
    return paginator.get_paginated_response(serializer.data)


def _wykonaj_patch_rezerwacji_atomowo(
    *, rezerwacja_id, wykonawca, dane, max_prob=3, backoff_sekundy=0.03
):
    """
    Odczytuje pominięte pola częściowego PATCH pod blokadą wiersza `select_for_update()`
    w tej samej transakcji co `edytuj_rezerwacje`, eliminując nadpisanie zmian z równoczesnej
    edycji oraz ponawiając całą transakcję przy zakleszczeniu PostgreSQL (40P01).
    """
    for proba in range(1, max_prob + 1):
        try:
            with transaction.atomic():
                rezerwacja = get_object_or_404(
                    Rezerwacja.objects.select_for_update(of=("self",)).select_related(
                        "zasob", "uzytkownik"
                    ),
                    pk=rezerwacja_id,
                )
                if rezerwacja.uzytkownik_id != wykonawca.id:
                    raise PermissionDenied(
                        "Nie masz uprawnień do edycji cudzej rezerwacji."
                    )

                if "zasob_id" in dane:
                    zasob_docelowy = Zasob.objects.filter(
                        pk=dane["zasob_id"]
                    ).first()
                    if zasob_docelowy is None:
                        raise BladWalidacjiRezerwacji(
                            "Wybrany zasób nie istnieje.",
                            bledy_pol={
                                "zasob_id": "Nie znaleziono zasobu o podanym identyfikatorze."
                            },
                        )
                else:
                    zasob_docelowy = rezerwacja.zasob

                return edytuj_rezerwacje(
                    rezerwacja_id=rezerwacja.pk,
                    wykonawca=wykonawca,
                    zasob=zasob_docelowy,
                    poczatek=dane.get("poczatek", rezerwacja.poczatek),
                    koniec=dane.get("koniec", rezerwacja.koniec),
                    cel=dane.get("cel", rezerwacja.cel),
                )
        except BladPrzejsciowyBazy as blad:
            if not czy_blad_deadlock(blad) or proba >= max_prob:
                raise
            opoznienie = backoff_sekundy * proba + random.uniform(0.005, 0.025)
            time.sleep(opoznienie)


class ZasobyListaAPIView(APIView):
    """Katalog zasobów z filtrami, sprawdzaniem dostępności oraz dodawaniem zasobu przez administratora."""

    permission_classes = [CzyAktywnyZalogowany]

    @extend_schema(
        operation_id="zasoby_list",
        tags=["Katalog zasobów"],
        summary="Lista zasobów z filtrami i orientacyjną dostępnością",
        parameters=[
            OpenApiParameter("typ", OpenApiTypes.STR, description="SALA lub SPRZET"),
            OpenApiParameter("lokalizacja", OpenApiTypes.STR),
            OpenApiParameter("fraza", OpenApiTypes.STR),
            OpenApiParameter(
                "stan_aktywnosci",
                OpenApiTypes.STR,
                description="aktywne | nieaktywne | wszystkie (wyłącznie administrator)",
            ),
            OpenApiParameter("dostepny_od", OpenApiTypes.DATETIME),
            OpenApiParameter("dostepny_do", OpenApiTypes.DATETIME),
            OpenApiParameter("tylko_wolne", OpenApiTypes.BOOL),
            OpenApiParameter(
                "ordering",
                OpenApiTypes.STR,
                description="nazwa, -nazwa, lokalizacja, -lokalizacja, typ, -typ",
            ),
            OpenApiParameter("page", OpenApiTypes.INT),
            OpenApiParameter("page_size", OpenApiTypes.INT),
        ],
        responses={
            200: stronicowana_odpowiedz("ZasobyListaStrona", ZasobListaSerializer),
            400: BladOdpowiedzSerializer,
            401: BladOdpowiedzSerializer,
            403: BladOdpowiedzSerializer,
        },
    )
    def get(self, request):
        typ = (request.query_params.get("typ") or "").strip()
        if typ and typ not in Zasob.Typ.values:
            raise BladWalidacjiRezerwacji(
                "Niepoprawny parametr typu zasobu.",
                bledy_pol={"typ": "Dozwolone wartości to SALA lub SPRZET."},
            )

        stan_aktywnosci = (
            request.query_params.get("stan_aktywnosci") or "aktywne"
        ).strip()
        if stan_aktywnosci not in ("aktywne", "nieaktywne", "wszystkie"):
            raise BladWalidacjiRezerwacji(
                "Niepoprawny parametr stanu aktywności.",
                bledy_pol={
                    "stan_aktywnosci": "Dozwolone wartości to aktywne, nieaktywne lub wszystkie."
                },
            )

        dostepny_od = parsuj_date_iso_query(
            request.query_params.get("dostepny_od"), "dostepny_od"
        )
        dostepny_do = parsuj_date_iso_query(
            request.query_params.get("dostepny_do"), "dostepny_do"
        )
        if bool(dostepny_od) != bool(dostepny_do):
            brakujace = "dostepny_do" if dostepny_od else "dostepny_od"
            raise BladWalidacjiRezerwacji(
                "Aby sprawdzić dostępność, podaj jednocześnie parametry dostepny_od i dostepny_do.",
                bledy_pol={brakujace: "Uzupełnij brakującą granicę przedziału."},
            )
        if dostepny_od and dostepny_do and dostepny_od >= dostepny_do:
            raise BladWalidacjiRezerwacji(
                "Koniec sprawdzanego przedziału musi być późniejszy od początku.",
                bledy_pol={
                    "dostepny_do": "Data zakończenia musi być późniejsza niż data rozpoczęcia."
                },
            )

        tylko_wolne = parsuj_bool_query(
            request.query_params.get("tylko_wolne"), domyslna=False
        )
        if tylko_wolne is None:
            raise BladWalidacjiRezerwacji(
                "Niepoprawna wartość logiczna parametru tylko_wolne.",
                bledy_pol={"tylko_wolne": "Użyj wartości true lub false."},
            )
        if tylko_wolne and not (dostepny_od and dostepny_do):
            raise BladWalidacjiRezerwacji(
                "Parametr tylko_wolne=true wymaga podania przedziału dostepny_od i dostepny_do.",
                bledy_pol={
                    "tylko_wolne": "Podaj jednocześnie parametry dostepny_od i dostepny_do."
                },
            )

        ordering = (request.query_params.get("ordering") or "").strip()
        if ordering and ordering not in DOZWOLONE_SORTOWANIE_ZASOBOW:
            raise BladWalidacjiRezerwacji(
                "Niepoprawny parametr sortowania.",
                bledy_pol={
                    "ordering": (
                        "Dozwolone sortowanie: nazwa, -nazwa, lokalizacja, "
                        "-lokalizacja, typ, -typ."
                    )
                },
            )

        zasoby = filtruj_zasoby(
            uzytkownik=request.user,
            typ=typ,
            lokalizacja=request.query_params.get("lokalizacja") or "",
            fraza=request.query_params.get("fraza") or "",
            stan_aktywnosci=stan_aktywnosci,
            dostepny_od=dostepny_od,
            dostepny_do=dostepny_do,
            tylko_wolne=tylko_wolne,
        )
        if ordering:
            zasoby = zasoby.order_by(ordering, "id")

        return _paginuj_odpowiedz(request, zasoby, ZasobListaSerializer)

    @extend_schema(
        tags=["Katalog zasobów"],
        summary="Dodanie nowego zasobu (administrator)",
        request=ZasobZapisSerializer,
        responses={
            201: ZasobListaSerializer,
            400: BladOdpowiedzSerializer,
            401: BladOdpowiedzSerializer,
            403: BladOdpowiedzSerializer,
        },
    )
    def post(self, request):
        if not czy_administrator(request.user):
            raise PermissionDenied(
                "Dodawanie zasobów wymaga roli administratora."
            )

        serializer = ZasobZapisSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            zasob = serializer.save()
            zarejestruj_zdarzenie(
                rodzaj_operacji=ZdarzenieHistorii.RodzajOperacji.ZMIANA_ZASOBU,
                wykonawca=request.user,
                zasob=zasob,
                opis=f"Dodano nowy zasób „{zasob.nazwa}” ({zasob.get_typ_display()}) przez API.",
            )

        return Response(
            ZasobListaSerializer(zasob, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )


class ZasobSzczegolyAPIView(APIView):
    """Szczegóły zasobu (GET) oraz edycja / dezaktywacja zasobu przez administratora (PATCH)."""

    permission_classes = [CzyAktywnyZalogowany]

    @extend_schema(
        tags=["Katalog zasobów"],
        summary="Szczegóły zasobu i nadchodzące zajęte przedziały",
        responses={
            200: ZasobSzczegolySerializer,
            401: BladOdpowiedzSerializer,
            403: BladOdpowiedzSerializer,
            404: BladOdpowiedzSerializer,
        },
    )
    def get(self, request, zasob_id):
        if czy_administrator(request.user):
            zasob = get_object_or_404(Zasob, pk=zasob_id)
        else:
            zasob = get_object_or_404(Zasob, pk=zasob_id, aktywny=True)

        nadchodzace = list(
            Rezerwacja.objects.filter(
                zasob=zasob,
                status__in=Rezerwacja.STATUSY_BLOKUJACE,
                koniec__gt=timezone.now(),
            )
            .select_related("uzytkownik")
            .order_by("poczatek")[:25]
        )

        serializer = ZasobSzczegolySerializer(
            zasob,
            context={
                "request": request,
                "nadchodzace_rezerwacje": nadchodzace,
            },
        )
        return Response(serializer.data, status=status.HTTP_200_OK)

    @extend_schema(
        tags=["Katalog zasobów"],
        summary="Edycja lub dezaktywacja zasobu (administrator)",
        request=ZasobZapisSerializer,
        responses={
            200: ZasobZapisOdpowiedzSerializer,
            400: BladOdpowiedzSerializer,
            401: BladOdpowiedzSerializer,
            403: BladOdpowiedzSerializer,
            404: BladOdpowiedzSerializer,
        },
    )
    def patch(self, request, zasob_id):
        if not czy_administrator(request.user):
            raise PermissionDenied(
                "Edycja i dezaktywacja zasobów wymaga roli administratora."
            )

        ostrzezenie = None
        with transaction.atomic():
            zasob = get_object_or_404(
                Zasob.objects.select_for_update(), pk=zasob_id
            )
            byl_aktywny = zasob.aktywny

            serializer = ZasobZapisSerializer(
                zasob, data=request.data, partial=True
            )
            serializer.is_valid(raise_exception=True)
            zasob = serializer.save()

            if byl_aktywny and not zasob.aktywny:
                opis = f"Dezaktywowano zasób „{zasob.nazwa}” przez API."
                liczba_przyszlych = Rezerwacja.objects.filter(
                    zasob=zasob,
                    status__in=Rezerwacja.STATUSY_BLOKUJACE,
                    koniec__gt=timezone.now(),
                ).count()
                if liczba_przyszlych > 0:
                    ostrzezenie = {
                        "liczba": liczba_przyszlych,
                        "komunikat": (
                            f"Uwaga: dezaktywowany zasób ma {liczba_przyszlych} przyszłych "
                            "rezerwacji (oczekujących lub zatwierdzonych) wymagających rozstrzygnięcia."
                        ),
                    }
            elif not byl_aktywny and zasob.aktywny:
                opis = f"Przywrócono aktywność zasobu „{zasob.nazwa}” przez API."
            else:
                opis = f"Zaktualizowano dane zasobu „{zasob.nazwa}” przez API."

            zarejestruj_zdarzenie(
                rodzaj_operacji=ZdarzenieHistorii.RodzajOperacji.ZMIANA_ZASOBU,
                wykonawca=request.user,
                zasob=zasob,
                opis=opis,
            )

        dane = ZasobListaSerializer(zasob, context={"request": request}).data
        dane["ostrzezenie_przyszle_rezerwacje"] = ostrzezenie
        return Response(dane, status=status.HTTP_200_OK)


class ZasobDostepnoscAPIView(APIView):
    """Orientacyjne sprawdzenie dostępności wybranego zasobu w przedziale [od, do) (F05)."""

    permission_classes = [CzyAktywnyZalogowany]

    @extend_schema(
        tags=["Katalog zasobów"],
        summary="Sprawdzenie dostępności zasobu w przedziale czasu",
        parameters=[
            OpenApiParameter("od", OpenApiTypes.DATETIME, required=True),
            OpenApiParameter("do", OpenApiTypes.DATETIME, required=True),
        ],
        responses={
            200: DostepnoscOdpowiedzSerializer,
            400: BladOdpowiedzSerializer,
            401: BladOdpowiedzSerializer,
            403: BladOdpowiedzSerializer,
            404: BladOdpowiedzSerializer,
        },
    )
    def get(self, request, zasob_id):
        if czy_administrator(request.user):
            zasob = get_object_or_404(Zasob, pk=zasob_id)
        else:
            zasob = get_object_or_404(Zasob, pk=zasob_id, aktywny=True)

        od = parsuj_date_iso_query(request.query_params.get("od"), "od")
        do = parsuj_date_iso_query(request.query_params.get("do"), "do")
        bledy = {}
        if not od:
            bledy["od"] = "Podaj początek przedziału w formacie ISO 8601 ze strefą."
        if not do:
            bledy["do"] = "Podaj koniec przedziału w formacie ISO 8601 ze strefą."
        if bledy:
            raise BladWalidacjiRezerwacji(
                "Wymagane są parametry od oraz do.", bledy_pol=bledy
            )
        if od >= do:
            raise BladWalidacjiRezerwacji(
                "Koniec sprawdzanego przedziału musi być późniejszy od początku.",
                bledy_pol={
                    "do": "Data zakończenia musi być późniejsza niż data rozpoczęcia."
                },
            )

        kolidujace = list(
            znajdz_kolidujace_rezerwacje(
                zasob=zasob,
                poczatek=od,
                koniec=do,
            ).select_related("uzytkownik")
        )
        admin = czy_administrator(request.user)
        przedzialy = []
        for rez in kolidujace:
            element = {
                "poczatek": rez.poczatek,
                "koniec": rez.koniec,
                "status": rez.status,
            }
            if admin:
                element["rezerwacja_id"] = rez.pk
                element["uzytkownik_username"] = rez.uzytkownik.username
            przedzialy.append(element)

        odpowiedz = {
            "zasob_id": zasob.pk,
            "zasob_nazwa": zasob.nazwa,
            "zasob_aktywny": zasob.aktywny,
            "od": od,
            "do": do,
            "dostepny": bool(zasob.aktywny and not kolidujace),
            "charakter_orientacyjny": True,
            "komunikat": (
                "Wynik ma charakter orientacyjny. Ostateczna weryfikacja kolizji "
                "następuje w bazie PostgreSQL podczas zapisu."
            ),
            "kolidujace_przedzialy": przedzialy,
        }
        return Response(
            DostepnoscOdpowiedzSerializer(odpowiedz).data,
            status=status.HTTP_200_OK,
        )


class RezerwacjeListaAPIView(APIView):
    """Lista rezerwacji filtrowana według uprawnień oraz tworzenie nowej rezerwacji (MD-04)."""

    permission_classes = [CzyAktywnyZalogowany]

    @extend_schema(
        operation_id="rezerwacje_list",
        tags=["Rezerwacje"],
        summary="Lista rezerwacji (własnych lub wszystkich dla administratora)",
        parameters=[
            OpenApiParameter("status", OpenApiTypes.STR),
            OpenApiParameter("zasob_id", OpenApiTypes.INT),
            OpenApiParameter("uzytkownik_id", OpenApiTypes.INT, description="Tylko administrator"),
            OpenApiParameter("tylko_moje", OpenApiTypes.BOOL),
            OpenApiParameter("od", OpenApiTypes.DATETIME),
            OpenApiParameter("do", OpenApiTypes.DATETIME),
            OpenApiParameter("ordering", OpenApiTypes.STR),
            OpenApiParameter("page", OpenApiTypes.INT),
            OpenApiParameter("page_size", OpenApiTypes.INT),
        ],
        responses={
            200: stronicowana_odpowiedz("RezerwacjeListaStrona", RezerwacjaSerializer),
            400: BladOdpowiedzSerializer,
            401: BladOdpowiedzSerializer,
            403: BladOdpowiedzSerializer,
        },
    )
    def get(self, request):
        admin = czy_administrator(request.user)
        qs = _oznacz_wydania_w_qs(
            Rezerwacja.objects.select_related("zasob", "uzytkownik", "decydent")
        )

        tylko_moje = parsuj_bool_query(
            request.query_params.get("tylko_moje"), domyslna=False
        )
        if tylko_moje is None:
            raise BladWalidacjiRezerwacji(
                "Niepoprawna wartość logiczna parametru tylko_moje.",
                bledy_pol={"tylko_moje": "Użyj wartości true lub false."},
            )

        if not admin or tylko_moje:
            qs = qs.filter(uzytkownik=request.user)
        else:
            uzytkownik_id = parsuj_id_query(
                request.query_params.get("uzytkownik_id"),
                "uzytkownik_id",
                "Niepoprawny identyfikator użytkownika.",
            )
            if uzytkownik_id is not None:
                qs = qs.filter(uzytkownik_id=uzytkownik_id)

        wybrany_status = (request.query_params.get("status") or "").strip()
        if wybrany_status:
            if wybrany_status not in Rezerwacja.Status.values:
                raise BladWalidacjiRezerwacji(
                    "Niepoprawny status rezerwacji.",
                    bledy_pol={
                        "status": f"Dozwolone statusy: {', '.join(Rezerwacja.Status.values)}."
                    },
                )
            qs = qs.filter(status=wybrany_status)

        zasob_id = parsuj_id_query(
            request.query_params.get("zasob_id"),
            "zasob_id",
            "Niepoprawny identyfikator zasobu.",
        )
        if zasob_id is not None:
            qs = qs.filter(zasob_id=zasob_id)

        od = parsuj_date_iso_query(request.query_params.get("od"), "od")
        do = parsuj_date_iso_query(request.query_params.get("do"), "do")
        if od and do and od >= do:
            raise BladWalidacjiRezerwacji(
                "Parametr do musi być późniejszy niż od.",
                bledy_pol={"do": "Koniec przedziału musi być późniejszy od początku."},
            )
        if od:
            qs = qs.filter(koniec__gt=od)
        if do:
            qs = qs.filter(poczatek__lt=do)

        ordering = (request.query_params.get("ordering") or "-poczatek").strip()
        if ordering not in DOZWOLONE_SORTOWANIE_REZERWACJI:
            raise BladWalidacjiRezerwacji(
                "Niepoprawny parametr sortowania.",
                bledy_pol={
                    "ordering": "Dozwolone sortowanie: poczatek, -poczatek, utworzono, -utworzono."
                },
            )
        qs = qs.order_by(ordering, "-id")

        return _paginuj_odpowiedz(request, qs, RezerwacjaSerializer)

    @extend_schema(
        tags=["Rezerwacje"],
        summary="Utworzenie nowej rezerwacji (status OCZEKUJACA)",
        request=RezerwacjaUtworzSerializer,
        responses={
            201: RezerwacjaSerializer,
            400: BladOdpowiedzSerializer,
            401: BladOdpowiedzSerializer,
            403: BladOdpowiedzSerializer,
            409: BladOdpowiedzSerializer,
            503: BladOdpowiedzSerializer,
        },
    )
    def post(self, request):
        serializer = RezerwacjaUtworzSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        zasob = Zasob.objects.filter(
            pk=serializer.validated_data["zasob_id"]
        ).first()
        if zasob is None:
            raise BladWalidacjiRezerwacji(
                "Wybrany zasób nie istnieje.",
                bledy_pol={"zasob_id": "Nie znaleziono zasobu o podanym identyfikatorze."},
            )

        utworzona = utworz_rezerwacje(
            uzytkownik=request.user,
            zasob=zasob,
            poczatek=serializer.validated_data["poczatek"],
            koniec=serializer.validated_data["koniec"],
            cel=serializer.validated_data["cel"],
        )
        return Response(
            RezerwacjaSerializer(utworzona, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )


class RezerwacjaSzczegolyAPIView(APIView):
    """Szczegóły rezerwacji (GET) oraz edycja własnej przyszłej rezerwacji (PATCH)."""

    permission_classes = [CzyAktywnyZalogowany]

    @extend_schema(
        tags=["Rezerwacje"],
        summary="Szczegóły rezerwacji",
        responses={
            200: RezerwacjaSerializer,
            401: BladOdpowiedzSerializer,
            403: BladOdpowiedzSerializer,
            404: BladOdpowiedzSerializer,
        },
    )
    def get(self, request, rezerwacja_id):
        rezerwacja = get_object_or_404(
            Rezerwacja.objects.select_related("zasob", "uzytkownik", "decydent"),
            pk=rezerwacja_id,
        )
        ma_dostep = (
            rezerwacja.uzytkownik_id == request.user.id
            or czy_administrator(request.user)
            or (
                czy_obsluga(request.user)
                and rezerwacja.zasob.typ == Zasob.Typ.SPRZET
            )
        )
        if not ma_dostep:
            raise PermissionDenied(
                "Nie masz dostępu do szczegółów cudzej rezerwacji."
            )

        return Response(
            RezerwacjaSerializer(rezerwacja, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        tags=["Rezerwacje"],
        summary="Edycja własnej przyszłej rezerwacji",
        request=RezerwacjaEdycjaSerializer,
        responses={
            200: RezerwacjaEdycjaOdpowiedzSerializer,
            400: BladOdpowiedzSerializer,
            401: BladOdpowiedzSerializer,
            403: BladOdpowiedzSerializer,
            404: BladOdpowiedzSerializer,
            409: BladOdpowiedzSerializer,
            503: BladOdpowiedzSerializer,
        },
    )
    def patch(self, request, rezerwacja_id):
        istniejaca = get_object_or_404(
            Rezerwacja.objects.only("id", "uzytkownik_id"),
            pk=rezerwacja_id,
        )
        if istniejaca.uzytkownik_id != request.user.id:
            raise PermissionDenied("Nie masz uprawnień do edycji cudzej rezerwacji.")

        serializer = RezerwacjaEdycjaSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        dane = serializer.validated_data

        zaktualizowana, ponownie_do_akceptacji = _wykonaj_patch_rezerwacji_atomowo(
            rezerwacja_id=rezerwacja_id,
            wykonawca=request.user,
            dane=dane,
        )
        odpowiedz = RezerwacjaSerializer(
            zaktualizowana, context={"request": request}
        ).data
        odpowiedz["wymaga_ponownego_zatwierdzenia"] = ponownie_do_akceptacji
        return Response(odpowiedz, status=status.HTTP_200_OK)


class RezerwacjaAnulujAPIView(APIView):
    """Anulowanie własnej przyszłej rezerwacji (MD-04, F08)."""

    permission_classes = [CzyAktywnyZalogowany]

    @extend_schema(
        tags=["Rezerwacje"],
        summary="Anulowanie własnej rezerwacji",
        request=None,
        responses={
            200: RezerwacjaSerializer,
            401: BladOdpowiedzSerializer,
            403: BladOdpowiedzSerializer,
            404: BladOdpowiedzSerializer,
            409: BladOdpowiedzSerializer,
            503: BladOdpowiedzSerializer,
        },
    )
    def post(self, request, rezerwacja_id):
        get_object_or_404(Rezerwacja, pk=rezerwacja_id)
        anulowana = anuluj_rezerwacje(
            rezerwacja_id=rezerwacja_id,
            wykonawca=request.user,
        )
        return Response(
            RezerwacjaSerializer(anulowana, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )


class RezerwacjaHistoriaAPIView(APIView):
    """Historia zdarzeń pojedynczej rezerwacji z weryfikacją uprawnień (MD-04, F11)."""

    permission_classes = [CzyAktywnyZalogowany]

    @extend_schema(
        tags=["Rezerwacje"],
        summary="Historia zdarzeń wybranej rezerwacji",
        responses={
            200: stronicowana_odpowiedz(
                "RezerwacjaHistoriaStrona", ZdarzenieHistoriiSerializer
            ),
            401: BladOdpowiedzSerializer,
            403: BladOdpowiedzSerializer,
            404: BladOdpowiedzSerializer,
        },
    )
    def get(self, request, rezerwacja_id):
        rezerwacja = get_object_or_404(
            Rezerwacja.objects.select_related("zasob", "uzytkownik"),
            pk=rezerwacja_id,
        )
        zdarzenia = pobierz_historie_rezerwacji(
            rezerwacja, przegladajacy=request.user
        )
        return _paginuj_odpowiedz(request, zdarzenia, ZdarzenieHistoriiSerializer)


class DecyzjeListaAPIView(APIView):
    """Kolejka rezerwacji do rozpatrzenia przez administratora (MD-05, F09)."""

    permission_classes = [CzyAdministratorAPI]

    @extend_schema(
        tags=["Decyzje administratora"],
        summary="Lista rezerwacji do decyzji (domyślnie OCZEKUJACA)",
        parameters=[
            OpenApiParameter(
                "status",
                OpenApiTypes.STR,
                description="OCZEKUJACA (domyślnie), ZATWIERDZONA, ODRZUCONA, ANULOWANA lub wszystkie",
            ),
            OpenApiParameter("tylko_nieaktywne_zasoby", OpenApiTypes.BOOL),
            OpenApiParameter("zasob_id", OpenApiTypes.INT),
            OpenApiParameter("ordering", OpenApiTypes.STR),
            OpenApiParameter("page", OpenApiTypes.INT),
            OpenApiParameter("page_size", OpenApiTypes.INT),
        ],
        responses={
            200: stronicowana_odpowiedz("DecyzjeListaStrona", RezerwacjaSerializer),
            400: BladOdpowiedzSerializer,
            401: BladOdpowiedzSerializer,
            403: BladOdpowiedzSerializer,
        },
    )
    def get(self, request):
        qs = _oznacz_wydania_w_qs(
            Rezerwacja.objects.select_related("zasob", "uzytkownik", "decydent")
        )

        tylko_nieaktywne = parsuj_bool_query(
            request.query_params.get("tylko_nieaktywne_zasoby"), domyslna=False
        )
        if tylko_nieaktywne is None:
            raise BladWalidacjiRezerwacji(
                "Niepoprawna wartość parametru tylko_nieaktywne_zasoby.",
                bledy_pol={
                    "tylko_nieaktywne_zasoby": "Użyj wartości true lub false."
                },
            )

        surowy_status = (request.query_params.get("status") or "").strip()
        if surowy_status and surowy_status != "wszystkie":
            if surowy_status not in Rezerwacja.Status.values:
                raise BladWalidacjiRezerwacji(
                    "Niepoprawny filtr statusu.",
                    bledy_pol={
                        "status": (
                            "Dozwolone: OCZEKUJACA, ZATWIERDZONA, "
                            "ODRZUCONA, ANULOWANA lub wszystkie."
                        )
                    },
                )

        if tylko_nieaktywne:
            qs = qs.filter(
                zasob__aktywny=False,
                koniec__gt=timezone.now(),
            )
            if surowy_status:
                if surowy_status != "wszystkie":
                    qs = qs.filter(status=surowy_status)
            else:
                qs = qs.filter(status__in=Rezerwacja.STATUSY_BLOKUJACE)
        else:
            wybrany_status = surowy_status or Rezerwacja.Status.OCZEKUJACA
            if wybrany_status != "wszystkie":
                qs = qs.filter(status=wybrany_status)

        zasob_id = parsuj_id_query(
            request.query_params.get("zasob_id"),
            "zasob_id",
            "Niepoprawny identyfikator zasobu.",
        )
        if zasob_id is not None:
            qs = qs.filter(zasob_id=zasob_id)

        ordering = (request.query_params.get("ordering") or "poczatek").strip()
        if ordering not in DOZWOLONE_SORTOWANIE_REZERWACJI:
            raise BladWalidacjiRezerwacji(
                "Niepoprawny parametr sortowania.",
                bledy_pol={
                    "ordering": "Dozwolone sortowanie: poczatek, -poczatek, utworzono, -utworzono."
                },
            )
        qs = qs.order_by(ordering, "id")

        return _paginuj_odpowiedz(request, qs, RezerwacjaSerializer)


class RezerwacjaZatwierdzAPIView(APIView):
    """Zatwierdzenie oczekującej rezerwacji przez administratora (MD-05, F09)."""

    permission_classes = [CzyAdministratorAPI]

    @extend_schema(
        tags=["Decyzje administratora"],
        summary="Zatwierdzenie oczekującej rezerwacji",
        request=None,
        responses={
            200: RezerwacjaSerializer,
            400: BladOdpowiedzSerializer,
            401: BladOdpowiedzSerializer,
            403: BladOdpowiedzSerializer,
            404: BladOdpowiedzSerializer,
            409: BladOdpowiedzSerializer,
            503: BladOdpowiedzSerializer,
        },
    )
    def post(self, request, rezerwacja_id):
        get_object_or_404(Rezerwacja, pk=rezerwacja_id)
        zatwierdzona = zatwierdz_rezerwacje(
            rezerwacja_id=rezerwacja_id,
            wykonawca=request.user,
        )
        return Response(
            RezerwacjaSerializer(zatwierdzona, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )


class RezerwacjaOdrzucAPIView(APIView):
    """Odrzucenie oczekującej rezerwacji z obowiązkowym uzasadnieniem (MD-05, F09, F10)."""

    permission_classes = [CzyAdministratorAPI]

    @extend_schema(
        tags=["Decyzje administratora"],
        summary="Odrzucenie oczekującej rezerwacji z uzasadnieniem",
        request=OdrzucenieDecyzjaSerializer,
        responses={
            200: RezerwacjaSerializer,
            400: BladOdpowiedzSerializer,
            401: BladOdpowiedzSerializer,
            403: BladOdpowiedzSerializer,
            404: BladOdpowiedzSerializer,
            409: BladOdpowiedzSerializer,
            503: BladOdpowiedzSerializer,
        },
    )
    def post(self, request, rezerwacja_id):
        get_object_or_404(Rezerwacja, pk=rezerwacja_id)
        serializer = OdrzucenieDecyzjaSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        odrzucona = odrzuc_rezerwacje(
            rezerwacja_id=rezerwacja_id,
            wykonawca=request.user,
            uzasadnienie=serializer.validated_data["uzasadnienie"],
        )
        return Response(
            RezerwacjaSerializer(odrzucona, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )
