from django.core.exceptions import FieldDoesNotExist, ObjectDoesNotExist
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from katalog.models import Rezerwacja, Zasob, ZdarzenieHistorii
from katalog.roles import czy_administrator
from katalog.services import (
    czy_mozna_modyfikowac_rezerwacje,
    czy_rezerwacja_wydana,
)

from .auth_serializers import (
    ZABRONIONE_POLA_UPRAWNIEN,
    UzytkownikSkrotSerializer,
)
from .fields import StrefowyDateTimeField

ZABRONIONE_POLA_REZERWACJI = (
    "uzytkownik",
    "uzytkownik_id",
    "status",
    "decydent",
    "decydent_id",
    "data_decyzji",
    "uzasadnienie_odrzucenia",
    "utworzono",
) + ZABRONIONE_POLA_UPRAWNIEN


def wyciagnij_szczegoly_zasobu(zasob):
    """
    Zwraca szczegóły Sala / EgzemplarzSprzetu, jeśli moduł wypożyczeń dodał już
    te modele w bazie danych; w przeciwnym razie zwraca None.
    """
    if zasob.typ == Zasob.Typ.SALA:
        for nazwa in ("sala",):
            try:
                Zasob._meta.get_field(nazwa)
                obiekt = getattr(zasob, nazwa)
            except (FieldDoesNotExist, ObjectDoesNotExist):
                continue
            return {
                "rodzaj": "SALA",
                "numer": getattr(obiekt, "numer", None),
                "pojemnosc": getattr(obiekt, "pojemnosc", None),
                "wyposazenie": getattr(obiekt, "wyposazenie", ""),
            }
    elif zasob.typ == Zasob.Typ.SPRZET:
        for nazwa in ("egzemplarz_sprzetu", "egzemplarzsprzetu"):
            try:
                Zasob._meta.get_field(nazwa)
                obiekt = getattr(zasob, nazwa)
            except (FieldDoesNotExist, ObjectDoesNotExist):
                continue
            return {
                "rodzaj": "SPRZET",
                "numer_inwentarzowy": getattr(obiekt, "numer_inwentarzowy", None),
                "model": getattr(obiekt, "model", ""),
                "stan_techniczny": getattr(obiekt, "stan_techniczny", ""),
            }
    return None


class ZasobSkrotSerializer(serializers.ModelSerializer):
    typ_etykieta = serializers.CharField(source="get_typ_display", read_only=True)

    class Meta:
        model = Zasob
        fields = [
            "id",
            "nazwa",
            "typ",
            "typ_etykieta",
            "lokalizacja",
            "aktywny",
        ]
        read_only_fields = fields


class ZasobListaSerializer(ZasobSkrotSerializer):
    dostepny_w_przedziale = serializers.SerializerMethodField()
    szczegoly = serializers.SerializerMethodField()

    class Meta(ZasobSkrotSerializer.Meta):
        fields = ZasobSkrotSerializer.Meta.fields + [
            "opis",
            "dostepny_w_przedziale",
            "szczegoly",
        ]
        read_only_fields = fields

    @extend_schema_field(serializers.BooleanField(allow_null=True))
    def get_dostepny_w_przedziale(self, obj):
        zajety = getattr(obj, "zajety_w_przedziale", None)
        if zajety is None:
            return None
        return bool(obj.aktywny and not zajety)

    @extend_schema_field(serializers.DictField(allow_null=True))
    def get_szczegoly(self, obj):
        return wyciagnij_szczegoly_zasobu(obj)


class ZajetyPrzedzialSerializer(serializers.Serializer):
    poczatek = serializers.DateTimeField()
    koniec = serializers.DateTimeField()
    status = serializers.CharField()
    rezerwacja_id = serializers.IntegerField(required=False)
    uzytkownik_username = serializers.CharField(required=False)


class ZasobSzczegolySerializer(ZasobListaSerializer):
    nadchodzace_zajete_przedzialy = serializers.SerializerMethodField()

    class Meta(ZasobListaSerializer.Meta):
        fields = ZasobListaSerializer.Meta.fields + [
            "nadchodzace_zajete_przedzialy",
        ]
        read_only_fields = fields

    @extend_schema_field(ZajetyPrzedzialSerializer(many=True))
    def get_nadchodzace_zajete_przedzialy(self, obj):
        rezerwacje = self.context.get("nadchodzace_rezerwacje", [])
        request = self.context.get("request")
        admin = bool(request and czy_administrator(request.user))
        wynik = []
        for rez in rezerwacje:
            element = {
                "poczatek": rez.poczatek,
                "koniec": rez.koniec,
                "status": rez.status,
            }
            if admin:
                element["rezerwacja_id"] = rez.pk
                element["uzytkownik_username"] = rez.uzytkownik.username
            wynik.append(element)
        return ZajetyPrzedzialSerializer(wynik, many=True).data


class OstrzezeniePrzyszleRezerwacjeSerializer(serializers.Serializer):
    liczba = serializers.IntegerField()
    komunikat = serializers.CharField()


class ZasobZapisSerializer(serializers.ModelSerializer):
    class Meta:
        model = Zasob
        fields = ["nazwa", "typ", "lokalizacja", "opis", "aktywny"]

    def validate_nazwa(self, value):
        oczyszczona = (value or "").strip()
        if not oczyszczona:
            raise serializers.ValidationError("Podaj nazwę zasobu.")
        return oczyszczona

    def validate_lokalizacja(self, value):
        oczyszczona = (value or "").strip()
        if not oczyszczona:
            raise serializers.ValidationError("Podaj lokalizację zasobu.")
        return oczyszczona


class ZasobZapisOdpowiedzSerializer(ZasobListaSerializer):
    ostrzezenie_przyszle_rezerwacje = OstrzezeniePrzyszleRezerwacjeSerializer(
        allow_null=True,
        required=False,
    )

    class Meta(ZasobListaSerializer.Meta):
        fields = ZasobListaSerializer.Meta.fields + [
            "ostrzezenie_przyszle_rezerwacje",
        ]


class DostepnoscOdpowiedzSerializer(serializers.Serializer):
    zasob_id = serializers.IntegerField()
    zasob_nazwa = serializers.CharField()
    zasob_aktywny = serializers.BooleanField()
    od = serializers.DateTimeField()
    do = serializers.DateTimeField()
    dostepny = serializers.BooleanField()
    charakter_orientacyjny = serializers.BooleanField()
    komunikat = serializers.CharField()
    kolidujace_przedzialy = ZajetyPrzedzialSerializer(many=True)


class RezerwacjaSerializer(serializers.ModelSerializer):
    zasob = ZasobSkrotSerializer(read_only=True)
    uzytkownik = UzytkownikSkrotSerializer(read_only=True)
    decydent = UzytkownikSkrotSerializer(read_only=True, allow_null=True)
    status_etykieta = serializers.CharField(
        source="get_status_display", read_only=True
    )
    mozna_modyfikowac = serializers.SerializerMethodField()
    sprzet_wydany = serializers.SerializerMethodField()

    class Meta:
        model = Rezerwacja
        fields = [
            "id",
            "zasob",
            "uzytkownik",
            "poczatek",
            "koniec",
            "cel",
            "status",
            "status_etykieta",
            "decydent",
            "data_decyzji",
            "uzasadnienie_odrzucenia",
            "utworzono",
            "mozna_modyfikowac",
            "sprzet_wydany",
        ]
        read_only_fields = fields

    @extend_schema_field(serializers.BooleanField())
    def get_mozna_modyfikowac(self, obj):
        request = self.context.get("request")
        uzytkownik = getattr(request, "user", None)
        return czy_mozna_modyfikowac_rezerwacje(obj, uzytkownik)

    @extend_schema_field(serializers.BooleanField())
    def get_sprzet_wydany(self, obj):
        return czy_rezerwacja_wydana(obj)


class RezerwacjaEdycjaOdpowiedzSerializer(RezerwacjaSerializer):
    wymaga_ponownego_zatwierdzenia = serializers.BooleanField(read_only=True)

    class Meta(RezerwacjaSerializer.Meta):
        fields = RezerwacjaSerializer.Meta.fields + [
            "wymaga_ponownego_zatwierdzenia",
        ]
        read_only_fields = fields


def _sprawdz_zabronione_pola_rezerwacji(initial_data):
    if isinstance(initial_data, dict):
        niedozwolone = [
            pole for pole in ZABRONIONE_POLA_REZERWACJI if pole in initial_data
        ]
        if niedozwolone:
            raise serializers.ValidationError(
                {
                    pole: (
                        "Tego pola nie można ustawiać bezpośrednio w żądaniu — "
                        "jest zarządzane wyłącznie przez serwer."
                    )
                    for pole in niedozwolone
                }
            )


class RezerwacjaUtworzSerializer(serializers.Serializer):
    zasob_id = serializers.IntegerField(min_value=1)
    poczatek = StrefowyDateTimeField()
    koniec = StrefowyDateTimeField()
    cel = serializers.CharField(max_length=1000, allow_blank=False)

    def validate(self, attrs):
        _sprawdz_zabronione_pola_rezerwacji(getattr(self, "initial_data", None))
        return attrs


class RezerwacjaEdycjaSerializer(serializers.Serializer):
    zasob_id = serializers.IntegerField(min_value=1, required=False)
    poczatek = StrefowyDateTimeField(required=False)
    koniec = StrefowyDateTimeField(required=False)
    cel = serializers.CharField(max_length=1000, required=False)

    def validate(self, attrs):
        _sprawdz_zabronione_pola_rezerwacji(getattr(self, "initial_data", None))
        return attrs


class OdrzucenieDecyzjaSerializer(serializers.Serializer):
    uzasadnienie = serializers.CharField(
        max_length=1000,
        allow_blank=True,
        required=True,
    )


class ZdarzenieHistoriiSerializer(serializers.ModelSerializer):
    rodzaj_operacji_etykieta = serializers.CharField(
        source="get_rodzaj_operacji_display",
        read_only=True,
    )
    wykonawca = UzytkownikSkrotSerializer(read_only=True)
    zasob_nazwa = serializers.SerializerMethodField()

    class Meta:
        model = ZdarzenieHistorii
        fields = [
            "id",
            "rodzaj_operacji",
            "rodzaj_operacji_etykieta",
            "czas",
            "opis",
            "wykonawca",
            "rezerwacja_id",
            "zasob_id",
            "zasob_nazwa",
            "dotyczy_uzytkownika_id",
        ]
        read_only_fields = fields

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_zasob_nazwa(self, obj):
        return obj.zasob.nazwa if obj.zasob_id and obj.zasob else None
