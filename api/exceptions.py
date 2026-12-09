import logging

from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import Http404
from rest_framework import status
from rest_framework.exceptions import (
    APIException,
    AuthenticationFailed,
    MethodNotAllowed,
    NotAuthenticated,
    NotFound,
    ParseError,
    PermissionDenied as DRFPermissionDenied,
    Throttled,
    ValidationError as DRFValidationError,
)
from rest_framework.response import Response

from katalog.services import (
    BladDomenaUniBook,
    BladKolizjiTerminu,
    BladPrzejsciowyBazy,
    BladStanRezerwacji,
    BladUprawnienRezerwacji,
    BladWalidacjiRezerwacji,
)

logger = logging.getLogger("api")


class UniBookAPIException(APIException):
    """Bazowy wyjątek API zwracający ustandaryzowany format błędu."""

    status_code = status.HTTP_400_BAD_REQUEST
    kod = "BLAD_WALIDACJI"
    default_detail = "Niepoprawne żądanie."

    def __init__(self, komunikat=None, *, kod=None, status_code=None, bledy_pol=None):
        self.komunikat = komunikat or self.default_detail
        if kod is not None:
            self.kod = kod
        if status_code is not None:
            self.status_code = status_code
        self.bledy_pol = _znormalizuj_bledy_pol(bledy_pol)
        super().__init__(detail=self.komunikat)


class KontoNieaktywneException(UniBookAPIException):
    status_code = status.HTTP_403_FORBIDDEN
    kod = "KONTO_NIEAKTYWNE"
    default_detail = "Konto użytkownika jest nieaktywne."


class NiepoprawneDaneLogowaniaException(UniBookAPIException):
    status_code = status.HTTP_401_UNAUTHORIZED
    kod = "NIEPOPRAWNE_DANE_LOGOWANIA"
    default_detail = "Niepoprawna nazwa użytkownika lub hasło."


class ModulWypozyczenNiedostepnyException(UniBookAPIException):
    status_code = status.HTTP_501_NOT_IMPLEMENTED
    kod = "MODUL_WYPOZYCZEN_NIEDOSTEPNY"
    default_detail = (
        "Operacja wymaga scalenia modułu wypożyczeń (Mateusz Perkowski)."
    )


def _znormalizuj_bledy_pol(bledy):
    """Zamienia słownik błędów pól na jednolitą postać {pole: [komunikat, ...]}."""
    if not bledy or not isinstance(bledy, dict):
        return {}
    wynik = {}
    for pole, wartosc in bledy.items():
        if isinstance(wartosc, list):
            wynik[str(pole)] = [str(el) for el in wartosc]
        elif isinstance(wartosc, dict):
            # Zagnieżdżony błąd serializerów sprowadzamy do czytelnych napisów.
            wynik[str(pole)] = [
                f"{klucz}: {', '.join(map(str, v)) if isinstance(v, list) else v}"
                for klucz, v in wartosc.items()
            ]
        else:
            wynik[str(pole)] = [str(wartosc)]
    return wynik


def _zbuduj_odpowiedz(status_http, kod, komunikat, bledy_pol=None):
    return Response(
        {
            "kod": kod,
            "komunikat": str(komunikat),
            "bledy_pol": _znormalizuj_bledy_pol(bledy_pol),
        },
        status=status_http,
    )


def _wyciagnij_bledy_drf_validation(detail):
    if isinstance(detail, dict):
        bledy_pol = {}
        pierwszy = None
        for pole, wartosc in detail.items():
            if pole == "non_field_errors":
                lista = (
                    [str(el) for el in wartosc]
                    if isinstance(wartosc, list)
                    else [str(wartosc)]
                )
                if lista and not pierwszy:
                    pierwszy = lista[0]
                bledy_pol["non_field_errors"] = lista
            else:
                if isinstance(wartosc, list):
                    lista = [str(el) for el in wartosc]
                else:
                    lista = [str(wartosc)]
                bledy_pol[str(pole)] = lista
                if lista and not pierwszy:
                    pierwszy = lista[0]
        return pierwszy or "Niepoprawne dane wejściowe.", bledy_pol
    if isinstance(detail, list):
        lista = [str(el) for el in detail]
        return (lista[0] if lista else "Niepoprawne dane wejściowe."), {}
    return str(detail), {}


def unibook_exception_handler(exc, context):
    """
    Centralny handler wyjątków dla /api/v1/ (MD-07).
    Mapuje wyjątki domenowe z katalog/services.py oraz wyjątki Django/DRF
    na przewidywalny format JSON bez ujawniania tracebacków, SQL ani sekretów.
    """
    if isinstance(exc, UniBookAPIException):
        return _zbuduj_odpowiedz(
            exc.status_code,
            exc.kod,
            exc.komunikat,
            exc.bledy_pol,
        )

    if isinstance(exc, BladUprawnienRezerwacji):
        return _zbuduj_odpowiedz(
            status.HTTP_403_FORBIDDEN,
            exc.kod,
            exc.komunikat,
            exc.bledy_pol,
        )

    if isinstance(exc, BladWalidacjiRezerwacji):
        return _zbuduj_odpowiedz(
            status.HTTP_400_BAD_REQUEST,
            exc.kod,
            exc.komunikat,
            exc.bledy_pol,
        )

    if isinstance(exc, (BladKolizjiTerminu, BladStanRezerwacji)):
        return _zbuduj_odpowiedz(
            status.HTTP_409_CONFLICT,
            exc.kod,
            exc.komunikat,
            exc.bledy_pol,
        )

    if isinstance(exc, BladPrzejsciowyBazy):
        return _zbuduj_odpowiedz(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            exc.kod,
            exc.komunikat,
            exc.bledy_pol,
        )

    if isinstance(exc, BladDomenaUniBook):
        return _zbuduj_odpowiedz(
            status.HTTP_400_BAD_REQUEST,
            exc.kod,
            exc.komunikat,
            exc.bledy_pol,
        )

    if isinstance(exc, DjangoValidationError):
        if hasattr(exc, "message_dict"):
            bledy_pol = _znormalizuj_bledy_pol(exc.message_dict)
            pierwszy = next(
                (v[0] for v in bledy_pol.values() if v),
                "Niepoprawne dane wejściowe.",
            )
            return _zbuduj_odpowiedz(
                status.HTTP_400_BAD_REQUEST,
                "BLAD_WALIDACJI",
                pierwszy,
                bledy_pol,
            )
        komunikat = " ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
        return _zbuduj_odpowiedz(
            status.HTTP_400_BAD_REQUEST,
            "BLAD_WALIDACJI",
            komunikat,
        )

    if isinstance(exc, (Http404, NotFound, ObjectDoesNotExist)):
        return _zbuduj_odpowiedz(
            status.HTTP_404_NOT_FOUND,
            "NIE_ZNALEZIONO",
            "Nie znaleziono żądanego obiektu.",
        )

    if isinstance(exc, (PermissionDenied, DRFPermissionDenied)):
        komunikat = str(exc) or "Brak uprawnień do wykonania tej operacji."
        if komunikat == "You do not have permission to perform this action.":
            komunikat = "Brak uprawnień do wykonania tej operacji."
        return _zbuduj_odpowiedz(
            status.HTTP_403_FORBIDDEN,
            "BRAK_UPRAWNIEN",
            komunikat,
        )

    if isinstance(exc, (NotAuthenticated, AuthenticationFailed)):
        return _zbuduj_odpowiedz(
            status.HTTP_401_UNAUTHORIZED,
            "BRAK_UWIERZYTELNIENIA",
            "Wymagane jest poprawne uwierzytelnienie.",
        )

    if isinstance(exc, MethodNotAllowed):
        return _zbuduj_odpowiedz(
            status.HTTP_405_METHOD_NOT_ALLOWED,
            "NIEDOZWOLONA_METODA",
            f"Metoda HTTP {exc.args[0]} nie jest obsługiwana dla tego adresu.",
        )

    if isinstance(exc, ParseError):
        return _zbuduj_odpowiedz(
            status.HTTP_400_BAD_REQUEST,
            "BLAD_WALIDACJI",
            "Niepoprawny format danych JSON w treści żądania.",
        )

    if isinstance(exc, DRFValidationError):
        komunikat, bledy_pol = _wyciagnij_bledy_drf_validation(exc.detail)
        return _zbuduj_odpowiedz(
            status.HTTP_400_BAD_REQUEST,
            "BLAD_WALIDACJI",
            komunikat,
            bledy_pol,
        )

    if isinstance(exc, Throttled):
        return _zbuduj_odpowiedz(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "LIMIT_ZADAN",
            "Przekroczono limit żądań. Spróbuj ponownie później.",
        )

    from rest_framework.views import exception_handler as drf_default_exception_handler

    odpowiedz = drf_default_exception_handler(exc, context)
    if odpowiedz is not None:
        return _zbuduj_odpowiedz(
            odpowiedz.status_code,
            "BLAD_ZADANIA",
            "Nie udało się przetworzyć żądania.",
        )

    # Nieoczekiwany błąd wewnętrzny — logujemy po stronie serwera, klient dostaje czysty komunikat 500.
    logger.exception("Nieoczekiwany błąd w API UniBook", exc_info=exc)
    return _zbuduj_odpowiedz(
        status.HTTP_500_INTERNAL_SERVER_ERROR,
        "BLAD_WEWNETRZNY",
        "Wystąpił nieoczekiwany błąd serwera.",
    )
