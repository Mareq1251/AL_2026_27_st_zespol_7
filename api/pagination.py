from drf_spectacular.utils import inline_serializer
from rest_framework import serializers
from rest_framework.pagination import PageNumberPagination


class UniBookPageNumberPagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 100


def stronicowana_odpowiedz(nazwa, item_serializer_cls):
    """Buduje schemat OpenAPI spójny z formatem UniBookPageNumberPagination."""
    return inline_serializer(
        name=nazwa,
        fields={
            "count": serializers.IntegerField(),
            "next": serializers.URLField(allow_null=True),
            "previous": serializers.URLField(allow_null=True),
            "results": item_serializer_cls(many=True),
        },
    )
