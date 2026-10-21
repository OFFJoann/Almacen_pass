from django.core.management.base import BaseCommand
from django.db.models import Count

from apps.notifications.models import Notification
from apps.users.models import TrustedDevice


class Command(BaseCommand):
    help = (
        'Consolida los dispositivos de confianza duplicados por usuario e IP '
        'y elimina las notificaciones repetidas de solicitud de aprobación.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run', action='store_true',
            help='Muestra lo que se eliminaría sin aplicar cambios.',
        )
        parser.add_argument(
            '--sin-notificaciones', action='store_true',
            help='No elimina notificaciones duplicadas de solicitud de aprobación.',
        )

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        duplicados = 0

        grupos = (
            TrustedDevice.objects.exclude(ip_address__isnull=True)
            .values('user_id', 'ip_address')
            .annotate(total=Count('id'))
            .filter(total__gt=1)
        )

        for grupo in grupos:
            qs = TrustedDevice.objects.filter(
                user_id=grupo['user_id'], ip_address=grupo['ip_address']
            )
            keeper = (
                qs.filter(status=TrustedDevice.STATUS_APPROVED).order_by('-last_seen').first()
                or qs.filter(status=TrustedDevice.STATUS_PENDING).order_by('-last_seen').first()
                or qs.order_by('-last_seen').first()
            )
            if keeper is None:
                continue

            sobra = qs.exclude(pk=keeper.pk)
            if keeper.status != TrustedDevice.STATUS_APPROVED:
                sobra = sobra.exclude(status=TrustedDevice.STATUS_APPROVED)

            total = sobra.count()
            if not total:
                continue

            usuario = keeper.user.email
            self.stdout.write(
                f'{usuario} | {grupo["ip_address"]} | {grupo["total"]} registros | '
                f'conserva pk={keeper.pk} ({keeper.status}) | elimina {total}'
            )
            if not dry_run:
                sobra.delete()
            duplicados += total

        self.stdout.write(self.style.SUCCESS(
            f'Disposivos duplicados consolidados: {duplicados}'
            + (' (simulación)' if dry_run else '')
        ))

        if options['sin_notificaciones']:
            return

        repetidas = (
            Notification.objects.filter(title='Nuevo dispositivo pendiente')
            .values('user_id', 'title', 'message')
            .annotate(total=Count('id'))
            .filter(total__gt=1)
        )
        borradas = 0
        for grupo in repetidas:
            qs = Notification.objects.filter(
                user_id=grupo['user_id'],
                title=grupo['title'],
                message=grupo['message'],
            ).order_by('-created_at')
            sobra = list(qs[1:])
            if not sobra:
                continue
            self.stdout.write(
                f'Notificaciones repetidas ({grupo["total"]}) para usuario_id='
                f'{grupo["user_id"]}: se conservan 1, se eliminan {len(sobra)}'
            )
            if not dry_run:
                Notification.objects.filter(
                    pk__in=[n.pk for n in sobra]
                ).delete()
            borradas += len(sobra)

        self.stdout.write(self.style.SUCCESS(
            f'Notificaciones duplicadas eliminadas: {borradas}'
            + (' (simulación)' if dry_run else '')
        ))
