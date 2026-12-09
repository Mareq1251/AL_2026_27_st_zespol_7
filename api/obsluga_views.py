from django.db.models import Exists, OuterRef, Q
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import serializers, status
from rest_framework.views import APIView

from katalog.models import Rezerwacja, Zasob, ZdarzenieHistorii
from katalog.roles import czy_administrator, czy_obsluga
from katalog.services import (
    BladStanRezerwacji,
    BladWalidacjiRezerwacji,
    czy_rezerwacja_wydana,
)

from .auth_serializers import BladOdpowiedzSerializer, UzytkownikSkrotSerializer
from .fields import parsuj_bool_query, parsuj_date_iso_query, parsuj_id_query
from .pagination import stronicowana_odpowiedz
from .permissions import CzyAktywnyZalogowany, CzyObslugaLubAdministratorAPI
from .serializers import (
    ZasobSkrotSerializer,
    ZdarzenieHistoriiSerializer,
    wyciagnij_szczegoly_zasobu,
)
from .views import _oznacz_wydania_w_qs, _paginuj_odpowiedz
from .wypozyczenia_adapter import (
    pobierz_id_wypozyczenia_rezerwacji,
    pobierz_liste_wypozyczen,
    pobierz_szczegoly_wypozyczenia,
    wykonaj_wydanie_sprzetu,
    wykonaj_zwrot_sprzetu,
)

DOZWOLONE_SORTOWANIE_OBSLUGI = {"poczatek", "-poczatek", "koniec", "-koniec"}
DOZWOLONE_SORTOWANIE_HISTORII = {"czas", "-czas"}
DOZWOLONE_STANY_WYPOZYCZEN = {"otwarte", "opoznione", "zwrocone", "wszystkie"}


class RezerwacjaObslugiSerializer(serializers.ModelSerializer):
    """Widok zatwierdzonej rezerwacji sprzętu przygotowany pod ekran obsługi desktopu."""

    zasob = ZasobSkrotSerializer(read_only=True)
    egzemplarz_sprzetu = serializers.SerializerMethodField()
    uzytkownik = UzytkownikSkrotSerializer(read_only=True)
    status_etykieta = serializers.CharField(
        source="get_status_display", read_only=True
    )
    sprzet_wydany = serializers.SerializerMethodField()
    wypozyczenie_id = serializers.SerializerMethodField()

    class Meta:
        model = Rezerwacja
        fields = [
            "id",
            "zasob",
            "egzemplarz_sprzetu",
            "uzytkownik",
            "poczatek",
            "koniec",
            "cel",
            "status",
            "status_etykieta",
            "sprzet_wydany",
            "wypozyczenie_id",
        ]
        read_only_fields = fields

    @extend_schema_field(serializers.DictField(allow_null=True))
    def get_egzemplarz_sprzetu(self, obj):
        return wyciagnij_szczegoly_zasobu(obj.zasob)

    @extend_schema_field(serializers.BooleanField())
    def get_sprzet_wydany(self, obj):
        return czy_rezerwacja_wydana(obj)

    @extend_schema_field(serializers.IntegerField(allow_null=True))
    def get_wypozyczenie_id(self, obj):
        return pobierz_id_wypozyczenia_rezerwacji(obj)


class WydanieZapisSerializer(serializers.Serializer):
    uwagi_wydania = serializers.CharField(
        max_length=1000,
        required=False,
        allow_blank=True,
        default="",
    )
    numer_inwentarzowy = serializers.CharField(
        max_length=100,
        required=False,
        allow_blank=True,
        default="",
    )


class ZwrotZapisSerializer(serializers.Serializer):
    uwagi_zwrotu = serializers.CharField(
        max_length=1000,
        required=False,
        allow_blank=True,
        default="",
    )
    stan_techniczny = serializers.CharField(
        max_length=100,
        required=False,
        allow_blank=True,
        default="",
    )


class WypozyczenieKontraktSerializer(serializers.Serializer):
    """Docelowy schemat wypożyczenia w OpenAPI (aktywny po scaleniu modułu Mateusza Perkowskiego)."""

    id = serializers.IntegerField()
    rezerwacja_id = serializers.IntegerField()
    zasob = ZasobSkrotSerializer()
    egzemplarz_sprzetu = serializers.DictField(allow_null=True)
    uzytkownik = UzytkownikSkrotSerializer()
    wydal = UzytkownikSkrotSerializer()
    przyjal = UzytkownikSkrotSerializer(allow_null=True)
    data_wydania = serializers.DateTimeField()
    data_zwrotu = serializers.DateTimeField(allow_null=True)
    planowany_koniec_rezerwacji = serializers.DateTimeField()
    otwarte = serializers.BooleanField()
    opoznione = serializers.BooleanField()
    uwagi_wydania = serializers.CharField(allow_blank=True)
    uwagi_zwrotu = serializers.CharField(allow_blank=True)


class ObslugaRezerwacjeListaAPIView(APIView):
    """
    Lista zatwierdzonych rezerwacji sprzętu do wydania dla obsługi i administratora (MD-06, F12).
    Rezerwacje sal są wykluczone po stronie serwera.
    """

    permission_classes = [CzyObslugaLubAdministratorAPI]

    @extend_schema(
        tags=["Obsługa i wypożyczenia"],
        summary="Zatwierdzone rezerwacje sprzętu do wydania (obsługa / administrator)",
        parameters=[
            OpenApiParameter("fraza", OpenApiTypes.STR),
            OpenApiParameter("tylko_niewydane", OpenApiTypes.BOOL),
            OpenApiParameter("od", OpenApiTypes.DATETIME),
            OpenApiParameter("do", OpenApiTypes.DATETIME),
            OpenApiParameter(
                "ordering",
                OpenApiTypes.STR,
                description="poczatek (domyślnie), -poczatek, koniec, -koniec",
            ),
            OpenApiParameter("page", OpenApiTypes.INT),
            OpenApiParameter("page_size", OpenApiTypes.INT),
        ],
        responses={
            200: stronicowana_odpowiedz(
                "ObslugaRezerwacjeStrona", RezerwacjaObslugiSerializer
            ),
            400: BladOdpowiedzSerializer,
            401: BladOdpowiedzSerializer,
            403: BladOdpowiedzSerializer,
        },
    )
    def get(self, request):
        qs = _oznacz_wydania_w_qs(
            Rezerwacja.objects.filter(
                zasob__typ=Zasob.Typ.SPRZET,
                status=Rezerwacja.Status.ZATWIERDZONA,
            ).select_related("zasob", "uzytkownik")
        )

        fraza = (request.query_params.get("fraza") or "").strip()
        if fraza:
            qs = qs.filter(
                Q(zasob__nazwa__icontains=fraza)
                | Q(zasob__lokalizacja__icontains=fraza)
                | Q(cel__icontains=fraza)
                | Q(uzytkownik__username__icontains=fraza)
                | Q(uzytkownik__first_name__icontains=fraza)
                | Q(uzytkownik__last_name__icontains=fraza)
            )

        tylko_niewydane = parsuj_bool_query(
            request.query_params.get("tylko_niewydane"), domyslna=False
        )
        if tylko_niewydane is None:
            raise BladWalidacjiRezerwacji(
                "Niepoprawna wartość logiczna parametru tylko_niewydane.",
                bledy_pol={"tylko_niewydane": "Użyj wartości true lub false."},
            )
        if tylko_niewydane:
            qs = qs.filter(_ma_wpis_wydania=False)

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

        ordering = (request.query_params.get("ordering") or "poczatek").strip()
        if ordering not in DOZWOLONE_SORTOWANIE_OBSLUGI:
            raise BladWalidacjiRezerwacji(
                "Niepoprawny parametr sortowania.",
                bledy_pol={
                    "ordering": "Dozwolone sortowanie: poczatek, -poczatek, koniec, -koniec."
                },
            )
        qs = qs.order_by(ordering, "id")

        return _paginuj_odpowiedz(request, qs, RezerwacjaObslugiSerializer)


class HistoriaOperacjiListaAPIView(APIView):
    """
    Historia operacji filtrowana ściśle według roli zalogowanego użytkownika (MD-06, F11, F14):
    - administrator: wszystkie zdarzenia,
    - obsługa: zdarzenia powiązane ze sprzętem oraz wydaniami/zwrotami,
    - student / pracownik: wyłącznie zdarzenia własnych rezerwacji i własnego konta.
    """

    permission_classes = [CzyAktywnyZalogowany]

    @extend_schema(
        tags=["Historia operacji"],
        summary="Lista zdarzeń historii filtrowana według roli",
        parameters=[
            OpenApiParameter("rodzaj_operacji", OpenApiTypes.STR),
            OpenApiParameter("rezerwacja_id", OpenApiTypes.INT),
            OpenApiParameter("zasob_id", OpenApiTypes.INT),
            OpenApiParameter("od", OpenApiTypes.DATETIME),
            OpenApiParameter("do", OpenApiTypes.DATETIME),
            OpenApiParameter("ordering", OpenApiTypes.STR, description="-czas (domyślnie) lub czas"),
            OpenApiParameter("page", OpenApiTypes.INT),
            OpenApiParameter("page_size", OpenApiTypes.INT),
        ],
        responses={
            200: stronicowana_odpowiedz(
                "HistoriaOperacjiStrona", ZdarzenieHistoriiSerializer
            ),
            400: BladOdpowiedzSerializer,
            401: BladOdpowiedzSerializer,
            403: BladOdpowiedzSerializer,
        },
    )
    def get(self, request):
        qs = ZdarzenieHistorii.objects.select_related(
            "wykonawca", "zasob", "rezerwacja"
        )

        if czy_administrator(request.user):
            pass
        elif czy_obsluga(request.user):
            qs = qs.filter(
                Q(zasob__typ=Zasob.Typ.SPRZET)
                | Q(rezerwacja__zasob__typ=Zasob.Typ.SPRZET)
                | Q(
                    rodzaj_operacji__in=[
                        ZdarzenieHistorii.RodzajOperacji.WYDANIE_SPRZETU,
                        ZdarzenieHistorii.RodzajOperacji.ZWROT_SPRZETU,
                    ]
                )
            )
        else:
            qs = qs.filter(
                Q(rezerwacja__uzytkownik=request.user)
                | Q(dotyczy_uzytkownika=request.user)
            )

        rodzaj = (request.query_params.get("rodzaj_operacji") or "").strip()
        if rodzaj:
            if rodzaj not in ZdarzenieHistorii.RodzajOperacji.values:
                raise BladWalidacjiRezerwacji(
                    "Niepoprawny rodzaj operacji historii.",
                    bledy_pol={
                        "rodzaj_operacji": (
                            f"Dozwolone wartości: {', '.join(ZdarzenieHistorii.RodzajOperacji.values)}."
                        )
                    },
                )
            qs = qs.filter(rodzaj_operacji=rodzaj)

        rezerwacja_id = parsuj_id_query(
            request.query_params.get("rezerwacja_id"),
            "rezerwacja_id",
            "Niepoprawny identyfikator rezerwacji.",
        )
        if rezerwacja_id is not None:
            qs = qs.filter(rezerwacja_id=rezerwacja_id)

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
            qs = qs.filter(czas__gte=od)
        if do:
            qs = qs.filter(czas__lte=do)

        ordering = (request.query_params.get("ordering") or "-czas").strip()
        if ordering not in DOZWOLONE_SORTOWANIE_HISTORII:
            raise BladWalidacjiRezerwacji(
                "Niepoprawny parametr sortowania.",
                bledy_pol={"ordering": "Dozwolone sortowanie: czas lub -czas."},
            )
        drugi = "-id" if ordering.startswith("-") else "id"
        qs = qs.order_by(ordering, drugi)

        return _paginuj_odpowiedz(request, qs, ZdarzenieHistoriiSerializer)


class WydanieSprzetuAPIView(APIView):
    """
    Rejestracja wydania sprzętu na podstawie zatwierdzonej rezerwacji (MD-06, F12).
    UWAGA: wymaga scalenia modułu wypożyczeń Mateusza Perkowskiego — przed scaleniem
    po weryfikacji roli, typu zasobu i statusu rezerwacji zwraca HTTP 501.
    """

    permission_classes = [CzyObslugaLubAdministratorAPI]

    @extend_schema(
        tags=["Obsługa i wypożyczenia"],
        summary="Wydanie sprzętu (adapter — 501 przed scaleniem modułu wypożyczeń)",
        description=(
            "Kontrakt operacji wydania sprzętu dla roli Obsługa lub Administrator. "
            "Weryfikuje uprawnienia, typ zasobu (SPRZET) i status ZATWIERDZONA, a następnie "
            "wywołuje adapter modułu wypożyczeń (Mateusz Perkowski). Do czasu scalenia modułu "
            "wypożyczeń zwraca 501 MODUL_WYPOZYCZEN_NIEDOSTEPNY."
        ),
        request=WydanieZapisSerializer,
        responses={
            201: WypozyczenieKontraktSerializer,
            400: BladOdpowiedzSerializer,
            401: BladOdpowiedzSerializer,
            403: BladOdpowiedzSerializer,
            404: BladOdpowiedzSerializer,
            409: BladOdpowiedzSerializer,
            501: BladOdpowiedzSerializer,
        },
    )
    def post(self, request, rezerwacja_id):
        rezerwacja = get_object_or_404(
            Rezerwacja.objects.select_related("zasob", "uzytkownik"),
            pk=rezerwacja_id,
        )

        if rezerwacja.zasob.typ != Zasob.Typ.SPRZET:
            raise BladWalidacjiRezerwacji(
                "Rezerwacja sali nie może stanowić podstawy wydania sprzętu.",
                bledy_pol={
                    "rezerwacja": "Wydać można wyłącznie zasób typu Sprzęt."
                },
            )

        if rezerwacja.status != Rezerwacja.Status.ZATWIERDZONA:
            raise BladStanRezerwacji(
                f"Nie można wydać sprzętu dla rezerwacji w statusie „{rezerwacja.get_status_display()}”.",
                kod="NIEPOPRAWNY_STATUS",
            )

        serializer = WydanieZapisSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        return wykonaj_wydanie_sprzetu(
            rezerwacja=rezerwacja,
            wykonawca=request.user,
            uwagi_wydania=serializer.validated_data["uwagi_wydania"],
            numer_inwentarzowy=serializer.validated_data["numer_inwentarzowy"],
        )


class WypozyczeniaListaAPIView(APIView):
    """
    Lista otwartych, opóźnionych lub wszystkich wypożyczeń (MD-06, F14).
    UWAGA: przed scaleniem modułu wypożyczeń Mateusza Perkowskiego zwraca HTTP 501.
    """

    permission_classes = [CzyAktywnyZalogowany]

    @extend_schema(
        operation_id="wypozyczenia_list",
        tags=["Obsługa i wypożyczenia"],
        summary="Lista wypożyczeń (adapter — 501 przed scaleniem modułu wypożyczeń)",
        description=(
            "Kontrakt odczytu otwartych, opóźnionych i zakończonych wypożyczeń. "
            "Do czasu scalenia modułu wypożyczeń (Mateusz Perkowski) zwraca 501 "
            "MODUL_WYPOZYCZEN_NIEDOSTEPNY."
        ),
        parameters=[
            OpenApiParameter(
                "stan",
                OpenApiTypes.STR,
                description="otwarte | opoznione | zwrocone | wszystkie",
            ),
            OpenApiParameter("zasob_id", OpenApiTypes.INT),
            OpenApiParameter("rezerwacja_id", OpenApiTypes.INT),
            OpenApiParameter("fraza", OpenApiTypes.STR),
            OpenApiParameter("page", OpenApiTypes.INT),
            OpenApiParameter("page_size", OpenApiTypes.INT),
        ],
        responses={
            200: stronicowana_odpowiedz(
                "WypozyczeniaListaStrona", WypozyczenieKontraktSerializer
            ),
            400: BladOdpowiedzSerializer,
            401: BladOdpowiedzSerializer,
            403: BladOdpowiedzSerializer,
            501: BladOdpowiedzSerializer,
        },
    )
    def get(self, request):
        stan = (request.query_params.get("stan") or "wszystkie").strip()
        if stan not in DOZWOLONE_STANY_WYPOZYCZEN:
            raise BladWalidacjiRezerwacji(
                "Niepoprawny parametr stanu wypożyczeń.",
                bledy_pol={
                    "stan": "Dozwolone wartości to: otwarte, opoznione, zwrocone, wszystkie."
                },
            )
        zasob_id = parsuj_id_query(
            request.query_params.get("zasob_id"),
            "zasob_id",
            "Niepoprawny identyfikator zasobu.",
        )
        rezerwacja_id = parsuj_id_query(
            request.query_params.get("rezerwacja_id"),
            "rezerwacja_id",
            "Niepoprawny identyfikator rezerwacji.",
        )
        fraza = (request.query_params.get("fraza") or "").strip()
        return pobierz_liste_wypozyczen(
            uzytkownik=request.user,
            stan=stan,
            zasob_id=zasob_id,
            rezerwacja_id=rezerwacja_id,
            fraza=fraza,
        )


class WypozyczenieSzczegolyAPIView(APIView):
    """
    Szczegóły pojedynczego wypożyczenia (MD-06, F14).
    UWAGA: przed scaleniem modułu wypożyczeń zwraca HTTP 501.
    """

    permission_classes = [CzyAktywnyZalogowany]

    @extend_schema(
        tags=["Obsługa i wypożyczenia"],
        summary="Szczegóły wypożyczenia (adapter — 501 przed scaleniem modułu wypożyczeń)",
        responses={
            200: WypozyczenieKontraktSerializer,
            401: BladOdpowiedzSerializer,
            403: BladOdpowiedzSerializer,
            404: BladOdpowiedzSerializer,
            501: BladOdpowiedzSerializer,
        },
    )
    def get(self, request, wypozyczenie_id):
        return pobierz_szczegoly_wypozyczenia(
            wypozyczenie_id=wypozyczenie_id,
            uzytkownik=request.user,
        )


class ZwrotSprzetuAPIView(APIView):
    """
    Rejestracja zwrotu sprzętu dla roli Obsługa lub Administrator (MD-06, F13).
    UWAGA: przed scaleniem modułu wypożyczeń zwraca HTTP 501 po kontroli uprawnień i walidacji.
    """

    permission_classes = [CzyObslugaLubAdministratorAPI]

    @extend_schema(
        tags=["Obsługa i wypożyczenia"],
        summary="Zwrot sprzętu (adapter — 501 przed scaleniem modułu wypożyczeń)",
        description=(
            "Kontrakt rejestracji zwrotu wypożyczonego sprzętu. "
            "Weryfikuje rolę Obsługa lub Administrator oraz dane wejściowe; do czasu scalenia "
            "modułu wypożyczeń (Mateusz Perkowski) zwraca 501 MODUL_WYPOZYCZEN_NIEDOSTEPNY."
        ),
        request=ZwrotZapisSerializer,
        responses={
            200: WypozyczenieKontraktSerializer,
            400: BladOdpowiedzSerializer,
            401: BladOdpowiedzSerializer,
            403: BladOdpowiedzSerializer,
            404: BladOdpowiedzSerializer,
            409: BladOdpowiedzSerializer,
            501: BladOdpowiedzSerializer,
        },
    )
    def post(self, request, wypozyczenie_id):
        serializer = ZwrotZapisSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return wykonaj_zwrot_sprzetu(
            wypozyczenie_id=wypozyczenie_id,
            wykonawca=request.user,
            uwagi_zwrotu=serializer.validated_data["uwagi_zwrotu"],
            stan_techniczny=serializer.validated_data["stan_techniczny"],
        )
