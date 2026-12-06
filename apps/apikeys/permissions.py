from rest_framework.permissions import BasePermission, IsAuthenticated

from apps.apikeys.models import APIKey


class HasAPIKeyScope(BasePermission):
    """Enforce the scope of API-key-authenticated requests.

    JWT and every other authentication method are unaffected. A ``read`` key
    may issue safe methods, plus POST on views that opt in through the
    ``read_scope_allows_post`` attribute — endpoints that are reads despite
    their verb (search). A ``write`` key may do everything.
    """

    message = "This API key's scope ('read') does not allow write operations."

    def has_permission(self, request, view):
        auth = getattr(request, "auth", None)
        if not isinstance(auth, APIKey):
            return True
        if auth.scope == APIKey.Scope.WRITE:
            return True
        if request.method == "POST" and getattr(view, "read_scope_allows_post", False):
            return True
        return request.method in ("GET", "HEAD", "OPTIONS")


class RejectAPIKeyAuthentication(BasePermission):
    """Refuse requests authenticated with a personal API key.

    Guards credential management: if a key could mint, list or revoke keys, a
    leaked key could create fresh credentials for itself and outlive its own
    revocation. Those endpoints therefore require an interactive (JWT) login.
    """

    message = "API keys cannot manage API keys or account credentials; sign in with a JWT."

    def has_permission(self, request, view):
        return not isinstance(getattr(request, "auth", None), APIKey)


# Permission stack for credential-management views: a signed-in human only.
INTERACTIVE_USER_ONLY = (IsAuthenticated, RejectAPIKeyAuthentication)
