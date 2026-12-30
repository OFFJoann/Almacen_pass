import hashlib
import uuid

from django.conf import settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.authtoken.models import Token

from apps.audit.models import AuditLog
from apps.notifications.models import Notification
from apps.users.models import ActiveSession, TrustedDevice, User, get_user_effective_policy

from .utils import get_client_ip, parse_user_agent

DEVICE_COOKIE_NAME = 'tico_device_id'
DEVICE_COOKIE_MAX_AGE = 63072000  # 2 años


def _cookie_secure():
    return getattr(settings, 'SESSION_COOKIE_SECURE', False)


def ensure_device_id(request):
    """Devuelve el identificador de dispositivo, generándolo y marcando la
    petición para que el middleware escriba la cookie en la respuesta."""
    device_id = request.COOKIES.get(DEVICE_COOKIE_NAME) or getattr(
        request, '_tico_device_id', None
    )
    if not device_id:
        device_id = uuid.uuid4().hex
        request._tico_set_device_cookie = True
    request._tico_device_id = device_id
    return device_id


def set_device_cookie(request, response):
    if not getattr(request, '_tico_set_device_cookie', False):
        return response
    device_id = getattr(request, '_tico_device_id', None)
    if device_id:
        response.set_cookie(
            DEVICE_COOKIE_NAME,
            device_id,
            max_age=DEVICE_COOKIE_MAX_AGE,
            httponly=True,
            samesite='Lax',
            secure=_cookie_secure(),
        )
    request._tico_set_device_cookie = False
    return response


def _find_device_for_fingerprint(user, fingerprint):
    if not fingerprint:
        return None
    return TrustedDevice.objects.filter(user=user, fingerprint=fingerprint).order_by('-last_seen').first()


def _consolidate_fingerprint_devices(user, fingerprint, keeper):
    if not fingerprint or keeper is None:
        return
    TrustedDevice.objects.filter(user=user, fingerprint=fingerprint).exclude(pk=keeper.pk).delete()


def _adopt_device_cookie(request, device):
    """Hace que la cookie del navegador apunte al registro existente."""
    if not device.device_id:
        return
    request._tico_device_id = device.device_id
    if request.COOKIES.get(DEVICE_COOKIE_NAME) != device.device_id:
        request._tico_set_device_cookie = True


def get_device_fingerprint(request):
    """Genera una huella estable del navegador/entorno (sin usar IP)."""
    ua = request.META.get('HTTP_USER_AGENT', '')
    accept_lang = request.META.get('HTTP_ACCEPT_LANGUAGE', '')
    sec_ch_ua = request.META.get('HTTP_SEC_CH_UA', '')
    sec_ch_ua_platform = request.META.get('HTTP_SEC_CH_UA_PLATFORM', '')
    sec_ch_ua_mobile = request.META.get('HTTP_SEC_CH_UA_MOBILE', '')
    raw = '|'.join([ua, accept_lang, sec_ch_ua, sec_ch_ua_platform, sec_ch_ua_mobile])
    return hashlib.sha256(raw.encode('utf-8', errors='ignore')).hexdigest()


def build_device_label(parsed):
    browser = parsed.get('browser') or ''
    os_name = parsed.get('os') or ''
    if browser and os_name:
        return f'{browser} en {os_name}'
    return browser or os_name or 'Dispositivo desconocido'


def device_limit_for_user(user):
    return get_user_effective_policy(user).get('max_devices', 0)


def approved_device_count(user, exclude_pk=None):
    qs = TrustedDevice.objects.filter(user=user, status=TrustedDevice.STATUS_APPROVED)
    if exclude_pk is not None:
        qs = qs.exclude(pk=exclude_pk)
    return qs.count()


def audit_device(action, device, actor=None, result='success', details=''):
    AuditLog.objects.create(
        user=actor if actor is not None else device.user,
        action=action,
        details=details,
        result=result,
        ip_address=device.ip_address or None,
        user_agent=device.user_agent,
        browser=device.browser,
        os=device.os,
        device=device.device_type,
    )


def notify_admins_new_device(device):
    admins = User.objects.filter(
        is_active=True, role__in=('superadmin', 'admin_usuarios')
    ).exclude(pk=device.user_id)
    url = reverse('admin_dashboard:devices')
    for admin in admins:
        Notification.objects.create(
            user=admin,
            title='Nuevo dispositivo pendiente',
            message=(
                f'{device.user.email} intentó acceder desde un dispositivo nuevo '
                f'({device.label or "desconocido"}). Requiere aprobación.'
            ),
            notification_type='security',
            action_url=url,
        )


def register_login_device(request, user):
    """Registra o reutiliza el dispositivo tras un login correcto.

    Usa una huella digital del navegador como identidad estable (funciona entre
    redes). Si el navegador perdió la cookie, la huella permite reutilizar el
    registro sin pedir aprobación de nuevo.
    """
    device_id = ensure_device_id(request)
    parsed = parse_user_agent(request.META.get('HTTP_USER_AGENT', ''))
    ip = get_client_ip(request)
    now = timezone.now()
    label = build_device_label(parsed)
    fingerprint = get_device_fingerprint(request)

    cookie_id = request.COOKIES.get(DEVICE_COOKIE_NAME)
    device = None
    if cookie_id:
        device = TrustedDevice.objects.filter(user=user, device_id=cookie_id).first()
        if device is not None:
            _consolidate_fingerprint_devices(user, device.fingerprint or fingerprint, device)

    if device is None and fingerprint:
        device = _find_device_for_fingerprint(user, fingerprint)
        if device is not None:
            _consolidate_fingerprint_devices(user, fingerprint, device)

    if device is None and not cookie_id and not fingerprint:
        device = TrustedDevice.objects.filter(user=user).order_by('-last_seen').first()

    created = device is None
    if created:
        device = TrustedDevice.objects.create(
            user=user,
            device_id=device_id,
            fingerprint=fingerprint,
            status=TrustedDevice.STATUS_PENDING,
            label=label,
            browser=parsed.get('browser', ''),
            os=parsed.get('os', ''),
            device_type=parsed.get('device', ''),
            user_agent=request.META.get('HTTP_USER_AGENT', ''),
            ip_address=ip,
            first_seen=now,
            last_seen=now,
        )
    else:
        previous_id = device.device_id
        if not device.device_id:
            device.device_id = device_id
        if fingerprint and not device.fingerprint:
            device.fingerprint = fingerprint
        _adopt_device_cookie(request, device)

        updates = {
            'label': label,
            'browser': parsed.get('browser', ''),
            'os': parsed.get('os', ''),
            'device_type': parsed.get('device', ''),
            'user_agent': request.META.get('HTTP_USER_AGENT', ''),
            'ip_address': ip,
            'last_seen': now,
        }
        if device.fingerprint != (fingerprint or ''):
            updates['fingerprint'] = fingerprint
            device.fingerprint = fingerprint
        if device.device_id != previous_id:
            updates['device_id'] = device.device_id
        TrustedDevice.objects.filter(pk=device.pk).update(**updates)
        device.label = updates['label']
        device.browser = updates['browser']
        device.os = updates['os']
        device.device_type = updates['device_type']
        device.ip_address = ip
        device.last_seen = now
        _consolidate_fingerprint_devices(user, device.fingerprint or fingerprint, device)

    if user.is_superadmin():
        if device.status != TrustedDevice.STATUS_APPROVED:
            device.status = TrustedDevice.STATUS_APPROVED
            device.reviewed_by = user
            device.reviewed_at = now
            device.review_note = 'Auto-aprobado (superadministrador)'
            device.save(update_fields=[
                'status', 'reviewed_by', 'reviewed_at', 'review_note',
            ])
    elif created:
        notify_admins_new_device(device)
        audit_device(
            'DEVICE_APPROVAL_REQUESTED',
            device,
            actor=user,
            result='pending',
            details=f'Solicitud de acceso desde un dispositivo nuevo: {label}',
        )

    return device


def resolve_request_device(request, user):
    """Devuelve el TrustedDevice de la petición usando huella estable."""
    device_id = request.COOKIES.get(DEVICE_COOKIE_NAME)
    if device_id:
        device = TrustedDevice.objects.filter(user=user, device_id=device_id).first()
        if device is not None:
            fp = device.fingerprint or get_device_fingerprint(request)
            _consolidate_fingerprint_devices(user, fp, device)
            if not device.fingerprint and fp:
                device.fingerprint = fp
                TrustedDevice.objects.filter(pk=device.pk).update(fingerprint=fp)
            return device

    fp = get_device_fingerprint(request)
    device = _find_device_for_fingerprint(user, fp)
    if device is not None:
        if not device.device_id:
            device.device_id = ensure_device_id(request)
            device.save(update_fields=['device_id'])
        _adopt_device_cookie(request, device)
        _consolidate_fingerprint_devices(user, fp or device.fingerprint, device)
        TrustedDevice.objects.filter(pk=device.pk).update(last_seen=timezone.now())
        device.last_seen = timezone.now()
        if not device.fingerprint and fp:
            device.fingerprint = fp
            device.save(update_fields=['fingerprint'])
        return device

    return register_login_device(request, user)


def can_approve_device(device):
    limit = device_limit_for_user(device.user)
    if limit <= 0:
        return True, ''
    approved = approved_device_count(device.user, exclude_pk=device.pk)
    if approved >= limit:
        return False, (
            f'El usuario alcanzó el límite de {limit} dispositivo(s) aprobado(s) '
            'según la política de su grupo. Revoca un dispositivo antes de aprobar otro.'
        )
    return True, ''


def approve_device(device, by, note=''):
    allowed, reason = can_approve_device(device)
    if not allowed:
        return False, reason

    device.status = TrustedDevice.STATUS_APPROVED
    device.reviewed_by = by
    device.reviewed_at = timezone.now()
    device.review_note = note
    device.save(update_fields=['status', 'reviewed_by', 'reviewed_at', 'review_note'])

    ActiveSession.objects.filter(user=device.user).update(is_trusted=True)

    audit_device(
        'DEVICE_APPROVED', device, actor=by,
        details=f'Dispositivo aprobado para {device.user.email}: {device.label}',
    )
    Notification.objects.create(
        user=device.user,
        title='Acceso desde nuevo dispositivo aprobado',
        message=f'Un administrador aprobó el acceso desde {device.label or "un nuevo dispositivo"}.',
        notification_type='success',
        action_url=reverse('passwords:vault'),
    )
    return True, ''


def reject_device(device, by, note=''):
    device.status = TrustedDevice.STATUS_REJECTED
    device.reviewed_by = by
    device.reviewed_at = timezone.now()
    device.review_note = note
    device.save(update_fields=['status', 'reviewed_by', 'reviewed_at', 'review_note'])

    ActiveSession.objects.filter(user=device.user).delete()
    Token.objects.filter(user=device.user).delete()

    audit_device(
        'DEVICE_REJECTED', device, actor=by,
        details=f'Dispositivo rechazado para {device.user.email}: {device.label}',
    )
    Notification.objects.create(
        user=device.user,
        title='Acceso desde nuevo dispositivo rechazado',
        message=f'Un administrador rechazó el acceso desde {device.label or "un nuevo dispositivo"}.',
        notification_type='error',
        action_url=reverse('authentication:login'),
    )
    return True, ''


def revoke_device(device, by, note=''):
    device.status = TrustedDevice.STATUS_REVOKED
    device.reviewed_by = by
    device.reviewed_at = timezone.now()
    device.review_note = note
    device.save(update_fields=['status', 'reviewed_by', 'reviewed_at', 'review_note'])

    ActiveSession.objects.filter(user=device.user).delete()
    Token.objects.filter(user=device.user).delete()

    audit_device(
        'DEVICE_REVOKED', device, actor=by,
        details=f'Acceso revocado para {device.user.email}: {device.label}',
    )
    Notification.objects.create(
        user=device.user,
        title='Acceso desde dispositivo revocado',
        message=f'Un administrador revocó el acceso desde {device.label or "un dispositivo"}.',
        notification_type='warning',
        action_url=reverse('authentication:login'),
    )
    return True, ''
