from django.utils import timezone
from rest_framework.authentication import TokenAuthentication
from rest_framework.exceptions import AuthenticationFailed

from apps.users.models import ActiveSession


class SessionBoundTokenAuthentication(TokenAuthentication):
    """El token de la extensión vale mientras el usuario tenga una sesión web vigente."""

    def authenticate_credentials(self, key):
        user, token = super().authenticate_credentials(key)
        if not ActiveSession.objects.filter(
            user=user, is_trusted=True, expires_at__gt=timezone.now(),
        ).exists():
            token.delete()
            raise AuthenticationFailed('Tu sesión venció. Inicia sesión de nuevo en la web.')
        return user, token
