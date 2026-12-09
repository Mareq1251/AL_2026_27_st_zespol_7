from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from katalog.historia import zarejestruj_zdarzenie
from katalog.models import ZdarzenieHistorii
from katalog.roles import pobierz_etykiete_roli, pobierz_role, przypisz_domyslna_role

User = get_user_model()

ZABRONIONE_POLA_UPRAWNIEN = (
    "rola",
    "role",
    "groups",
    "is_staff",
    "is_superuser",
    "is_active",
    "user_permissions",
)


class BladOdpowiedzSerializer(serializers.Serializer):
    """Schemat dokumentacyjny jednolitego formatu błędów API (MD-07)."""

    kod = serializers.CharField()
    komunikat = serializers.CharField()
    bledy_pol = serializers.DictField(
        child=serializers.ListField(child=serializers.CharField()),
        default=dict,
    )


class UzytkownikSkrotSerializer(serializers.ModelSerializer):
    rola = serializers.SerializerMethodField()
    rola_etykieta = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            "id",
            "username",
            "first_name",
            "last_name",
            "email",
            "rola",
            "rola_etykieta",
        ]
        read_only_fields = fields

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_rola(self, obj):
        return pobierz_role(obj)

    @extend_schema_field(serializers.CharField())
    def get_rola_etykieta(self, obj):
        return pobierz_etykiete_roli(obj)


class ProfilUzytkownikaSerializer(UzytkownikSkrotSerializer):
    aktywny = serializers.BooleanField(source="is_active", read_only=True)

    class Meta(UzytkownikSkrotSerializer.Meta):
        fields = UzytkownikSkrotSerializer.Meta.fields + ["aktywny"]
        read_only_fields = fields


class RejestracjaAPISerializer(serializers.Serializer):
    username = serializers.CharField(max_length=150)
    first_name = serializers.CharField(max_length=150)
    last_name = serializers.CharField(max_length=150)
    email = serializers.EmailField(max_length=254)
    password = serializers.CharField(write_only=True, trim_whitespace=False)
    password_confirm = serializers.CharField(write_only=True, trim_whitespace=False)

    def validate(self, attrs):
        surowe = getattr(self, "initial_data", None)
        if isinstance(surowe, dict):
            niedozwolone = [
                pole for pole in ZABRONIONE_POLA_UPRAWNIEN if pole in surowe
            ]
            if niedozwolone:
                raise serializers.ValidationError(
                    {
                        pole: "Nie można samodzielnie określić roli ani uprawnień konta."
                        for pole in niedozwolone
                    }
                )

        username = User.normalize_username(attrs["username"].strip())
        first_name = attrs["first_name"].strip()
        last_name = attrs["last_name"].strip()
        email = attrs["email"].strip().lower()

        bledy = {}
        if not username:
            bledy["username"] = "Podaj nazwę użytkownika."
        elif len(username) > 150:
            bledy["username"] = "Nazwa użytkownika może mieć maksymalnie 150 znaków."
        elif User.objects.filter(username=username).exists():
            bledy["username"] = "Użytkownik o tej nazwie już istnieje."

        if not first_name:
            bledy["first_name"] = "Podaj imię."
        if not last_name:
            bledy["last_name"] = "Podaj nazwisko."

        if User.objects.filter(email__iexact=email).exists():
            bledy["email"] = "Konto powiązane z tym adresem e-mail już istnieje."

        if attrs["password"] != attrs["password_confirm"]:
            bledy["password_confirm"] = "Podane hasła muszą być identyczne."

        if bledy:
            raise serializers.ValidationError(bledy)

        tymczasowy = User(
            username=username,
            first_name=first_name,
            last_name=last_name,
            email=email,
        )
        try:
            validate_password(attrs["password"], user=tymczasowy)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({"password": list(exc.messages)})

        attrs["username"] = username
        attrs["first_name"] = first_name
        attrs["last_name"] = last_name
        attrs["email"] = email
        return attrs

    def create(self, validated_data):
        with transaction.atomic():
            uzytkownik = User.objects.create_user(
                username=validated_data["username"],
                email=validated_data["email"],
                password=validated_data["password"],
                first_name=validated_data["first_name"],
                last_name=validated_data["last_name"],
                is_staff=False,
                is_superuser=False,
                is_active=True,
            )
            przypisz_domyslna_role(uzytkownik)
            zarejestruj_zdarzenie(
                rodzaj_operacji=ZdarzenieHistorii.RodzajOperacji.ZMIANA_KONTA,
                wykonawca=uzytkownik,
                dotyczy_uzytkownika=uzytkownik,
                opis="Utworzono konto przez publiczną rejestrację API (rola domyślna: Student).",
            )
        return uzytkownik


class LogowanieAPISerializer(serializers.Serializer):
    username = serializers.CharField(max_length=150)
    password = serializers.CharField(write_only=True, trim_whitespace=False)


class LogowanieOdpowiedzSerializer(serializers.Serializer):
    token = serializers.CharField()
    uzytkownik = ProfilUzytkownikaSerializer()
