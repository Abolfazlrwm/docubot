from django.contrib.auth import get_user_model
from drf_spectacular.utils import extend_schema
from rest_framework import generics, permissions, status
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.views import (
    TokenBlacklistView,
    TokenObtainPairView,
    TokenRefreshView,
)

from apps.apikeys.permissions import INTERACTIVE_USER_ONLY
from apps.apikeys.throttling import APIKeyRateThrottle
from apps.users import services
from apps.users.serializers import PasswordChangeSerializer, RegisterSerializer, UserSerializer

User = get_user_model()


@extend_schema(tags=["auth"], summary="Register a new user")
class RegisterView(generics.CreateAPIView):
    """Create a new user account. No authentication required."""

    queryset = User.objects.all()
    serializer_class = RegisterSerializer
    permission_classes = [permissions.AllowAny]
    throttle_classes = [ScopedRateThrottle, APIKeyRateThrottle]
    throttle_scope = "auth"


@extend_schema(tags=["auth"], summary="Log in and obtain access/refresh tokens")
class LoginView(TokenObtainPairView):
    permission_classes = [permissions.AllowAny]
    # Brute-force protection: the auth scope also covers register/refresh.
    throttle_classes = [ScopedRateThrottle, APIKeyRateThrottle]
    throttle_scope = "auth"


@extend_schema(tags=["auth"], summary="Refresh an access token")
class RefreshView(TokenRefreshView):
    permission_classes = [permissions.AllowAny]
    throttle_classes = [ScopedRateThrottle, APIKeyRateThrottle]
    throttle_scope = "auth"


@extend_schema(
    tags=["auth"],
    summary="Log out (revoke a refresh token)",
    description=(
        "Blacklists the given refresh token so it can no longer mint access tokens. "
        "The short-lived access token stays valid until it expires; clients should "
        "discard it. Revoking an already revoked or expired token answers 401."
    ),
)
class LogoutView(TokenBlacklistView):
    # Possession of the refresh token is the credential, as for /refresh/.
    permission_classes = [permissions.AllowAny]
    throttle_classes = [ScopedRateThrottle, APIKeyRateThrottle]
    throttle_scope = "auth"


@extend_schema(
    tags=["auth"],
    summary="Change my password (signs out every session)",
    description=(
        "Requires the current password. On success every outstanding refresh token "
        "of the account is revoked, so other devices must sign in again. Not "
        "available to API keys."
    ),
    request=PasswordChangeSerializer,
    responses={204: None},
)
class PasswordChangeView(APIView):
    permission_classes = INTERACTIVE_USER_ONLY
    # The current-password check is a guessing oracle: rate-limit it like login.
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"

    def post(self, request):
        serializer = PasswordChangeSerializer(data=request.data, context={"user": request.user})
        serializer.is_valid(raise_exception=True)
        services.change_password(request.user, serializer.validated_data["new_password"])
        return Response(status=status.HTTP_204_NO_CONTENT)


@extend_schema(tags=["auth"], summary="Get the authenticated user")
class MeView(generics.RetrieveAPIView):
    serializer_class = UserSerializer

    def get_object(self):
        return self.request.user
