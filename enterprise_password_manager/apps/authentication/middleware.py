import re
from django.contrib.auth import logout
from django.contrib import messages
from django.http import HttpResponseRedirect, JsonResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django.conf import settings
from apps.users.models import ActiveSession, TrustedDevice
from apps.authentication.utils import parse_user_agent
from apps.authentication.device_access import resolve_request_device, set_device_cookie


PUBLIC_PREFIXES = (
    '/auth/',
    '/sso/login',
    '/sso/callback',
    '/admin/',
    '/api/',
    '/__debug__/',
    '/static/',
    '/media/',
    '/link/',
)


class RequireLoginMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not request.path.startswith(PUBLIC_PREFIXES):
            if not request.user.is_authenticated:
                login_url = reverse(settings.LOGIN_URL)
                return redirect(f'{login_url}?next={request.path}', permanent=True)
        return self.get_response(request)


class SecurityHeadersMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response['X-Content-Type-Options'] = 'nosniff'
        response['X-Frame-Options'] = 'DENY'
        response['X-XSS-Protection'] = '1; mode=block'
        response['Referrer-Policy'] = 'strict-origin-when-cross-origin'
        response['Permissions-Policy'] = 'camera=(), microphone=(), geolocation=()'
        if not settings.DEBUG:
            response['Strict-Transport-Security'] = 'max-age=31536000; includeSubDomains; preload'
        return response


class SessionSecurityMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated:
            now = timezone.now()
            session_key = request.session.session_key

            ActiveSession.objects.filter(
                user=request.user,
                expires_at__lt=now
            ).delete()

            if session_key:
                is_registered = ActiveSession.objects.filter(
                    user=request.user,
                    session_key=session_key,
                    expires_at__gt=now,
                ).exists()
                if not is_registered:
                    messages.error(
                        request,
                        _('Solo se permite una sesión activa. Tu sesión se cerró porque se inició sesión desde otro dispositivo o navegador.'),
                    )
                    logout(request)
                    return HttpResponseRedirect(reverse('authentication:login'))
        return self.get_response(request)


class DeviceApprovalMiddleware:
    """Exige que el dispositivo desde el que se inicia sesión esté aprobado.

    Los dispositivos nuevos quedan en estado pendiente y el usuario es
    redirigido a una página de espera hasta que un administrador los apruebe.
    Aplica tanto al login local como al SSO porque ambos crean la sesión y el
    registro del dispositivo antes de continuar.
    """

    # El admin de Django y la API quedan fuera del bypass: si un usuario llega
    # con una sesión web sin dispositivo aprobado, también se le bloquea ahí.
    DEVICE_EXEMPT_PREFIXES = tuple(
        prefix for prefix in PUBLIC_PREFIXES if prefix not in ('/admin/', '/api/')
    )

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated:
            device = resolve_request_device(request, request.user)
            is_approved = device.status == TrustedDevice.STATUS_APPROVED
            if not is_approved and not request.path.startswith(self.DEVICE_EXEMPT_PREFIXES):
                if request.path.startswith('/api/'):
                    response = JsonResponse(
                        {
                            'error': 'Dispositivo pendiente de aprobación por un administrador.',
                            'code': 'device_pending',
                        },
                        status=403,
                    )
                else:
                    response = HttpResponseRedirect(reverse('authentication:device_pending'))
                return set_device_cookie(request, response)
        response = self.get_response(request)
        return set_device_cookie(request, response)


class UpdateActivityMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated:
            session_key = request.session.session_key
            if session_key:
                ActiveSession.objects.filter(
                    user=request.user,
                    session_key=session_key
                ).update(last_activity=timezone.now())
                User = request.user.__class__
                User.objects.filter(pk=request.user.pk).update(
                    last_activity=timezone.now()
                )
        return self.get_response(request)


class ForcePasswordChangeMiddleware:
    """Obliga a cambiar la contraseña temporal/forzada antes de navegar.

    Si el usuario autenticado tiene force_password_change=True, cualquier
    solicitud (salvo la propia página de cambio, el logout y la verificación
    MFA para completar el login) lo redirige a la página de cambio.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, 'user', None)
        if user is not None and user.is_authenticated and getattr(user, 'force_password_change', False):
            path = request.path
            # No redirigir peticiones de estáticos/media/api para no romper el render.
            if path.startswith(('/static/', '/media/', '/api/', '/__debug__/')):
                return self.get_response(request)
            allowed = (
                reverse('authentication:force_password_change'),
                reverse('authentication:logout'),
                reverse('authentication:mfa_verify'),
                reverse('authentication:device_pending'),
            )
            if path not in allowed:
                return redirect('authentication:force_password_change')
        return self.get_response(request)
