import json
import csv
import io
import logging
import uuid
import secrets as _secrets
from collections import Counter
from datetime import timedelta
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.shortcuts import render, redirect, get_object_or_404
from django.template.loader import render_to_string
from django.http import JsonResponse, HttpResponse
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_POST
from django.db import transaction
from django.db.models import Q, Count, F
from apps.secrets.models import Secret, SecretShare
from apps.notifications.models import Notification
from .models import (
    PasswordEntry, Folder, Category, Tag, Vault, Share, ShareRequest, ShareAccessLog, PasswordHistory,
    SharedPassword, folder_tree_for_user, flatten_folder_tree,
)
from .forms import (PasswordEntryForm, FolderForm, CategoryForm, TagForm,
                     ShareForm, ShareRequestForm, TransferOwnershipForm,
                     ImportForm, ExportForm)
from .encryption import generate_password, generate_passphrase, passphrase_entropy, calculate_entropy, password_strength, strength_percentage
from apps.mailer.services import domain_from_url
from urllib.parse import urlparse


logger = logging.getLogger('apps.passwords')


_STRENGTH_COLORS = {
    'Muy Fuerte': 'dark',
    'Fuerte': 'success',
    'Buena': 'info',
    'Débil': 'warning',
    'Muy Débil': 'danger',
}


def _strength_color(label):
    return _STRENGTH_COLORS.get(label, 'secondary')


def _find_folder_node(nodes, folder_id):
    fid = str(folder_id)
    for node in nodes:
        if str(node['folder'].id) == fid:
            return node
        found = _find_folder_node(node['children'], fid)
        if found:
            return found
    return None


def _collect_folder_ids(node, acc):
    for child in node['children']:
        acc.append(str(child['folder'].id))
        _collect_folder_ids(child, acc)


def _accessible_entries(user):
    """Entries que el usuario puede ver: propias o compartidas (activas).

    Usa Subquery/Exists en lugar de joins con DISTINCT para evitar el
    escalamiento por la relación shares/grupos."""
    from django.db.models import Exists, OuterRef
    active_shares = Share.objects.filter(
        Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now()),
        entry_id=OuterRef('pk'), is_revoked=False,
    )
    shared_user = active_shares.filter(shared_with_user=user)
    shared_group = active_shares.filter(shared_with_group__members=user)
    return PasswordEntry.objects.filter(
        is_deleted=False, is_obsolete=False,
    ).filter(
        Q(vault__user=user) |
        Exists(shared_user) |
        Exists(shared_group)
    ).select_related('vault__user', 'folder', 'category')


def _base_vault_entries(request, vault):
    """Queryset de registros propios (no eliminados/obsoletos) aplicando los
    filtros de la bóveda (carpeta + subcarpetas, categoría, etiqueta, búsqueda,
    sensibilidad y favoritos)."""
    entries = PasswordEntry.objects.filter(
        vault=vault, is_deleted=False, is_obsolete=False
    ).select_related('folder', 'category').prefetch_related('tags')

    folder_id = request.GET.get('folder')
    category_id = request.GET.get('category')
    tag_id = request.GET.get('tag')
    search = request.GET.get('search', '')
    sensitivity = request.GET.get('sensitivity')
    favorite = request.GET.get('favorite')
    expiry = request.GET.get('expiry')

    if folder_id:
        tree = folder_tree_for_user(request.user)
        node = _find_folder_node(tree, folder_id)
        ids = [folder_id]
        if node:
            _collect_folder_ids(node, ids)
        entries = entries.filter(folder_id__in=ids)
    if category_id:
        entries = entries.filter(category_id=category_id)
    if tag_id:
        entries = entries.filter(tags__id=tag_id)
    if search:
        entries = entries.filter(name__icontains=search)
    if sensitivity:
        entries = entries.filter(sensitivity=sensitivity)
    if favorite:
        entries = entries.filter(is_favorite=True)
    if expiry == 'expired':
        entries = entries.filter(expires_at__isnull=False, expires_at__lt=timezone.now())
    elif expiry == 'soon':
        from apps.secrets.models import EXPIRY_WARNING_DAYS
        now = timezone.now()
        threshold = now + timezone.timedelta(days=EXPIRY_WARNING_DAYS)
        entries = entries.filter(expires_at__isnull=False, expires_at__gte=now, expires_at__lte=threshold)
    return entries


def _annotate_strength(entries):
    for entry in entries:
        if entry.password_strength:
            entry.strength_info = {
                'label': entry.password_strength,
                'color': _strength_color(entry.password_strength),
                'entropy': entry.password_entropy,
            }
        else:
            entry.strength_info = None


@login_required
def vault_view(request):
    vault, created = Vault.objects.get_or_create(user=request.user)
    categories = Category.objects.filter(user=request.user)
    tags = Tag.objects.filter(user=request.user)

    all_entries = PasswordEntry.objects.filter(
        vault=vault, is_deleted=False, is_obsolete=False
    )

    folder_tree = folder_tree_for_user(request.user)
    folder_flat = flatten_folder_tree(folder_tree)
    all_count = all_entries.count()

    from apps.users.models import User as AppUser, Group as AppGroup
    users_available = AppUser.objects.filter(is_active=True).exclude(pk=request.user.pk).order_by('email')
    groups_available = AppGroup.objects.all().order_by('name')

    filtered = _base_vault_entries(request, vault)
    total_entries = filtered.count()
    initial_count = 20
    entries = list(filtered[:initial_count])
    _annotate_strength(entries)

    folder_id = request.GET.get('folder')
    category_id = request.GET.get('category')
    tag_id = request.GET.get('tag')
    search = request.GET.get('search', '')
    sensitivity = request.GET.get('sensitivity')
    favorite = request.GET.get('favorite')
    expiry = request.GET.get('expiry')

    shared_with_me = Share.objects.filter(
        Q(shared_with_user=request.user) | Q(shared_with_group__members=request.user),
        is_revoked=False,
        entry__is_deleted=False,
        entry__is_obsolete=False,
    ).filter(
        Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now())
    ).select_related('entry', 'shared_by')

    # Tras un step-up SSO de exportación, la bóveda dispara la descarga del
    # archivo automáticamente para no dejar la pestaña colgada en el IdP.
    auto_export = request.session.pop('auto_export_after_stepup', False)
    export_stepup_query = request.session.pop('export_stepup_query', '') if auto_export else ''

    return render(request, 'passwords/vault.html', {
        'vault': vault,
        'folder_tree': folder_tree,
        'folder_flat': folder_flat,
        'users_available': users_available,
        'groups_available': groups_available,
        'all_count': all_count,
        'categories': categories,
        'tags': tags,
        'entries': entries,
        'total_entries': total_entries,
        'initial_count': initial_count,
        'shared_entries': shared_with_me,
        'active_folder': folder_id,
        'active_category': category_id,
        'active_tag': tag_id,
        'search': search,
        'active_sensitivity': sensitivity,
        'favorite_filter': favorite,
        'active_expiry': expiry,
        'show_onboarding': (not request.user.onboarding_completed) or request.GET.get('tour') == '1',
        'auto_export_after_stepup': auto_export,
        'export_stepup_query': export_stepup_query,
    })


@login_required
def vault_entries_partial(request):
    """Devuelve un lote de filas de registros (HTML) para carga progresiva
    en la bóveda. Parámetros: offset, limit y los filtros habituales."""
    vault, _ = Vault.objects.get_or_create(user=request.user)
    filtered = _base_vault_entries(request, vault)
    total = filtered.count()
    try:
        offset = int(request.GET.get('offset', 0))
        limit = int(request.GET.get('limit', 20))
    except (TypeError, ValueError):
        offset, limit = 0, 20
    if offset < 0:
        offset = 0
    if limit <= 0 or limit > 100:
        limit = 20
    batch = filtered[offset:offset + limit]
    _annotate_strength(batch)
    return render(request, 'passwords/includes/vault_rows.html', {'entries': batch})


@login_required
def entry_create(request):
    vault, created = Vault.objects.get_or_create(user=request.user)

    if request.method == 'POST':
        form = PasswordEntryForm(request.POST, user=request.user)
        if form.is_valid():
            entry = form.save(commit=False)
            entry.vault = vault
            entry.set_username(form.cleaned_data.get('username', ''))
            entry.set_password(form.cleaned_data.get('password', ''))
            entry.set_notes(form.cleaned_data.get('notes', ''))
            pwd = form.cleaned_data.get('password', '')
            entry.save()
            form.save_m2m()
            if pwd:
                from apps.passwords.tasks import check_entry_hibp
                check_entry_hibp.delay(entry.pk)

            from apps.audit.models import AuditLog
            AuditLog.objects.create(
                user=request.user,
                action='PASSWORD_CREATED',
                details=f'Created password: {entry.name}',
                result='success',
                ip_address=request.META.get('REMOTE_ADDR', ''),
            )

            from apps.mailer.tasks import notify_event_task
            notify_event_task.delay('password_created', {
                'usuario': request.user.email,
                'nombre_servicio': entry.name,
                'dominio': domain_from_url(entry.url),
                'url': entry.url or '/',
                'riesgo_actual': entry.get_sensitivity_display(),
            })
            if entry.is_compromised:
                notify_event_task.delay('password_compromised', {
                    'usuario': request.user.email,
                    'nombre_servicio': entry.name,
                    'dominio': domain_from_url(entry.url),
                    'url': entry.url or '/',
                    'riesgo_actual': entry.get_sensitivity_display(),
                }, recipients=[request.user.email])

            if entry.is_compromised:
                messages.warning(request, _('Esta contraseña ha sido expuesta en filtraciones de datos. Se recomienda cambiarla.'))
            messages.success(request, _('Contraseña creada exitosamente'))
            return redirect('passwords:vault')
    else:
        form = PasswordEntryForm(user=request.user)
        initial = {}
        folder_id = request.GET.get('folder')
        category_id = request.GET.get('category')
        if folder_id:
            initial['folder'] = folder_id
        if category_id:
            initial['category'] = category_id
        form.initial = initial

    return render(request, 'passwords/entry_form.html', {
        'form': form,
        'title': _('Nueva Contraseña'),
    })


@login_required
def entry_edit(request, pk):
    entry = get_object_or_404(_accessible_entries(request.user), pk=pk)

    is_owner = entry.vault.user_id == request.user.pk
    if not is_owner:
        can_edit = Share.objects.filter(
            entry=entry, is_revoked=False, permission='write'
        ).filter(
            Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now())
        ).filter(
            Q(shared_with_user=request.user) | Q(shared_with_group__members=request.user)
        ).exists()
        if not can_edit:
            raise PermissionDenied(_('No tienes permiso para editar esta contraseña.'))

    is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    render_edit_partial = lambda: render_to_string(  # noqa: E731
        'passwords/includes/entry_form_partial.html',
        {'form': form, 'title': _('Editar Contraseña'), 'entry': entry}, request=request,
    )

    if request.method == 'POST':
        form = PasswordEntryForm(request.POST, instance=entry, user=request.user)
        if form.is_valid():
            old_expires_at = entry.expires_at
            entry = form.save(commit=False)
            changes = []

            old_password = entry.get_password()
            new_password = form.cleaned_data.get('password', '')
            if new_password and old_password != new_password:
                changes.append('Contraseña')

            old_username = entry.get_username()
            new_username = form.cleaned_data.get('username', '')
            if old_username != new_username:
                changes.append('Usuario')

            old_notes = entry.get_notes()
            new_notes = form.cleaned_data.get('notes', '')
            if old_notes != new_notes:
                changes.append('Notas')

            if changes:
                PasswordHistory.objects.create(
                    entry=entry,
                    password_encrypted=entry.password_encrypted,
                    password_nonce=entry.password_nonce,
                    password_salt=entry.password_salt,
                    changed_by=request.user,
                    changes_summary=', '.join(changes),
                )
                if 'Contraseña' in changes:
                    entry.set_password(new_password)
                if 'Usuario' in changes:
                    entry.set_username(new_username)
                if 'Notas' in changes:
                    entry.set_notes(new_notes)
                entry.version += 1
            if old_expires_at != entry.expires_at:
                entry.expiry_notified_at = None
            entry.save()
            form.save_m2m()
            if 'Contraseña' in changes:
                from apps.passwords.tasks import check_entry_hibp
                check_entry_hibp.delay(entry.pk)

            from apps.audit.models import AuditLog
            AuditLog.objects.create(
                user=request.user,
                action='PASSWORD_EDITED',
                details=f'Edited password: {entry.name}',
                result='success',
                ip_address=request.META.get('REMOTE_ADDR', ''),
            )

            from apps.mailer.tasks import notify_event_task
            notify_event_task.delay('password_modified', {
                'usuario': request.user.email,
                'nombre_servicio': entry.name,
                'dominio': domain_from_url(entry.url),
                'url': entry.url or '/',
            })

            if is_ajax:
                return JsonResponse({'status': 'ok', 'message': _('Contraseña actualizada exitosamente')})
            messages.success(request, _('Contraseña actualizada exitosamente'))
            return redirect('passwords:vault')
    else:
        form = PasswordEntryForm(instance=entry, user=request.user)
        form.initial.update({
            'username': entry.get_username(),
            'password': entry.get_password(),
            'notes': entry.get_notes(),
        })

    if is_ajax:
        if form.errors:
            return JsonResponse({'status': 'error', 'html': render_edit_partial()})
        return HttpResponse(render_edit_partial(), content_type='text/html')

    return render(request, 'passwords/entry_form.html', {
        'form': form,
        'title': _('Editar Contraseña'),
        'entry': entry,
    })


@login_required
def entry_transfer_owner(request, pk):
    """Transfiere la propiedad de un registro a otro usuario activo.

    Solo el dueño actual puede realizar la transferencia. Al confirmarla:
      - El registro pasa a la bóveda del nuevo dueño.
      - Se limpian carpeta, categoría y etiquetas (pertenecen al dueño anterior).
      - Se revocan todas las comparticiones activas y se cancelan las
        solicitudes pendientes.
    """
    entry = get_object_or_404(
        PasswordEntry, pk=pk, vault__user=request.user,
        is_deleted=False, is_obsolete=False,
    )
    is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'

    def render_partial(form_obj):
        return render_to_string(
            'passwords/includes/transfer_owner_form_partial.html',
            {'form': form_obj, 'entry': entry},
            request=request,
        )

    if request.method == 'POST':
        form = TransferOwnershipForm(request.POST, user=request.user, entry=entry)
        if form.is_valid():
            target_user = form.cleaned_data['target_user']
            old_owner = request.user
            now = timezone.now()

            # Revocar accesos compartidos y cancelar solicitudes pendientes.
            Share.objects.filter(entry=entry, is_revoked=False).update(
                is_revoked=True, revoked_at=now,
            )
            ShareRequest.objects.filter(entry=entry, status='pending').update(
                status='cancelled', responded_by=old_owner, responded_at=now,
            )

            # Mover el registro a la bóveda del nuevo dueño.
            target_vault, _created = Vault.objects.get_or_create(user=target_user)
            entry.vault = target_vault
            entry.folder = None
            entry.category = None
            entry.save(update_fields=['vault', 'folder', 'category', 'updated_at'])
            entry.tags.clear()

            from apps.audit.models import AuditLog
            AuditLog.objects.create(
                user=old_owner,
                action='PASSWORD_TRANSFERRED',
                details=(
                    f'Ownership transferred: {entry.name} '
                    f'from {old_owner.email} to {target_user.email}'
                ),
                result='success',
                ip_address=request.META.get('REMOTE_ADDR', ''),
            )

            Notification.objects.create(
                user=target_user,
                title=_('Registro transferido a tu bóveda'),
                message=_('%(owner)s te transfirió la propiedad del registro «%(entry)s».')
                         % {'owner': old_owner.full_name or old_owner.email,
                            'entry': entry.name},
                notification_type='success',
                action_url=reverse('passwords:detail', kwargs={'pk': entry.pk}),
            )

            from apps.mailer.tasks import notify_event_task
            notify_event_task.delay('password_shared', {
                'compartido_por': old_owner.email,
                'compartido_con': target_user.email,
                'nombre_servicio': entry.name,
                'url': entry.url or '/',
            }, recipients=[target_user.email])

            messages.success(
                request,
                _('El registro «%(entry)s» ahora pertenece a %(user)s.')
                % {'entry': entry.name, 'user': target_user.email},
            )
            if is_ajax:
                return JsonResponse({'status': 'ok', 'message': _('Propiedad transferida exitosamente.')})
            return redirect('passwords:vault')

        if is_ajax:
            return JsonResponse({'status': 'error', 'html': render_partial(form)})
    else:
        form = TransferOwnershipForm(user=request.user, entry=entry)
        if is_ajax:
            return HttpResponse(render_partial(form), content_type='text/html')

    return render(request, 'passwords/entry_transfer_owner.html', {
        'form': form,
        'entry': entry,
    })


@login_required
def entry_detail(request, pk):
    entry = get_object_or_404(_accessible_entries(request.user), pk=pk)
    context = _entry_view_context(request, entry)
    # Petición AJAX desde "Mi Bóveda": devolver solo el contenido para el modal.
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return render(request, 'passwords/includes/entry_view_partial.html', context)
    return render(request, 'passwords/entry_detail.html', context)


@login_required
def entry_view_modal(request, pk):
    """Devuelve únicamente el contenido de solo lectura para el modal «Ver»."""
    entry = get_object_or_404(_accessible_entries(request.user), pk=pk)
    return render(
        request,
        'passwords/includes/entry_view_partial.html',
        _entry_view_context(request, entry),
    )


def _entry_view_context(request, entry):
    """Construye el contexto de visualización de un registro y registra el
    acceso (última consulta, contador y log de compartición)."""
    share = Share.objects.filter(
        entry=entry, is_revoked=False
    ).filter(
        Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now())
    ).filter(
        Q(shared_with_user=request.user) | Q(shared_with_group__members=request.user)
    ).first()

    entry.last_accessed = timezone.now()
    entry.access_count += 1
    entry.save(update_fields=['last_accessed', 'access_count'])

    if share:
        ShareAccessLog.objects.create(
            share=share, user=request.user, action='view',
            ip_address=request.META.get('REMOTE_ADDR', ''),
        )

    all_shares = Share.objects.filter(entry=entry, is_revoked=False).select_related('shared_with_user', 'shared_with_group').order_by('-created_at')
    seen = set()
    shares = []
    for s in all_shares:
        key = ('user', s.shared_with_user_id) if s.shared_with_user else ('group', s.shared_with_group_id)
        if key not in seen:
            seen.add(key)
            shares.append(s)
    password_history = PasswordHistory.objects.filter(entry=entry)[:10]

    raw_password = entry.get_password()
    strength = password_strength(raw_password)
    pct = strength_percentage(strength['entropy'])

    is_owner = entry.vault.user_id == request.user.pk

    pending_share_requests = []
    if is_owner:
        pending_share_requests = ShareRequest.objects.filter(
            entry=entry, status='pending'
        ).select_related('requested_by', 'target_user')

    return {
        'entry': entry,
        'username': entry.get_username(),
        'password': raw_password,
        'notes': entry.get_notes(),
        'shares': shares,
        'user_share': share,
        'is_owner': is_owner,
        'pending_share_requests': pending_share_requests,
        'password_history': password_history,
        'password_strength': strength,
        'strength_pct': pct,
    }


@login_required
def entry_delete(request, pk):
    entry = get_object_or_404(PasswordEntry, pk=pk, vault__user=request.user, is_deleted=False, is_obsolete=False)
    if request.method == 'POST':
        entry.is_deleted = True
        entry.deleted_at = timezone.now()
        entry.save()

        from apps.audit.models import AuditLog
        AuditLog.objects.create(
            user=request.user,
            action='PASSWORD_DELETED',
            details=f'Deleted password: {entry.name}',
            result='success',
            ip_address=request.META.get('REMOTE_ADDR', ''),
        )

        from apps.mailer.tasks import notify_event_task
        notify_event_task.delay('password_deleted', {
            'usuario': request.user.email,
            'nombre_servicio': entry.name,
            'dominio': domain_from_url(entry.url),
        }, recipients=[request.user.email])

        messages.success(request, _('Contraseña movida a la papelera'))
        return redirect('passwords:vault')

    return render(request, 'passwords/entry_confirm_delete.html', {'entry': entry})


@login_required
def entry_restore(request, pk):
    entry = get_object_or_404(PasswordEntry, pk=pk, vault__user=request.user, is_deleted=True)
    entry.is_deleted = False
    entry.deleted_at = None
    entry.save()
    messages.success(request, _('Contraseña restaurada'))
    return redirect('passwords:trash')


@login_required
def entry_permanent_delete(request, pk):
    from apps.users.models import get_user_effective_policy
    policy = get_user_effective_policy(request.user)
    retention = policy['trash_retention_days']

    entry = get_object_or_404(PasswordEntry, pk=pk, vault__user=request.user, is_deleted=True)
    if entry.deleted_at and timezone.now() - entry.deleted_at < timedelta(days=retention):
        days_left = retention - (timezone.now() - entry.deleted_at).days
        messages.error(request, _(f'Deben pasar %(days)d días en la papelera antes de eliminar permanentemente. Quedan %(left)s día(s).')
                         % {'days': retention, 'left': days_left})
        return redirect('passwords:trash')
    entry.delete()
    messages.success(request, _('Contraseña eliminada permanentemente'))
    return redirect('passwords:trash')


@login_required
def trash_view(request):
    from apps.users.models import get_user_effective_policy
    from apps.secrets.models import Secret
    policy = get_user_effective_policy(request.user)
    retention = policy['trash_retention_days']

    vault, created = Vault.objects.get_or_create(user=request.user)
    deleted_entries = PasswordEntry.objects.filter(
        vault=vault, is_deleted=True
    )
    deleted_secrets = Secret.objects.filter(
        user=request.user, is_deleted=True
    )
    now = timezone.now()
    for entry in deleted_entries:
        if entry.deleted_at:
            elapsed = now - entry.deleted_at
            entry.days_remaining = max(0, retention - elapsed.days)
            entry.can_permanently_delete = elapsed.days >= retention
        else:
            entry.days_remaining = retention
            entry.can_permanently_delete = False
    for secret in deleted_secrets:
        if secret.deleted_at:
            elapsed = now - secret.deleted_at
            secret.days_remaining = max(0, retention - elapsed.days)
            secret.can_permanently_delete = elapsed.days >= retention
        else:
            secret.days_remaining = retention
            secret.can_permanently_delete = False
    return render(request, 'passwords/trash.html', {
        'entries': deleted_entries,
        'secrets': deleted_secrets,
        'retention_days': retention,
        'has_deletable': any(e.can_permanently_delete for e in deleted_entries)
                         or any(s.can_permanently_delete for s in deleted_secrets),
    })


@login_required
def empty_trash(request):
    from apps.users.models import get_user_effective_policy
    from apps.secrets.models import Secret
    policy = get_user_effective_policy(request.user)
    retention = policy['trash_retention_days']

    vault, created = Vault.objects.get_or_create(user=request.user)
    cutoff = timezone.now() - timedelta(days=retention)
    deletable_entries = PasswordEntry.objects.filter(vault=vault, is_deleted=True, deleted_at__lte=cutoff)
    deletable_secrets = Secret.objects.filter(user=request.user, is_deleted=True, deleted_at__lte=cutoff)
    count = deletable_entries.count() + deletable_secrets.count()
    deletable_entries.delete()
    deletable_secrets.delete()
    messages.success(request, _(f'Papelera vaciada: {count} elemento(s) eliminado(s) permanentemente (los más recientes deben esperar %(days)d días).')
                     % {'days': retention})
    return redirect('passwords:trash')


@login_required
def obsolete_view(request):
    from apps.secrets.models import Secret
    vault, created = Vault.objects.get_or_create(user=request.user)
    entries = PasswordEntry.objects.filter(
        vault=vault, is_obsolete=True
    ).select_related('folder', 'category').prefetch_related('tags').order_by('-obsoleted_at')
    secrets = Secret.objects.filter(
        user=request.user, is_obsolete=True
    ).order_by('-obsoleted_at')
    return render(request, 'passwords/obsolete.html', {
        'entries': entries,
        'secrets': secrets,
    })


@login_required
@require_POST
def entry_mark_obsolete(request, pk):
    entry = get_object_or_404(
        PasswordEntry, pk=pk, vault__user=request.user,
        is_deleted=False, is_obsolete=False,
    )
    entry.is_obsolete = True
    entry.obsoleted_at = timezone.now()
    entry.save(update_fields=['is_obsolete', 'obsoleted_at'])

    from apps.audit.models import AuditLog
    AuditLog.objects.create(
        user=request.user,
        action='PASSWORD_EDITED',
        details=f'Marked password as obsolete: {entry.name}',
        result='success',
        ip_address=request.META.get('REMOTE_ADDR', ''),
    )
    messages.success(request, _('Contraseña marcada como obsoleta y movida al módulo de obsoletos'))
    return redirect('passwords:obsolete')


@login_required
def toggle_favorite(request, pk):
    entry = get_object_or_404(PasswordEntry, pk=pk, vault__user=request.user)
    entry.is_favorite = not entry.is_favorite
    entry.save(update_fields=['is_favorite'])
    return JsonResponse({'is_favorite': entry.is_favorite})


@login_required
def entry_share(request, pk):
    entry = get_object_or_404(_accessible_entries(request.user), pk=pk)

    is_owner = entry.vault.user_id == request.user.pk
    if not is_owner:
        can_reshare = Share.objects.filter(
            entry=entry, is_revoked=False, permission='reshare'
        ).filter(
            Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now())
        ).filter(
            Q(shared_with_user=request.user) | Q(shared_with_group__members=request.user)
        ).exists()
        if not can_reshare:
            raise PermissionDenied(_('No tienes permiso para compartir esta contraseña.'))

    is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'

    if not is_owner:
        if request.method == 'POST':
            form = ShareRequestForm(request.POST, user=request.user, entry=entry)
            if form.is_valid():
                share_request = ShareRequest.objects.create(
                    entry=entry,
                    requested_by=request.user,
                    target_user=form.cleaned_data['target_user'],
                    requested_days=form.cleaned_data['requested_days'],
                )
                owner = entry.vault.user
                duration = _('sin expiración') if not share_request.requested_days else f'{share_request.requested_days} día(s)'
                Notification.objects.create(
                    user=owner,
                    title=_('Solicitud de compartir'),
                    message=_('%(requester)s solicita compartir «%(entry)s» con %(target)s (duración: %(duration)s).')
                             % {'requester': request.user.full_name or request.user.email,
                                'entry': entry.name,
                                'target': share_request.target_user.email,
                                'duration': duration},
                    notification_type='info',
                    action_url=reverse('passwords:share_requests'),
                )
                from apps.mailer.tasks import notify_event_task
                notify_event_task.delay('reshare_requested', {
                    'solicitante': request.user.email,
                    'nombre_servicio': entry.name,
                    'compartido_con': share_request.target_user.email,
                }, recipients=[owner.email])

                from apps.audit.models import AuditLog
                AuditLog.objects.create(
                    user=request.user,
                    action='SHARE_REQUESTED',
                    details=f'Requested share: {entry.name} with {share_request.target_user.email} for {share_request.requested_days} days',
                    result='success',
                    ip_address=request.META.get('REMOTE_ADDR', ''),
                )
                messages.success(request, _('Se envió la solicitud de compartir al dueño del registro. Espera su aprobación.'))
                if is_ajax:
                    return JsonResponse({'status': 'ok', 'message': _('Solicitud enviada al dueño del registro. Espera su aprobación.')})
                return redirect('passwords:detail', pk=entry.pk)
        else:
            form = ShareRequestForm(user=request.user, entry=entry)
        if is_ajax:
            partial = render_to_string('passwords/includes/share_request_form_partial.html',
                                       {'form': form, 'entry': entry}, request=request)
            if request.method == 'POST':
                return JsonResponse({'status': 'error', 'html': partial})
            return HttpResponse(partial, content_type='text/html')
        return render(request, 'passwords/share_request_form.html', {
            'form': form,
            'entry': entry,
        })

    if request.method == 'POST':
        form = ShareForm(request.POST, user=request.user)
        if form.is_valid():
            target_user = form.cleaned_data.get('shared_with_user')
            target_group = form.cleaned_data.get('shared_with_group')
            permission = form.cleaned_data.get('permission')
            expires_at = form.cleaned_data.get('expires_at')

            existing = None
            if target_user:
                existing = Share.objects.filter(entry=entry, is_revoked=False, shared_with_user=target_user).first()
            elif target_group:
                existing = Share.objects.filter(entry=entry, is_revoked=False, shared_with_group=target_group).first()

            if existing:
                existing.permission = permission
                existing.expires_at = expires_at
                existing.save(update_fields=['permission', 'expires_at'])
                messages.success(request, _('Permiso actualizado exitosamente.'))
            else:
                share = form.save(commit=False)
                share.entry = entry
                share.shared_by = request.user
                share.save()

                from apps.audit.models import AuditLog
                target = share.shared_with_user.email if share.shared_with_user else share.shared_with_group.name
                AuditLog.objects.create(
                    user=request.user,
                    action='PASSWORD_SHARED',
                    details=f'Shared password: {entry.name} with {target}',
                    result='success',
                    ip_address=request.META.get('REMOTE_ADDR', ''),
                )

                recipients = []
                if target_user and target_user.email:
                    recipients.append(target_user.email)
                elif target_group:
                    recipients = [
                        u.email for u in target_group.members.filter(is_active=True) if u.email
                    ]
                from apps.mailer.tasks import notify_event_task
                notify_event_task.delay('password_shared', {
                    'compartido_por': request.user.email,
                    'compartido_con': target,
                    'nombre_servicio': entry.name,
                    'url': entry.url or '/',
                }, recipients=recipients)

                shared_to = []
                if target_user:
                    shared_to.append(target_user)
                elif target_group:
                    shared_to = list(target_group.members.filter(is_active=True))
                sharer = request.user.full_name or request.user.email
                detail_url = reverse('passwords:detail', kwargs={'pk': entry.pk})
                for member in shared_to:
                    Notification.objects.create(
                        user=member,
                        title=_('Contraseña compartida'),
                        message=_('%(sharer)s te compartió la contraseña «%(entry)s».')
                                 % {'sharer': sharer, 'entry': entry.name},
                        notification_type='success',
                        action_url=detail_url,
                    )
                messages.success(request, _('Contraseña compartida exitosamente'))

            if is_ajax:
                return JsonResponse({'status': 'ok', 'message': _('Contraseña compartida exitosamente')})
            return redirect('passwords:detail', pk=entry.pk)
    else:
        current = Share.objects.filter(
            entry=entry, is_revoked=False
        ).select_related('shared_with_user', 'shared_with_group').order_by('-created_at').first()
        initial = {}
        if current:
            initial = {
                'shared_with_user': current.shared_with_user_id,
                'shared_with_group': current.shared_with_group_id,
                'permission': current.permission,
                'expires_at': current.expires_at,
            }
        form = ShareForm(user=request.user, initial=initial)

    all_existing = Share.objects.filter(entry=entry, is_revoked=False).select_related('shared_with_user', 'shared_with_group').order_by('-created_at')
    seen = set()
    existing_shares = []
    for s in all_existing:
        key = ('user', s.shared_with_user_id) if s.shared_with_user else ('group', s.shared_with_group_id)
        if key not in seen:
            seen.add(key)
            existing_shares.append(s)
    if is_ajax:
        partial = render_to_string(
            'passwords/includes/share_form_partial.html',
            {'form': form, 'entry': entry, 'existing_shares': existing_shares},
            request=request,
        )
        if request.method == 'POST':
            return JsonResponse({'status': 'error', 'html': partial})
        return HttpResponse(partial, content_type='text/html')
    return render(request, 'passwords/share_form.html', {
        'form': form,
        'entry': entry,
        'existing_shares': existing_shares,
    })


@login_required
@require_POST
def revoke_share(request, share_id):
    share = get_object_or_404(Share, pk=share_id, entry__vault__user=request.user)
    share.revoke()

    from apps.audit.models import AuditLog
    AuditLog.objects.create(
        user=request.user,
        action='SHARE_REVOKED',
        details=f'Revoked share: {share.entry.name}',
        result='success',
        ip_address=request.META.get('REMOTE_ADDR', ''),
    )

    target = share.shared_with_user.email if share.shared_with_user else share.shared_with_group.name
    from apps.mailer.tasks import notify_event_task
    notify_event_task.delay('share_revoked', {
        'usuario': request.user.email,
        'compartido_con': target,
        'nombre_servicio': share.entry.name,
    })

    messages.success(request, _('Acceso revocado'))
    next_url = request.META.get('HTTP_REFERER')
    if next_url:
        return redirect(next_url)
    return redirect('passwords:detail', pk=share.entry.pk)


@login_required
@require_POST
def revoke_share_received(request, share_id):
    """El destinatario revoca su propio acceso a una contraseña que le compartieron.

    Al revocar (is_revoked=True) el registro deja de verse tanto para él como
    para el dueño, cumpliendo la solicitud de descompartir desde ambos lados.
    """
    share = get_object_or_404(
        Share.objects.filter(
            Q(shared_with_user=request.user) | Q(shared_with_group__members=request.user)
        ),
        pk=share_id, is_revoked=False,
    )
    share.revoke()

    from apps.audit.models import AuditLog
    AuditLog.objects.create(
        user=request.user,
        action='SHARE_REVOKED',
        details=f'El destinatario revocó su acceso: {share.entry.name}',
        result='success',
        ip_address=request.META.get('REMOTE_ADDR', ''),
    )

    from apps.mailer.tasks import notify_event_task
    notify_event_task.delay('share_revoked', {
        'usuario': request.user.email,
        'compartido_con': request.user.email,
        'nombre_servicio': share.entry.name,
    })

    messages.success(request, _('Has revocado tu acceso a este registro compartido.'))
    return redirect(request.META.get('HTTP_REFERER', 'passwords:vault'))


@login_required
@require_POST
def update_share_permission(request, share_id):
    share = get_object_or_404(Share, pk=share_id, entry__vault__user=request.user)
    new_permission = request.POST.get('permission')
    if new_permission in dict(Share.PERMISSION_CHOICES):
        share.update_permission(new_permission)
        messages.success(request, _('Permiso actualizado.'))
    return redirect(request.META.get('HTTP_REFERER', 'passwords:vault'))


@login_required
def share_requests_list(request):
    """Gestión de recursos compartidos.

    Muestra tres cosas:
      1. Lo que YO he compartido (contraseñas y secretos), vigente e histórico.
      2. Las solicitudes pendientes que debo resolver (soy el dueño).
      3. Las solicitudes que he enviado y su respuesta.
    """
    requests_qs = ShareRequest.objects.filter(
        entry__vault__user=request.user
    ).select_related('entry', 'requested_by', 'target_user')
    my_requests = ShareRequest.objects.filter(
        requested_by=request.user
    ).select_related('entry', 'target_user')

    # Lo que yo compartí: primero lo vigente, luego lo histórico (revocado/expirado).
    now = timezone.now()
    still_valid = Q(is_revoked=False) & (Q(expires_at__isnull=True) | Q(expires_at__gt=now))

    my_shares = Share.objects.filter(shared_by=request.user).select_related(
        'entry', 'shared_with_user', 'shared_with_group'
    ).order_by('-created_at')
    my_secret_shares = SecretShare.objects.filter(shared_by=request.user).select_related(
        'secret', 'shared_with_user', 'shared_with_group'
    ).order_by('-created_at')

    return render(request, 'passwords/share_requests.html', {
        'pending_requests': requests_qs.filter(status='pending'),
        'responded_requests': requests_qs.exclude(status='pending'),
        'my_requests': my_requests,
        'my_shares_active': my_shares.filter(still_valid),
        'my_shares_history': my_shares.exclude(still_valid),
        'my_secret_shares_active': my_secret_shares.filter(still_valid),
        'my_secret_shares_history': my_secret_shares.exclude(still_valid),
    })


@login_required
@require_POST
def share_request_approve(request, request_id):
    share_request = get_object_or_404(
        ShareRequest, pk=request_id, entry__vault__user=request.user, status='pending'
    )
    entry = share_request.entry
    target = share_request.target_user
    now = timezone.now()
    if target.pk == entry.vault.user_id:
        share_request.status = 'denied'
        share_request.responded_by = request.user
        share_request.responded_at = now
        share_request.save(update_fields=['status', 'responded_by', 'responded_at'])
        messages.error(request, _('No se puede compartir un registro con su propio dueño.'))
        return redirect('passwords:share_requests')
    if share_request.requested_days:
        expires_at = now + timezone.timedelta(days=share_request.requested_days)
    else:
        expires_at = None

    existing = Share.objects.filter(
        entry=entry, is_revoked=False, shared_with_user=target
    ).first()
    if existing:
        existing.permission = 'read'
        existing.expires_at = expires_at
        existing.save(update_fields=['permission', 'expires_at'])
    else:
        Share.objects.create(
            entry=entry,
            shared_by=request.user,
            shared_with_user=target,
            permission='read',
            expires_at=expires_at,
        )

    share_request.status = 'approved'
    share_request.responded_by = request.user
    share_request.responded_at = now
    share_request.save(update_fields=['status', 'responded_by', 'responded_at'])

    duration = _('ilimitada') if not share_request.requested_days else f'{share_request.requested_days} día(s)'
    sharer_name = request.user.full_name or request.user.email
    Notification.objects.create(
        user=share_request.requested_by,
        title=_('Compartición aprobada'),
        message=_('Tu solicitud para compartir «%(entry)s» con %(target)s (duración: %(duration)s) fue aprobada.')
                 % {'entry': entry.name, 'target': target.email, 'duration': duration},
        notification_type='success',
        action_url=reverse('passwords:detail', kwargs={'pk': entry.pk}),
    )

    Notification.objects.create(
        user=target,
        title=_('Contraseña compartida'),
        message=_('%(sharer)s te compartió la contraseña «%(entry)s» (duración: %(duration)s).')
                 % {'sharer': sharer_name, 'entry': entry.name, 'duration': duration},
        notification_type='success',
        action_url=reverse('passwords:detail', kwargs={'pk': entry.pk}),
    )

    from apps.audit.models import AuditLog
    AuditLog.objects.create(
        user=request.user,
        action='SHARE_APPROVED',
        details=f'Approved share request: {entry.name} with {target.email} for {duration}',
        result='success',
        ip_address=request.META.get('REMOTE_ADDR', ''),
    )

    from apps.mailer.tasks import notify_event_task
    notify_event_task.delay('reshare_approved', {
        'nombre_servicio': entry.name,
        'compartido_con': target.email,
    }, recipients=[share_request.requested_by.email])
    notify_event_task.delay('password_shared', {
        'compartido_por': request.user.email,
        'compartido_con': target.email,
        'nombre_servicio': entry.name,
        'url': entry.url or '/',
    }, recipients=[target.email])

    messages.success(request, _('Solicitud aprobada y contraseña compartida.'))
    return redirect('passwords:share_requests')


@login_required
@require_POST
def share_request_deny(request, request_id):
    share_request = get_object_or_404(
        ShareRequest, pk=request_id, entry__vault__user=request.user, status='pending'
    )
    share_request.status = 'denied'
    share_request.responded_by = request.user
    share_request.responded_at = timezone.now()
    share_request.save(update_fields=['status', 'responded_by', 'responded_at'])

    Notification.objects.create(
        user=share_request.requested_by,
        title=_('Compartición denegada'),
        message=_('Tu solicitud para compartir «%(entry)s» con %(target)s fue denegada.')
                 % {'entry': share_request.entry.name, 'target': share_request.target_user.email},
        notification_type='warning',
    )

    from apps.audit.models import AuditLog
    AuditLog.objects.create(
        user=request.user,
        action='SHARE_DENIED',
        details=f'Denied share request: {share_request.entry.name} with {share_request.target_user.email}',
        result='success',
        ip_address=request.META.get('REMOTE_ADDR', ''),
    )

    messages.success(request, _('Solicitud denegada.'))
    return redirect('passwords:share_requests')


@login_required
def password_generator(request):
    length = int(request.GET.get('length', 24))
    use_upper = request.GET.get('upper', 'true') == 'true'
    use_lower = request.GET.get('lower', 'true') == 'true'
    use_digits = request.GET.get('digits', 'true') == 'true'
    use_symbols = request.GET.get('symbols', 'true') == 'true'
    exclude_similar = request.GET.get('exclude_similar', 'false') == 'true'
    exclude_ambiguous = request.GET.get('exclude_ambiguous', 'false') == 'true'
    passphrase = request.GET.get('passphrase', 'false') == 'true'
    num_words = int(request.GET.get('num_words', 4))

    if passphrase:
        password = generate_passphrase(num_words)
        entropy = passphrase_entropy(num_words)
    else:
        password = generate_password(length, use_upper, use_lower, use_digits,
                                      use_symbols, exclude_similar, exclude_ambiguous)
        entropy = calculate_entropy(password)

    return JsonResponse({
        'password': password,
        'entropy': entropy,
    })


def _parse_rf_cell(cell):
    """Parsea una celda RfFieldsV2 de RoboForm; devuelve lista de (clave, valor).

    El formato plano de RoboForm es:  <Nombre>,,,,<valor>
    (también soporta el JSON antiguo cuyos valores son listas de 5 elementos).
    """
    if not cell:
        return []
    cell = cell.strip()
    if cell.startswith('{'):
        try:
            data = json.loads(cell)
        except Exception:
            data = None
        if isinstance(data, dict):
            pairs = []
            for k, v in data.items():
                value = ''
                if isinstance(v, (list, tuple)) and len(v) >= 5 and v[4]:
                    value = str(v[4])
                elif isinstance(v, str):
                    value = v
                if k and value:
                    pairs.append((k.strip(), value.strip()))
            return pairs
    parts = cell.split(',')
    key = (parts[0] or '').strip()
    if len(parts) >= 5:
        value = (parts[4] or '').strip()
    elif len(parts) == 2:
        value = (parts[1] or '').strip()
    else:
        value = ''
    return [(key, value)] if key and value else []


class ImportFileError(ValueError):
    """Problema del archivo importado cuyo mensaje se muestra al usuario."""


def _decode_csv(raw):
    """UTF-8 (con o sin BOM) o la codificación que usa Excel en Windows."""
    try:
        return raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        return raw.decode('cp1252')


def _parse_keeper_csv(raw):
    """Lee un CSV de Keeper (Nombre, Usuario, Clave, Link) separado por
    tabulador, coma o punto y coma, en UTF-8 o en la codificación de Excel."""
    text = _decode_csv(raw)
    header = text.split('\n', 1)[0]
    delimiter = max('\t;,', key=header.count)
    reader = csv.DictReader(io.StringIO(text, newline=''), delimiter=delimiter)
    reader.fieldnames = [(h or '').strip().lower() for h in reader.fieldnames or []]
    missing = [c for c in ('nombre', 'usuario', 'clave', 'link') if c not in reader.fieldnames]
    if missing:
        raise ImportFileError('El archivo de Keeper no tiene las columnas: ' + ', '.join(missing))

    rows = []
    for row in reader:
        name, username, url = ((row[c] or '').strip() for c in ('nombre', 'usuario', 'link'))
        password = row['clave'] or ''
        if not (name or username or password):
            continue
        if url and not url.lower().startswith(('http://', 'https://')):
            url = 'https://' + url
        rows.append({
            'name': (name or _norm_url_host(url) or username or 'Sin nombre')[:255],
            'username': username, 'password': password, 'url': url,
        })
    return rows


def _norm_url_host(url):
    try:
        host = urlparse(url).netloc.lower()
        return host[4:] if host.startswith('www.') else host
    except Exception:
        return ''


def _domain_user_from_note(note):
    """Convierte un note tipo 'dominio\\usuario' en el login cuando no hay otro."""
    if not note or '\\' not in note:
        return ''
    parts = note.strip().split('\\')
    if len(parts) == 2 and parts[0].strip() and parts[1].strip():
        return note.strip()
    return ''


def _find_totp_target(candidates, username, password, totp):
    """Registro del mismo sitio al que le corresponde un 2FA importado.

    Solo coincide si es claramente la misma cuenta; ante la duda devuelve None
    y se crea un registro aparte, para no perder ni mezclar cuentas."""
    from .encryption import password_hmac
    if username:
        same_user = [e for e in candidates if e.get_username().strip().lower() == username.lower()]
        candidates = same_user or [e for e in candidates if not e.get_username()]
    elif len(candidates) != 1:
        return None
    for entry in candidates:
        if password:
            if entry.password_hmac:
                if entry.password_hmac != password_hmac(password):
                    continue
            elif entry.get_password() not in ('', password):
                continue
        if entry.totp_secret_encrypted and entry.get_totp_secret() != totp:
            continue
        return entry
    return None


def _import_roboform(vault, raw):
    """Importa el CSV de RoboForm. Devuelve (creados, actualizados, ya existentes)."""
    # Las notas pueden superar el límite de 128 KB por campo del módulo csv.
    csv.field_size_limit(50 * 1024 * 1024)
    reader = csv.DictReader(io.StringIO(_decode_csv(raw), newline=''))
    if not {'name', 'pwd', 'password'} & {(h or '').lower() for h in reader.fieldnames or []}:
        raise ImportFileError('El archivo no parece un CSV de RoboForm: faltan las columnas Name y Pwd.')

    by_host = {}
    for entry in PasswordEntry.objects.filter(vault=vault, is_deleted=False, is_obsolete=False):
        by_host.setdefault(_norm_url_host(entry.url), []).append(entry)

    folders = {}

    def folder_for(path):
        parent = None
        key = ()
        for name in filter(None, (part.strip()[:255] for part in path.split('/'))):
            key += (name,)
            if key not in folders:
                lookup = {'user': vault.user, 'name': name, 'parent': parent}
                folders[key] = Folder.objects.filter(**lookup).first() or Folder.objects.create(**lookup)
            parent = folders[key]
        return parent

    created = updated = existing_count = 0
    for row in reader:
        def field(*names):
            return next((row[n] for n in names if row.get(n)), '')

        name, url = field('Name', 'name').strip()[:255], field('Url', 'URL').strip()
        username, password = field('Login', 'login').strip(), field('Pwd', 'Password', 'password')
        notes, totp = field('Note', 'Notes', 'notes'), ''

        # RfFieldsV2 puede venir en varias celdas (los excedentes quedan en la
        # fila bajo la clave None de DictReader).
        for cell in [field('RfFieldsV2', 'Rf_fields'), *(row.get(None) or [])]:
            for key, value in _parse_rf_cell(cell):
                key = key.lower()
                if not username and ('user id' in key or key in ('login$', 'login')):
                    username = value
                elif not password and ('password$' in key or 'pwd$' in key or key == 'password'):
                    password = value
                elif 'totp' in key:
                    totp = value
        username = username or _domain_user_from_note(notes)
        if not (name or username or password):
            continue

        host = _norm_url_host(url)
        same_site = by_host.setdefault(host, []) if host else []
        # RoboForm puede exportar el 2FA en una fila aparte de su cuenta.
        match = _find_totp_target(same_site, username, password, totp) if totp else None
        if match:
            changed = False
            if not match.totp_secret_encrypted:
                match.set_totp_secret(totp)
                changed = True
            if username and not match.get_username():
                match.set_username(username)
                changed = True
            if password and not match.password_hmac and not match.get_password():
                match.set_password(password)
                changed = True
            if changed:
                match.save()
                updated += 1
            else:
                existing_count += 1
            continue

        entry = PasswordEntry(
            vault=vault, name=name or host or username or 'Sin nombre', url=url,
            folder=folder_for(field('Folder', 'folder')),
        )
        entry.set_username(username)
        if password:
            entry.set_password(password)
        entry.set_notes(notes)
        entry.set_totp_secret(totp)
        entry.save()
        same_site.append(entry)
        created += 1
    return created, updated, existing_count


def _import_entries(source, file, vault):
    """Importa el archivo. Devuelve (creados, actualizados, ya existentes)."""
    imported_count = 0
    if source == 'csv':
        reader = csv.DictReader(io.StringIO(_decode_csv(file.read())))
        if not {'name', 'Name', 'password', 'Password'} & set(reader.fieldnames or []):
            raise ImportFileError('El CSV debe tener las columnas name, username, password, url y notes.')
        for row in reader:
            entry = PasswordEntry(vault=vault)
            entry.name = row.get('name', row.get('Name', ''))
            entry.set_username(row.get('username', row.get('Username', '')))
            entry.set_password(row.get('password', row.get('Password', '')))
            entry.set_notes(row.get('notes', row.get('Notes', '')))
            entry.url = row.get('url', row.get('URL', ''))
            entry.save()
            imported_count += 1

    elif source == 'bitwarden':
        data = json.loads(file.read().decode('utf-8'))
        for item in data.get('items', []):
            entry = PasswordEntry(vault=vault)
            entry.name = item.get('name', '')
            login_data = item.get('login') or {}
            entry.set_username(login_data.get('username') or '')
            entry.set_password(login_data.get('password') or '')
            entry.set_notes(item.get('notes', ''))
            entry.url = login_data.get('uris', [{}])[0].get('uri', '') if login_data.get('uris') else ''
            entry.save()
            imported_count += 1

    elif source == 'keeper':
        for row in _parse_keeper_csv(file.read()):
            entry = PasswordEntry(vault=vault, name=row['name'], url=row['url'])
            entry.set_username(row['username'])
            entry.set_password(row['password'])
            entry.save()
            imported_count += 1

    elif source == 'roboform':
        return _import_roboform(vault, file.read())

    elif source == 'keepass':
        import xml.etree.ElementTree as ET
        tree = ET.parse(file)
        root = tree.getroot()
        for entry_elem in root.findall('.//Entry'):
            entry = PasswordEntry(vault=vault)
            for string_elem in entry_elem.findall('String'):
                key = string_elem.find('Key')
                value = string_elem.find('Value')
                if key is not None and value is not None:
                    k = key.text.lower() if key.text else ''
                    v = value.text or ''
                    if k == 'title':
                        entry.name = v
                    elif k == 'username':
                        entry.set_username(v)
                    elif k == 'password':
                        entry.set_password(v)
                    elif k == 'notes':
                        entry.set_notes(v)
                    elif k == 'url':
                        entry.url = v
            if entry.name:
                entry.save()
                imported_count += 1

    return imported_count, 0, 0


def _import_error_reason(exc):
    """Motivo comprensible, sin exponer detalles internos."""
    from xml.etree.ElementTree import ParseError
    if isinstance(exc, ImportFileError):
        return str(exc)
    if isinstance(exc, UnicodeDecodeError):
        return 'La codificación del archivo no es válida. Guárdalo como UTF-8 e inténtalo de nuevo.'
    if isinstance(exc, (json.JSONDecodeError, ParseError, csv.Error)):
        return 'El archivo está dañado o no corresponde al origen elegido.'
    return 'Ocurrió un error inesperado al procesar el archivo. Avisa a un administrador.'


@login_required
def import_passwords(request):
    is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    form = ImportForm(request.POST or None, request.FILES or None)
    if request.method != 'POST' or (not form.is_valid() and not is_ajax):
        return render(request, 'passwords/import.html', {'form': form})
    if not form.is_valid():
        return JsonResponse({'ok': False, 'message': 'Elige un origen y un archivo que no esté vacío.'}, status=400)

    from apps.audit.models import AuditLog
    source = form.cleaned_data['source']
    vault, created = Vault.objects.get_or_create(user=request.user)
    try:
        # Todo o nada: si algo falla se puede reintentar sin duplicar registros.
        with transaction.atomic():
            imported, updated, existing = _import_entries(source, form.cleaned_data['file'], vault)
            if not (imported or updated or existing):
                raise ImportFileError('No se encontraron registros en el archivo.')
        ok = True
        message = f'Importación completada. Contraseñas nuevas: {imported}.'
        if updated:
            message += f' Completadas con 2FA o datos que faltaban: {updated}.'
        if existing:
            message += f' Ya existían: {existing}.'
        details = f'Imported {imported} passwords from {source}'
    except Exception as e:
        logger.exception(
            'Error al importar contraseñas (origen=%s, usuario=%s)',
            source, request.user.email,
        )
        ok = False
        message = f'No se importó ningún registro. {_import_error_reason(e)}'
        details = f'Import from {source} failed'

    AuditLog.objects.create(
        user=request.user,
        action='PASSWORD_IMPORTED',
        details=details,
        result='success' if ok else 'failure',
        ip_address=request.META.get('REMOTE_ADDR', ''),
    )
    if is_ajax:
        return JsonResponse({'ok': ok, 'message': message}, status=200 if ok else 400)
    (messages.success if ok else messages.error)(request, message)
    return redirect('passwords:vault')


@login_required
def export_passwords(request):
    # Step-up: si el SSO está activo, SIEMPRE se exige re-autenticación SSO
    # antes de exportar datos sensibles, sin importar cómo inició sesión el
    # usuario. Así al pulsar "Exportar mis datos" se le lleva a revalidar SSO.
    from apps.sso.models import SSOConfiguration
    sso_active = SSOConfiguration.objects.filter(is_active=True).exists()
    if sso_active:
        # Solo se permite continuar si venimos de un re-login SSO inmediato
        # (bandera de un solo uso fijada por sso:login al completar el step-up).
        if not request.session.pop('_export_stepup_done', False):
            request.session['pending_export_reauth'] = True
            request.session['export_stepup_query'] = request.META.get('QUERY_STRING', '')
            return redirect('sso:login')

    from apps.users.models import get_user_effective_policy
    policy = get_user_effective_policy(request.user)
    if not policy.get('allow_export', True):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied(
            _('Tu grupo no permite la exportación de datos. Contacta a un administrador.')
        )

    vault, created = Vault.objects.get_or_create(user=request.user)
    entries = PasswordEntry.objects.filter(vault=vault, is_deleted=False, is_obsolete=False)

    export_format = request.GET.get('format', 'json')

    secrets = Secret.objects.filter(user=request.user, is_deleted=False, is_obsolete=False)
    secret_rows = []
    for secret in secrets:
        data = secret.get_data()
        secret_rows.append({
            'type': secret.type,
            'name': secret.name,
            'data': data,
            'notes': secret.get_notes(),
            'created_at': secret.created_at.isoformat(),
        })

    if export_format == 'csv':
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = 'attachment; filename="datos_export.csv"'
        writer = csv.writer(response)
        writer.writerow(['tipo', 'nombre', 'usuario', 'contraseña', 'url', 'notas', 'carpeta', 'categoría'])

        for entry in entries:
            writer.writerow([
                'contraseña',
                entry.name,
                entry.get_username(),
                entry.get_password(),
                entry.url,
                entry.get_notes(),
                entry.folder.name if entry.folder else '',
                entry.category.name if entry.category else '',
            ])
        for secret in secret_rows:
            data = secret['data']
            writer.writerow([
                'secreto',
                secret['name'],
                data.get('username', ''),
                '',
                data.get('provider', data.get('host', data.get('endpoint_url', ''))),
                secret['notes'],
                '',
                '',
            ])

        _log_export(request, entries.count(), len(secret_rows))
        return response
    else:
        data = {
            'passwords': [],
            'secrets': secret_rows,
        }
        for entry in entries:
            data['passwords'].append({
                'name': entry.name,
                'username': entry.get_username(),
                'password': entry.get_password(),
                'url': entry.url,
                'notes': entry.get_notes(),
                'folder': entry.folder.name if entry.folder else '',
                'category': entry.category.name if entry.category else '',
                'sensitivity': entry.sensitivity,
                'created_at': entry.created_at.isoformat(),
            })

        _log_export(request, entries.count(), len(secret_rows))
        response = HttpResponse(
            json.dumps(data, indent=2, ensure_ascii=False),
            content_type='application/json'
        )
        response['Content-Disposition'] = 'attachment; filename="datos_export.json"'
        return response


def _log_export(request, password_count, secret_count):
    from apps.audit.models import AuditLog
    AuditLog.objects.create(
        user=request.user,
        action='DATA_EXPORT',
        details=f'Exported {password_count} passwords and {secret_count} secrets',
        result='success',
        ip_address=request.META.get('REMOTE_ADDR', ''),
    )


@login_required
@login_required
@require_POST
def entry_move_folder(request, pk):
    entry = get_object_or_404(
        PasswordEntry.objects.filter(vault__user=request.user, is_deleted=False, is_obsolete=False),
        pk=pk,
    )
    folder_id = request.POST.get('folder', '').strip()
    folder = None
    if folder_id:
        folder = get_object_or_404(Folder, pk=folder_id, user=request.user)
    entry.folder = folder
    entry.save(update_fields=['folder', 'updated_at'])
    from apps.audit.models import AuditLog
    AuditLog.objects.create(
        user=request.user,
        action='ENTRY_MOVED',
        details=f'Moved entry "{entry.name}" to folder "{folder.name if folder else "Sin carpeta"}"',
        result='success',
        ip_address=request.META.get('REMOTE_ADDR', ''),
    )
    return JsonResponse({'status': 'ok', 'folder': folder.name if folder else ''})


def _bulk_entry_queryset(request, ids):
    """Devuelve los registros propios (no eliminados/obsoletos) para una acción
    en lote. Ignora ids no válidos o que no pertenezcan al usuario."""
    if not ids:
        return PasswordEntry.objects.none()
    valid = []
    for raw in ids:
        try:
            uuid.UUID(str(raw))
            valid.append(raw)
        except (ValueError, TypeError):
            continue
    return PasswordEntry.objects.filter(
        pk__in=valid, vault__user=request.user,
        is_deleted=False, is_obsolete=False,
    )


@login_required
@require_POST
def bulk_move_folder(request):
    """Mueve varios registros a una carpeta en una sola operación."""
    data = json.loads(request.body or '{}')
    ids = data.get('ids', [])
    folder_id = data.get('folder', '')
    entries = _bulk_entry_queryset(request, ids)
    folder = None
    if folder_id:
        try:
            folder = Folder.objects.get(pk=folder_id, user=request.user)
        except (Folder.DoesNotExist, ValueError, ValidationError):
            return JsonResponse({'status': 'error', 'message': _('Carpeta no válida')})
    count = entries.update(folder=folder)
    from apps.audit.models import AuditLog
    AuditLog.objects.create(
        user=request.user,
        action='ENTRIES_BULK_MOVED',
        details=f'Moved {count} entries to folder "{folder.name if folder else "Sin carpeta"}"',
        result='success',
        ip_address=request.META.get('REMOTE_ADDR', ''),
    )
    return JsonResponse({'status': 'ok', 'count': count})


@login_required
@require_POST
def bulk_delete(request):
    """Mueve varios registros a la papelera en una sola operación."""
    data = json.loads(request.body or '{}')
    ids = data.get('ids', [])
    entries = list(_bulk_entry_queryset(request, ids))
    now = timezone.now()
    count = 0
    for entry in entries:
        entry.is_deleted = True
        entry.deleted_at = now
        entry.save(update_fields=['is_deleted', 'deleted_at', 'updated_at'])
        count += 1
        from apps.mailer.tasks import notify_event_task
        notify_event_task.delay('password_deleted', {
            'usuario': request.user.email,
            'nombre_servicio': entry.name,
            'dominio': domain_from_url(entry.url),
        }, recipients=[request.user.email])
    from apps.audit.models import AuditLog
    AuditLog.objects.create(
        user=request.user,
        action='ENTRIES_BULK_DELETED',
        details=f'Moved {count} entries to trash',
        result='success',
        ip_address=request.META.get('REMOTE_ADDR', ''),
    )
    return JsonResponse({'status': 'ok', 'count': count})


@login_required
@require_POST
def bulk_share(request):
    """Comparte varios registros con el mismo destinatario/permiso/duración."""
    data = json.loads(request.body or '{}')
    ids = data.get('ids', [])
    entries = list(_bulk_entry_queryset(request, ids))
    if not entries:
        return JsonResponse({'status': 'error', 'message': _('No hay registros seleccionados')})

    form = ShareForm(
        {
            'shared_with_user': data.get('shared_with_user', ''),
            'shared_with_group': data.get('shared_with_group', ''),
            'permission': data.get('permission', 'read'),
            'expires_at': data.get('expires_at', ''),
        },
        user=request.user,
    )
    if not form.is_valid():
        return JsonResponse({'status': 'error', 'message': _('Revisa los datos de compartición')})

    target_user = form.cleaned_data.get('shared_with_user')
    target_group = form.cleaned_data.get('shared_with_group')
    permission = form.cleaned_data.get('permission')
    expires_at = form.cleaned_data.get('expires_at')

    created = updated = 0
    for entry in entries:
        existing = None
        if target_user:
            existing = Share.objects.filter(
                entry=entry, is_revoked=False, shared_with_user=target_user
            ).first()
        elif target_group:
            existing = Share.objects.filter(
                entry=entry, is_revoked=False, shared_with_group=target_group
            ).first()
        if existing:
            existing.permission = permission
            existing.expires_at = expires_at
            existing.save(update_fields=['permission', 'expires_at'])
            updated += 1
        else:
            share = Share(
                entry=entry,
                shared_by=request.user,
                shared_with_user=target_user,
                shared_with_group=target_group,
                permission=permission,
                expires_at=expires_at,
            )
            share.save()
            created += 1

    target = target_user.email if target_user else target_group.name
    from apps.audit.models import AuditLog
    AuditLog.objects.create(
        user=request.user,
        action='ENTRIES_BULK_SHARED',
        details=f'Shared {len(entries)} entries with {target}',
        result='success',
        ip_address=request.META.get('REMOTE_ADDR', ''),
    )
    recipients = []
    if target_user and target_user.email:
        recipients.append(target_user.email)
    elif target_group:
        recipients = [u.email for u in target_group.members.filter(is_active=True) if u.email]
    from apps.mailer.tasks import notify_event_task
    notify_event_task.delay('password_shared', {
        'compartido_por': request.user.email,
        'compartido_con': target,
        'nombre_servicio': f'{len(entries)} registro(s)',
        'url': '/',
    }, recipients=recipients)

    return JsonResponse({'status': 'ok', 'created': created, 'updated': updated, 'count': len(entries)})


def folder_create(request):
    parent_id = request.GET.get('parent') or request.POST.get('parent')
    parent = None
    initial = {}
    if parent_id:
        parent = get_object_or_404(Folder, pk=parent_id, user=request.user)
        initial['parent'] = parent

    if request.method == 'POST':
        form = FolderForm(request.POST, user=request.user)
        if form.is_valid():
            folder = form.save(commit=False)
            folder.user = request.user
            folder.save()
            messages.success(request, _('Carpeta creada'))
            redirect_to = reverse('passwords:vault')
            if parent:
                redirect_to += '?folder=' + str(parent.id)
            return redirect(redirect_to)
    else:
        form = FolderForm(user=request.user, initial=initial)
    folders = folder_tree_for_user(request.user)
    return render(request, 'passwords/folder_form.html', {'form': form, 'parent': parent, 'folders': folders})


@login_required
@require_POST
def folder_rename(request, pk):
    folder = get_object_or_404(Folder, pk=pk, user=request.user)
    data = request.POST.copy()
    if 'parent' not in data:
        data['parent'] = str(folder.parent_id) if folder.parent_id else ''
    form = FolderForm(data, instance=folder, user=request.user)
    if form.is_valid():
        form.save()
        return JsonResponse({'ok': True, 'name': form.cleaned_data['name']})
    msg = ''
    for errors in form.errors.values():
        if errors:
            msg = errors[0]
            break
    return JsonResponse({'ok': False, 'error': msg}, status=400)


@login_required
@require_POST
def folder_move(request, pk):
    folder = get_object_or_404(Folder, pk=pk, user=request.user)
    parent_id = (request.POST.get('parent') or '').strip()
    if parent_id == '':
        folder.parent = None
    else:
        try:
            parent = Folder.objects.get(pk=parent_id, user=request.user)
        except (Folder.DoesNotExist, ValueError):
            return JsonResponse({'ok': False, 'error': 'Carpeta destino no válida'}, status=400)
        if parent.pk == folder.pk:
            return JsonResponse({'ok': False, 'error': 'No se puede mover a sí misma'}, status=400)
        # Evitar ciclos: el destino no puede ser un descendiente de la carpeta
        descendants = set()
        stack = list(folder.children.all())
        while stack:
            node = stack.pop()
            descendants.add(node.pk)
            stack.extend(node.children.all())
        if parent.pk in descendants:
            return JsonResponse({'ok': False, 'error': 'No se puede mover a una de sus subcarpetas'}, status=400)
        folder.parent = parent
    folder.save()
    return JsonResponse({'ok': True, 'name': folder.name})


@login_required
def category_create(request):
    if request.method == 'POST':
        form = CategoryForm(request.POST)
        if form.is_valid():
            category = form.save(commit=False)
            category.user = request.user
            category.save()
            messages.success(request, _('Categoría creada'))
            return redirect('passwords:vault')
    else:
        form = CategoryForm()
    categories = Category.objects.filter(user=request.user).order_by('name')
    return render(request, 'passwords/category_form.html', {'form': form, 'categories': categories})


@login_required
@require_POST
def category_rename(request, pk):
    category = get_object_or_404(Category, pk=pk, user=request.user)
    form = CategoryForm(request.POST, instance=category)
    if form.is_valid():
        form.save()
        return JsonResponse({'ok': True, 'name': form.cleaned_data['name']})
    msg = ''
    for errors in form.errors.values():
        if errors:
            msg = errors[0]
            break
    return JsonResponse({'ok': False, 'error': msg}, status=400)


@login_required
def folder_delete(request, pk):
    folder = get_object_or_404(Folder, pk=pk, user=request.user)

    def collect_subfolders(node, acc):
        for child in node.children.all():
            acc.append(child)
            collect_subfolders(child, acc)

    children = []
    collect_subfolders(folder, children)
    all_folder_ids = [folder.id] + [f.id for f in children]
    entry_count = PasswordEntry.objects.filter(
        folder_id__in=all_folder_ids, is_deleted=False, is_obsolete=False
    ).count()
    if request.method == 'POST':
        name = folder.name
        folder.delete()
        messages.success(request, _('Carpeta "%(name)s" eliminada. Las contraseñas quedaron sin carpeta.')
                         % {'name': name})
        return redirect('passwords:vault')
    return render(request, 'passwords/folder_confirm_delete.html', {
        'folder': folder,
        'children': children,
        'entry_count': entry_count,
    })


@login_required
def category_delete(request, pk):
    category = get_object_or_404(Category, pk=pk, user=request.user)
    entry_count = category.entries.count()
    if request.method == 'POST':
        name = category.name
        category.delete()
        messages.success(request, _('Categoría "%(name)s" eliminada. Las contraseñas quedaron sin categoría.')
                         % {'name': name})
        return redirect('passwords:vault')
    return render(request, 'passwords/category_confirm_delete.html', {
        'category': category,
        'entry_count': entry_count,
    })


@login_required
def tag_create(request):
    if request.method == 'POST':
        form = TagForm(request.POST)
        if form.is_valid():
            tag = form.save(commit=False)
            tag.user = request.user
            tag.save()
            messages.success(request, _('Etiqueta creada'))
            return redirect('passwords:vault')
    else:
        form = TagForm()
    return render(request, 'passwords/tag_form.html', {'form': form})


@login_required
def totp_generate(request, pk):
    entry = get_object_or_404(_accessible_entries(request.user), pk=pk)
    import pyotp
    from django.utils.html import escape

    secret = (request.POST.get('secret') or '').strip()
    code = (request.POST.get('code') or '').strip()

    error = None
    totp = None
    if not secret:
        error = _('La clave secreta es obligatoria.')
    else:
        try:
            totp = pyotp.TOTP(secret)
            totp.now()
        except Exception:
            totp = None
            error = _('La clave secreta no es válida.')

    if error is None and code:
        try:
            valid = totp.verify(code, valid_window=1)
        except Exception:
            valid = False
        if not valid:
            error = _('El código no es válido. Revisa la hora de tu dispositivo e inténtalo de nuevo.')

    hx_request = request.headers.get('HX-Request')

    if error is not None:
        if hx_request:
            section = render_to_string(
                'passwords/includes/totp_section.html',
                {'entry': entry, 'hide_modal': True},
                request=request,
            )
            alert = (
                '<div id="totpModalError" hx-swap-oob="true">'
                '<div class="alert alert-danger py-2 mb-0" role="alert">'
                '<i class="bi bi-exclamation-triangle-fill me-1"></i>%s</div></div>'
            ) % escape(str(error))
            return HttpResponse(alert + section)
        messages.error(request, error)
        return redirect('passwords:detail', pk=pk)

    entry.set_totp_secret(secret)
    entry.version += 1
    entry.save(update_fields=['totp_secret_encrypted', 'totp_secret_nonce', 'totp_secret_salt', 'version'])
    PasswordHistory.objects.create(
        entry=entry,
        password_encrypted=entry.password_encrypted,
        password_nonce=entry.password_nonce,
        password_salt=entry.password_salt,
        changed_by=request.user,
        changes_summary='2FA',
    )

    if hx_request:
        section = render_to_string(
            'passwords/includes/totp_section.html',
            {'entry': entry, 'hide_modal': True},
            request=request,
        )
        resp = HttpResponse(section)
        resp['HX-Trigger'] = json.dumps({
            'totpSaved': True,
            'showToast': {
                'message': str(_('2FA configurado correctamente')),
                'type': 'success',
            },
        })
        return resp

    messages.success(request, _('2FA configurado correctamente'))
    return redirect('passwords:detail', pk=pk)


@login_required
def totp_remove(request, pk):
    entry = get_object_or_404(PasswordEntry, pk=pk, vault__user=request.user)
    entry.set_totp_secret('')
    entry.version += 1
    entry.save(update_fields=['totp_secret_encrypted', 'totp_secret_nonce', 'totp_secret_salt', 'version'])
    PasswordHistory.objects.create(
        entry=entry,
        password_encrypted=entry.password_encrypted,
        password_nonce=entry.password_nonce,
        password_salt=entry.password_salt,
        changed_by=request.user,
        changes_summary='2FA eliminado',
    )

    if request.headers.get('HX-Request'):
        return render(request, 'passwords/includes/totp_section.html', {'entry': entry})

    messages.success(request, _('2FA eliminado'))
    return redirect('passwords:detail', pk=pk)


@login_required
def totp_qr(request, pk):
    entry = get_object_or_404(_accessible_entries(request.user), pk=pk)
    uri = entry.get_totp_uri()
    if not uri:
        return HttpResponse('Sin configuración 2FA', status=404)

    import qrcode
    img = qrcode.make(uri, box_size=6)
    buf = io.BytesIO()
    img.save(buf, format='PNG')
    buf.seek(0)
    return HttpResponse(buf, content_type='image/png')


@login_required
def totp_current(request, pk):
    entry = get_object_or_404(_accessible_entries(request.user), pk=pk)
    code = entry.get_current_totp()
    return JsonResponse({'code': code, 'has_totp': bool(code)})


@login_required
def entry_copy_data(request, pk):
    entry = get_object_or_404(_accessible_entries(request.user), pk=pk)
    return JsonResponse({
        'username': entry.get_username() or '',
        'password': entry.get_password() or '',
        'url': entry.url or '',
        'totp': entry.get_current_totp() or '',
    })


@login_required
def password_history_restore(request, pk, hist_pk):
    entry = get_object_or_404(PasswordEntry, pk=pk, vault__user=request.user)
    history = get_object_or_404(PasswordHistory, pk=hist_pk, entry=entry)

    old_password = entry.get_password()
    if old_password:
        PasswordHistory.objects.create(
            entry=entry,
            password_encrypted=entry.password_encrypted,
            password_nonce=entry.password_nonce,
            password_salt=entry.password_salt,
            changed_by=request.user,
        )

    entry.password_encrypted = history.password_encrypted
    entry.password_nonce = history.password_nonce
    entry.password_salt = history.password_salt
    entry.version += 1
    entry.save(update_fields=['password_encrypted', 'password_nonce', 'password_salt', 'version'])

    from apps.audit.models import AuditLog
    AuditLog.objects.create(
        user=request.user,
        action='PASSWORD_RESTORED',
        details=f'Restored password version from {history.created_at.strftime("%Y-%m-%d %H:%M")} for: {entry.name}',
        result='success',
        ip_address=request.META.get('REMOTE_ADDR', ''),
    )

    messages.success(request, _('Versión anterior restaurada correctamente'))
    return redirect('passwords:detail', pk=pk)


@login_required
def user_dashboard(request):
    import time as _time
    _t0 = _time.time()
    vault, created = Vault.objects.get_or_create(user=request.user)
    now = timezone.now()

    base_entries = PasswordEntry.objects.filter(
        vault=vault, is_deleted=False, is_obsolete=False
    )
    entries = list(base_entries.only(
        'pk', 'name', 'expires_at', 'is_favorite', 'is_compromised',
        'created_at', 'password_strength', 'password_hmac',
        'password_entropy', 'totp_secret_encrypted', 'totp_secret_nonce',
        'totp_secret_salt',
    ))
    total_entries = len(entries)

    def _is_expiring(e):
        return e.expires_at is not None and e.expires_at < now

    expiring_soon = sum(1 for e in entries if _is_expiring(e))
    entries_expiring_30d = sum(
        1 for e in entries
        if e.expires_at is not None and now <= e.expires_at <= now + timedelta(days=30)
    )
    favorites = sum(1 for e in entries if e.is_favorite)
    compromised_count = sum(1 for e in entries if e.is_compromised)
    entries_with_totp = [e for e in entries if e.has_totp]
    totp_count = len(entries_with_totp)
    no_totp_entries = [e for e in entries if not e.has_totp]
    no_totp_count = len(no_totp_entries)

    category_counts = base_entries.values('category__name').annotate(count=Count('id')).order_by('-count')
    sensitivity_counts = base_entries.values('sensitivity').annotate(count=Count('id')).order_by('sensitivity')

    folders = base_entries.values('folder__name').annotate(count=Count('id')).order_by('-count')

    shares_given = Share.objects.filter(entry__vault=vault, is_revoked=False).count()
    shares_received = Share.objects.filter(
        Q(shared_with_user=request.user) | Q(shared_with_group__members=request.user),
        Q(expires_at__isnull=True) | Q(expires_at__gt=now),
        is_revoked=False
    ).distinct().count()

    shared_to_me = Share.objects.filter(
        Q(shared_with_user=request.user) | Q(shared_with_group__members=request.user),
        Q(expires_at__isnull=True) | Q(expires_at__gt=now),
        is_revoked=False,
        entry__is_deleted=False,
        entry__is_obsolete=False,
    ).distinct().select_related('entry', 'shared_by')[:10]

    weak_passwords_count = sum(
        1 for e in entries
        if e.password_strength and e.password_strength in ('Débil', 'Muy Débil')
    )

    weak_entries = [
        e for e in entries
        if e.password_strength and e.password_strength in ('Débil', 'Muy Débil')
    ]
    weak_entries.sort(key=lambda e: e.password_entropy or 0)

    compromised_entries = [e for e in entries if e.is_compromised]

    hmac_counter = Counter(e.password_hmac for e in entries if e.password_hmac)
    duplicate_hmacs = {h for h, count in hmac_counter.items() if count > 1}

    duplicate_groups = []
    if duplicate_hmacs:
        dup_entries_by_hmac = {}
        for entry in entries:
            if entry.password_hmac in duplicate_hmacs:
                dup_entries_by_hmac.setdefault(entry.password_hmac, []).append(entry)
        duplicate_groups = list(dup_entries_by_hmac.values())

    reused_detail = []
    for group in duplicate_groups:
        for entry in group:
            reused_detail.append({'entry': entry, 'count': len(group)})
    reused_detail.sort(key=lambda item: item['count'], reverse=True)

    from apps.audit.models import AuditLog
    from apps.users.models import LoginHistory

    recent_activity = AuditLog.objects.filter(user=request.user)[:10]

    last_login = LoginHistory.objects.filter(user=request.user, success=True).order_by('-login_at').first()
    from apps.users.models import ActiveSession
    active_sessions_count = ActiveSession.objects.filter(user=request.user, expires_at__gt=now).count()

    all_passwords_count = total_entries
    avg_entropy = 0
    entropy_values = [e.password_entropy for e in entries if e.password_entropy > 0]
    if entropy_values:
        avg_entropy = sum(entropy_values) / len(entropy_values)

    score = 0
    score += min(weak_passwords_count * 20, 50)
    score += 25 if duplicate_groups else 0
    score += 25 if not request.user.mfa_enabled else 0
    score += min(compromised_count * 15, 30)

    total_risk_score = max(0, min(100, score))

    if total_risk_score >= 80:
        risk_label = 'Crítico'
        risk_color = 'danger'
    elif total_risk_score >= 60:
        risk_label = 'Alto'
        risk_color = 'danger'
    elif total_risk_score >= 40:
        risk_label = 'Moderado'
        risk_color = 'warning'
    else:
        risk_label = 'Bajo'
        risk_color = 'success'

    max_entropy = 140
    robustness_pct = min(100, round((avg_entropy / max_entropy) * 100)) if total_entries > 0 else 0
    weak_ratio = weak_passwords_count / total_entries if total_entries > 0 else 0
    robustness_pct = max(0, robustness_pct - round(weak_ratio * 40))

    if robustness_pct >= 80:
        robustness_label = 'Muy Robusta'
        robustness_color = 'success'
    elif robustness_pct >= 60:
        robustness_label = 'Robusta'
        robustness_color = 'info'
    elif robustness_pct >= 40:
        robustness_label = 'Moderada'
        robustness_color = 'warning'
    elif robustness_pct >= 20:
        robustness_label = 'Débil'
        robustness_color = 'danger'
    else:
        robustness_label = 'Muy Débil'
        robustness_color = 'danger'

    secret_count = Secret.objects.filter(user=request.user, is_deleted=False).count()

    emergency_contact_required = request.user.can_manage_users() and not request.user.has_emergency_contact()
    emergency_contact_set = request.user.has_emergency_contact()

    old_entry = min(entries, key=lambda e: e.created_at, default=None) if entries else None
    new_entry = max(entries, key=lambda e: e.created_at, default=None) if entries else None
    oldest_password_date = old_entry.created_at if old_entry else None
    newest_password_date = new_entry.created_at if new_entry else None

    context = {
        'total_entries': total_entries,
        'expiring_soon': expiring_soon,
        'entries_expiring_30d': entries_expiring_30d,
        'favorites': favorites,
        'totp_count': totp_count,
        'no_totp_count': no_totp_count,
        'no_totp_entries': no_totp_entries,
        'weak_passwords_count': weak_passwords_count,
        'weak_entries': weak_entries,
        'compromised_entries': compromised_entries,
        'reused_detail': reused_detail,
        'duplicate_groups': duplicate_groups,
        'total_risk_score': round(total_risk_score, 1),
        'risk_label': risk_label,
        'risk_color': risk_color,
        'shares_given': shares_given,
        'shares_received': shares_received,
        'shared_to_me': shared_to_me,
        'category_counts': category_counts,
        'sensitivity_counts': sensitivity_counts,
        'folders': folders,
        'recent_activity': recent_activity,
        'last_login': last_login,
        'avg_entropy': round(avg_entropy, 1),
        'all_passwords_count': all_passwords_count,
        'oldest_password_date': oldest_password_date,
        'newest_password_date': newest_password_date,
        'mfa_enabled': request.user.mfa_enabled,
        'compromised_count': compromised_count,
        'robustness_pct': robustness_pct,
        'robustness_label': robustness_label,
        'robustness_color': robustness_color,
        'active_sessions_count': active_sessions_count,
        'secret_count': secret_count,
        'emergency_contact_required': emergency_contact_required,
        'emergency_contact_set': emergency_contact_set,
    }
    import logging
    _t1 = _time.time()
    response = render(request, 'passwords/user_dashboard.html', context)
    _t2 = _time.time()
    logging.getLogger('apps.passwords').warning(
        'UDASH request=%.3f query=%.3f render=%.3f total=%d entries',
        _t1 - _t0, _t1 - _t0, _t2 - _t1, total_entries,
    )
    return response


@login_required
def complete_onboarding(request):
    """Marca la guía de bienvenida como completada para el usuario."""
    if not request.user.onboarding_completed:
        request.user.onboarding_completed = True
        request.user.save(update_fields=['onboarding_completed'])
    return JsonResponse({'ok': True})


@login_required
@require_POST
def shared_password_create(request):
    """Crea una contraseña compartida por enlace público temporal (máx. 7 días).

    Recibe la contraseña en texto plano (vía form en modal) y devuelve JSON con
    la URL pública. GET no está permitido: la creación siempre es vía modal.
    """
    password = (request.POST.get('password') or '').strip()
    if not password:
        return JsonResponse({'status': 'error', 'message': _('Ingresa la contraseña que deseas compartir.')})
    if len(password) > 4096:
        return JsonResponse({'status': 'error', 'message': _('La contraseña es demasiado larga (máx. 4096 caracteres).')})

    try:
        days = int(request.POST.get('days') or '7')
    except (TypeError, ValueError):
        days = 7
    days = max(1, min(days, 7))

    max_uses_raw = request.POST.get('max_uses', '').strip()
    max_uses = 7
    if max_uses_raw:
        try:
            max_uses = int(max_uses_raw)
        except (TypeError, ValueError):
            max_uses = 7
        max_uses = max(1, min(max_uses, 7))

    share = SharedPassword.objects.create(
        token=_secrets.token_urlsafe(32),
        created_by=request.user,
        days=days,
        max_uses=max_uses,
        expires_at=timezone.now() + timedelta(days=days),
    )
    share.set_password(password)
    share.save(update_fields=['password_encrypted', 'password_nonce', 'password_salt'])

    from apps.audit.models import AuditLog
    AuditLog.objects.create(
        user=request.user,
        action='PASSWORD_SHARED',
        details=f'Created public share for a pasted password ({days} days, max {max_uses} uses)',
        result='success',
        ip_address=request.META.get('REMOTE_ADDR', ''),
    )

    url = request.build_absolute_uri(
        reverse('public_link', kwargs={'token': share.token})
    )
    return JsonResponse({
        'status': 'ok',
        'url': url,
        'pk': str(share.pk),
        'days': days,
        'max_uses': max_uses,
        'expires_at': share.expires_at.strftime('%d/%m/%Y %H:%M'),
    })


def shared_password_view(request, token):
    """Vista pública (sin autenticación): muestra la contraseña compartida
    nublada, con botones de copiar y ojito para revelarla.

    El enlace se bloquea si expiró por tiempo o si se agotó el límite de visitas.
    """
    share = get_object_or_404(SharedPassword, token=token)
    now = timezone.now()

    status = 'valid'
    if now > share.expires_at:
        status = 'expired'
    elif share.is_exhausted():
        status = 'exhausted'

    context = {
        'status': status,
        'expires_at': share.expires_at,
        'days_left': share.days_left(),
        'max_uses': share.max_uses,
        'access_count': share.access_count,
    }

    if status == 'valid':
        SharedPassword.objects.filter(pk=share.pk).update(
            access_count=F('access_count') + 1,
            last_accessed_at=now,
        )
        share.access_count += 1
        context['uses_left'] = share.uses_left()
        context['password'] = share.get_password()

    return render(request, 'public/shared_password.html', context)

