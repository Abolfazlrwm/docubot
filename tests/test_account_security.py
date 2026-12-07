"""Logout (refresh-token revocation) and password change."""

import pytest
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIClient

from apps.apikeys.models import APIKey
from apps.users.services import revoke_refresh_tokens
from tests.factories import PASSWORD

pytestmark = pytest.mark.django_db

LOGIN_URL = reverse("users:login")
REFRESH_URL = reverse("users:token-refresh")
LOGOUT_URL = reverse("users:logout")
PASSWORD_URL = reverse("users:password-change")
NEW_PASSWORD = "an0ther-Strong-passphrase"


def login(user, password=PASSWORD) -> dict:
    response = APIClient().post(
        LOGIN_URL, {"username": user.username, "password": password}, format="json"
    )
    assert response.status_code == status.HTTP_200_OK, response.data
    return response.data


def refresh(token: str):
    return APIClient().post(REFRESH_URL, {"refresh": token}, format="json")


def bearer(access: str) -> APIClient:
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
    return client


class TestLogout:
    def test_logout_revokes_the_refresh_token(self, api, user):
        tokens = login(user)

        response = api.post(LOGOUT_URL, {"refresh": tokens["refresh"]}, format="json")

        assert response.status_code == status.HTTP_200_OK
        assert refresh(tokens["refresh"]).status_code == status.HTTP_401_UNAUTHORIZED

    def test_logout_only_ends_that_session(self, api, user):
        laptop, phone = login(user), login(user)

        api.post(LOGOUT_URL, {"refresh": laptop["refresh"]}, format="json")

        assert refresh(phone["refresh"]).status_code == status.HTTP_200_OK

    def test_logging_out_twice_is_rejected(self, api, user):
        tokens = login(user)
        api.post(LOGOUT_URL, {"refresh": tokens["refresh"]}, format="json")

        again = api.post(LOGOUT_URL, {"refresh": tokens["refresh"]}, format="json")

        assert again.status_code == status.HTTP_401_UNAUTHORIZED

    def test_garbage_token_is_rejected(self, api):
        response = api.post(LOGOUT_URL, {"refresh": "not-a-jwt"}, format="json")

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    def test_missing_token_is_a_validation_error(self, api):
        response = api.post(LOGOUT_URL, {}, format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST


class TestPasswordChange:
    def test_changes_password_and_signs_out_every_session(self, user):
        laptop, phone = login(user), login(user)

        response = bearer(laptop["access"]).post(
            PASSWORD_URL,
            {"current_password": PASSWORD, "new_password": NEW_PASSWORD},
            format="json",
        )

        assert response.status_code == status.HTTP_204_NO_CONTENT
        user.refresh_from_db()
        assert user.check_password(NEW_PASSWORD)
        assert refresh(laptop["refresh"]).status_code == status.HTTP_401_UNAUTHORIZED
        assert refresh(phone["refresh"]).status_code == status.HTTP_401_UNAUTHORIZED
        assert login(user, NEW_PASSWORD)["access"]

    def test_wrong_current_password_is_rejected(self, auth_api, user):
        response = auth_api.post(
            PASSWORD_URL,
            {"current_password": "wrong", "new_password": NEW_PASSWORD},
            format="json",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "current_password" in response.data
        user.refresh_from_db()
        assert user.check_password(PASSWORD)

    def test_weak_new_password_is_rejected(self, auth_api, user):
        response = auth_api.post(
            PASSWORD_URL, {"current_password": PASSWORD, "new_password": "123"}, format="json"
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "new_password" in response.data
        user.refresh_from_db()
        assert user.check_password(PASSWORD)

    def test_new_password_must_differ(self, auth_api):
        response = auth_api.post(
            PASSWORD_URL, {"current_password": PASSWORD, "new_password": PASSWORD}, format="json"
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "new_password" in response.data

    def test_requires_authentication(self, api):
        response = api.post(
            PASSWORD_URL,
            {"current_password": PASSWORD, "new_password": NEW_PASSWORD},
            format="json",
        )

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    def test_api_keys_cannot_change_the_password(self, api, user):
        _key, raw = APIKey.generate(user=user, name="ci", scope=APIKey.Scope.WRITE)
        api.credentials(HTTP_X_API_KEY=raw)

        response = api.post(
            PASSWORD_URL,
            {"current_password": PASSWORD, "new_password": NEW_PASSWORD},
            format="json",
        )

        assert response.status_code == status.HTTP_403_FORBIDDEN
        user.refresh_from_db()
        assert user.check_password(PASSWORD)

    def test_is_rate_limited_like_login(self, auth_api, settings):
        settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]["auth"] = "2/min"
        payload = {"current_password": "guess", "new_password": NEW_PASSWORD}

        codes = [auth_api.post(PASSWORD_URL, payload, format="json").status_code for _ in range(3)]

        assert codes[-1] == status.HTTP_429_TOO_MANY_REQUESTS


def test_revoke_refresh_tokens_is_idempotent(user):
    login(user)
    login(user)

    assert revoke_refresh_tokens(user) == 2
    assert revoke_refresh_tokens(user) == 0
