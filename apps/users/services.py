"""Business logic for user accounts."""

from django.contrib.auth.password_validation import validate_password
from django.db import transaction
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from apps.users.models import User


def register_user(*, username: str, email: str, password: str) -> User:
    """Create an active user with a validated password and a lowercase email."""
    email = email.strip().lower()
    candidate = User(username=username, email=email)
    validate_password(password, user=candidate)
    return User.objects.create_user(username=username, email=email, password=password)


def change_password(user: User, new_password: str) -> int:
    """Set a new (already validated) password and sign out every session.

    All of the user's outstanding refresh tokens are blacklisted in the same
    transaction, so a session opened with the old password cannot mint new
    access tokens. Returns how many refresh tokens were revoked. Access tokens
    already issued stay valid until they expire (ACCESS_TOKEN_LIFETIME).
    """
    with transaction.atomic():
        user.set_password(new_password)
        user.save(update_fields=["password"])
        return revoke_refresh_tokens(user)


def revoke_refresh_tokens(user: User) -> int:
    """Blacklist every refresh token of `user` that is not blacklisted yet."""
    outstanding = OutstandingToken.objects.filter(user=user, blacklistedtoken__isnull=True)
    created = BlacklistedToken.objects.bulk_create(
        [BlacklistedToken(token=token) for token in outstanding],
        ignore_conflicts=True,
    )
    return len(created)
