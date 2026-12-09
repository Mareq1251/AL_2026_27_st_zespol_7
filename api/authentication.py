from drf_spectacular.extensions import OpenApiAuthenticationExtension
from rest_framework.authentication import TokenAuthentication
from rest_framework.exceptions import AuthenticationFailed

from .exceptions import KontoNieaktywneException


class AktywnyTokenAuthentication(TokenAuthentication):
    """
    Rozszerza TokenAuthentication o spójne rozróżnienie konta nieaktywnego (403 KONTO_NIEAKTYWNE)
    od niepoprawnego lub unieważnionego tokenu (401 BRAK_UWIERZYTELNIENIA).
    """

    def authenticate_credentials(self, key):
        model = self.get_model()
        try:
            token = model.objects.select_related("user").get(key=key)
        except model.DoesNotExist:
            raise AuthenticationFailed("Niepoprawny lub unieważniony token.")

        if not token.user.is_active:
            raise KontoNieaktywneException(
                "Konto użytkownika jest nieaktywne i zostało zablokowane."
            )

        return (token.user, token)


class AktywnyTokenScheme(OpenApiAuthenticationExtension):
    target_class = "api.authentication.AktywnyTokenAuthentication"
    name = "TokenAuth"

    def get_security_definition(self, auto_schema):
        return {
            "type": "apiKey",
            "in": "header",
            "name": "Authorization",
            "description": "Token uwierzytelniający w formacie: Token <TOKEN_UZYTKOWNIKA>",
        }
