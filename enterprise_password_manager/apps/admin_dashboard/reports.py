"""Datos para el 'Informe Detallado de Estado de Usuarios'.

Reutiliza el cálculo de riesgo individual (``compute_user_risk``) y agrega la
información de dark web, MFA, duplicados y actividad de login para construir un
informe completo que se muestra en pantalla y se exporta a PDF.
"""
from datetime import timedelta

from django.db.models import Count
from django.utils import timezone

from apps.passwords.models import PasswordEntry
from apps.passwords.risk import compute_user_risk, risk_label, robustness_label
from apps.users.models import LoginHistory


def _risk_rows(users_qs):
    rows = []
    for user in users_qs:
        row = compute_user_risk(user)
        label, color = risk_label(row['total_risk_score'])
        row['risk_label'] = label
        row['risk_color'] = color
        rows.append(row)
    return rows


def build_report_data(users_qs, generated_by=None, group=None, days=30):
    """Construye el diccionario con toda la información del informe."""
    now = timezone.now()
    rows = _risk_rows(users_qs)

    total_users = len(rows)
    active_users = sum(1 for r in rows if r['user'].is_active)
    blocked_users = total_users - active_users
    users_with_mfa = sum(1 for r in rows if r['user'].mfa_enabled)
    users_without_mfa = sorted(
        [r for r in rows if not r['user'].mfa_enabled],
        key=lambda r: r['total_risk_score'], reverse=True,
    )

    total_passwords = sum(r['total_entries'] for r in rows)
    weak_total = sum(r['weak_passwords_count'] for r in rows)
    compromised_total = sum(r['compromised_count'] for r in rows)
    duplicate_users = sorted(
        [r for r in rows if r['has_duplicates']],
        key=lambda r: r['total_entries'], reverse=True,
    )

    risk_values = [r['total_risk_score'] for r in rows]
    robustness_values = [r['robustness_pct'] for r in rows]
    general_risk = round(sum(risk_values) / len(risk_values), 1) if risk_values else 0
    general_risk_label, general_risk_color = risk_label(general_risk)
    avg_robustness = round(sum(robustness_values) / len(robustness_values), 1) if robustness_values else 0
    avg_robustness_label, avg_robustness_color = robustness_label(avg_robustness)

    ranking = sorted(rows, key=lambda r: r['total_risk_score'], reverse=True)
    most_insecure = ranking[0] if ranking else None
    least_secure_users = ranking[:10]

    darkweb_users = sorted(
        [r for r in rows if r['compromised_count'] > 0],
        key=lambda r: r['compromised_count'], reverse=True,
    )
    most_darkweb = darkweb_users[0] if darkweb_users else None

    darkweb_entries = list(
        PasswordEntry.objects
        .filter(is_compromised=True, vault__user__in=users_qs)
        .select_related('vault__user')
        .order_by('-compromised_count', '-compromised_checked_at')[:100]
    )

    expired_total = PasswordEntry.objects.filter(
        is_deleted=False, is_obsolete=False,
        vault__user__in=users_qs, expires_at__lt=now,
    ).count()

    since = now - timedelta(days=days)
    failed_logins_qs = LoginHistory.objects.filter(
        user__in=users_qs, success=False, login_at__gte=since,
    )
    failed_by_user = list(
        failed_logins_qs.values('user__email', 'user__full_name')
        .annotate(count=Count('id')).order_by('-count')[:15]
    )
    recent_failed = list(
        failed_logins_qs.select_related('user').order_by('-login_at')[:25]
    )
    from apps.users.geo import get_country_for_ip
    for attempt in recent_failed:
        attempt.country = get_country_for_ip(attempt.ip_address)

    scope_label = group.name if group is not None else 'Toda la organización'

    return {
        'generated_at': now,
        'generated_by': generated_by,
        'scope_label': scope_label,
        'group': group,
        'days': days,
        # Totales
        'total_users': total_users,
        'active_users': active_users,
        'blocked_users': blocked_users,
        'users_with_mfa': users_with_mfa,
        'mfa_percentage': round((users_with_mfa / total_users * 100) if total_users else 0, 1),
        'mfa_missing_count': len(users_without_mfa),
        'total_passwords': total_passwords,
        'weak_total': weak_total,
        'compromised_total': compromised_total,
        'expired_total': expired_total,
        'duplicate_users_count': len(duplicate_users),
        'general_risk': general_risk,
        'general_risk_label': general_risk_label,
        'general_risk_color': general_risk_color,
        'avg_robustness': avg_robustness,
        'avg_robustness_label': avg_robustness_label,
        'avg_robustness_color': avg_robustness_color,
        # Rankings y destacados
        'user_risks': ranking,
        'most_insecure': most_insecure,
        'least_secure_users': least_secure_users,
        'darkweb_users': darkweb_users,
        'most_darkweb': most_darkweb,
        'darkweb_entries': darkweb_entries,
        'users_without_mfa': users_without_mfa,
        'duplicate_users': duplicate_users,
        # Actividad
        'failed_by_user': failed_by_user,
        'recent_failed': recent_failed,
    }
