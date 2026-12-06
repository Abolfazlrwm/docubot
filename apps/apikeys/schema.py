"""OpenAPI description of X-API-Key authentication (drf-spectacular extension).

Registering the scheme lets Swagger UI's "Authorize" dialog accept a personal
``dbk_`` key next to the JWT bearer token, and marks every endpoint that
accepts keys accordingly.
"""

from drf_spectacular.extensions import OpenApiAuthenticationExtension


class APIKeyAuthenticationScheme(OpenApiAuthenticationExtension):
    target_class = "apps.apikeys.authentication.APIKeyAuthentication"
    name = "apiKeyAuth"

    def get_security_definition(self, auto_schema):
        return {
            "type": "apiKey",
            "in": "header",
            "name": "X-API-Key",
            "description": "Personal API key (dbk_...). Scopes: read (safe methods + search) "
            "or write. Cannot manage keys or change passwords.",
        }
