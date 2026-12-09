from django.contrib.auth import get_user_model
from django.contrib.auth import logout as django_logout
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.authentication import SessionAuthentication
from rest_framework.authtoken.models import Token
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .auth_serializers import (
    BladOdpowiedzSerializer,
    LogowanieAPISerializer,
    LogowanieOdpowiedzSerializer,
    ProfilUzytkownikaSerializer,
    RejestracjaAPISerializer,
)
from .exceptions import KontoNieaktywneException, NiepoprawneDaneLogowaniaException
from .permissions import CzyAktywnyZalogowany

User = get_user_model()


class RejestracjaAPIView(APIView):
    """Publiczna rejestracja konta w API z domyślną rolą Student (MD-02, F01)."""

    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(
        tags=["Uwierzytelnianie"],
        summary="Rejestracja nowego konta (rola Student)",
        request=RejestracjaAPISerializer,
        responses={
            201: ProfilUzytkownikaSerializer,
            400: BladOdpowiedzSerializer,
        },
    )
    def post(self, request):
        serializer = RejestracjaAPISerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        uzytkownik = serializer.save()
        return Response(
            ProfilUzytkownikaSerializer(uzytkownik).data,
            status=status.HTTP_201_CREATED,
        )


class LogowanieAPIView(APIView):
    """Logowanie kontem Django i wydanie tokenu DRF (MD-02, F01)."""

    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(
        tags=["Uwierzytelnianie"],
        summary="Logowanie i uzyskanie tokenu API",
        request=LogowanieAPISerializer,
        responses={
            200: LogowanieOdpowiedzSerializer,
            400: BladOdpowiedzSerializer,
            401: BladOdpowiedzSerializer,
            403: BladOdpowiedzSerializer,
        },
    )
    def post(self, request):
        serializer = LogowanieAPISerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        username = User.normalize_username(
            serializer.validated_data["username"].strip()
        )
        password = serializer.validated_data["password"]

        uzytkownik = User.objects.filter(username=username).first()
        if uzytkownik is None or not uzytkownik.check_password(password):
            raise NiepoprawneDaneLogowaniaException()

        if not uzytkownik.is_active:
            raise KontoNieaktywneException(
                "Konto użytkownika jest nieaktywne i zostało zablokowane."
            )

        token, _ = Token.objects.get_or_create(user=uzytkownik)
        return Response(
            {
                "token": token.key,
                "uzytkownik": ProfilUzytkownikaSerializer(uzytkownik).data,
            },
            status=status.HTTP_200_OK,
            headers={"Cache-Control": "no-store"},
        )


class WylogowanieAPIView(APIView):
    """
    Unieważnia token DRF przy wylogowaniu tokenem albo zamyka sesję Django
    przy uwierzytelnieniu przez SessionAuthentication (MD-02, F01).
    """

    permission_classes = [CzyAktywnyZalogowany]

    @extend_schema(
        tags=["Uwierzytelnianie"],
        summary="Wylogowanie i unieważnienie poświadczeń",
        request=None,
        responses={
            204: None,
            401: BladOdpowiedzSerializer,
            403: BladOdpowiedzSerializer,
        },
    )
    def post(self, request):
        if isinstance(request.auth, Token):
            Token.objects.filter(pk=request.auth.pk).delete()
        elif isinstance(request.successful_authenticator, SessionAuthentication):
            django_logout(request._request)
        else:
            Token.objects.filter(user=request.user).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class ProfilMeAPIView(APIView):
    """Zwraca profil i rolę aktualnie zalogowanego użytkownika (MD-02)."""

    permission_classes = [CzyAktywnyZalogowany]

    @extend_schema(
        tags=["Uwierzytelnianie"],
        summary="Profil i rola zalogowanego użytkownika",
        responses={
            200: ProfilUzytkownikaSerializer,
            401: BladOdpowiedzSerializer,
            403: BladOdpowiedzSerializer,
        },
    )
    def get(self, request):
        return Response(
            ProfilUzytkownikaSerializer(request.user).data,
            status=status.HTTP_200_OK,
            headers={"Cache-Control": "no-store"},
        )
