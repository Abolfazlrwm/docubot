import pytest
from django.urls import reverse
from rest_framework import status

pytestmark = pytest.mark.django_db


def test_openapi_schema_is_served_with_jwt_security_scheme(api):
    response = api.get(reverse("schema"), {"format": "json"})

    assert response.status_code == status.HTTP_200_OK
    schema = response.content.decode()
    assert '"openapi"' in schema
    # SimpleJWT must appear as a bearer scheme so "Authorize" works in Swagger UI.
    assert "jwtAuth" in schema
    assert '"bearer"' in schema


def test_swagger_ui_is_served(api):
    response = api.get(reverse("docs"))

    assert response.status_code == status.HTTP_200_OK


def test_schema_documents_api_key_auth_and_function_views(api):
    """Regression: X-API-Key had no security scheme, and @extend_schema sat
    below @api_view on health/stats, so their documentation was dropped."""
    schema = api.get(reverse("schema"), {"format": "json"}).json()

    assert schema["components"]["securitySchemes"]["apiKeyAuth"] == {
        "type": "apiKey",
        "in": "header",
        "name": "X-API-Key",
        "description": schema["components"]["securitySchemes"]["apiKeyAuth"]["description"],
    }
    health = schema["paths"]["/api/v1/health/"]["get"]
    assert health["summary"] == "Service health"
    assert "503" in health["responses"]
    assert schema["paths"]["/api/v1/stats/"]["get"]["summary"] == "Usage analytics (admin only)"
    assert "/api/v1/conversations/{id}/export/" in schema["paths"]
    assert "/api/v1/auth/logout/" in schema["paths"]
