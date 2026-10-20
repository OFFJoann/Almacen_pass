import django.db.models.deletion
import django.utils.timezone
import uuid
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('users', '0011_user_failed_local_attempts'),
    ]

    operations = [
        migrations.AddField(
            model_name='group',
            name='max_devices',
            field=models.PositiveSmallIntegerField(default=0, help_text='Número máximo de dispositivos aprobados por miembro. 0 = sin límite. Se aplica el valor más restrictivo entre los grupos del usuario.', verbose_name='límite de dispositivos'),
        ),
        migrations.CreateModel(
            name='TrustedDevice',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('device_id', models.CharField(max_length=64, verbose_name='identificador de dispositivo')),
                ('status', models.CharField(choices=[('pending', 'Pendiente'), ('approved', 'Aprobado'), ('rejected', 'Rechazado'), ('revoked', 'Revocado')], default='pending', max_length=20, verbose_name='estado')),
                ('label', models.CharField(blank=True, default='', max_length=150, verbose_name='etiqueta')),
                ('browser', models.CharField(blank=True, default='', max_length=100, verbose_name='navegador')),
                ('os', models.CharField(blank=True, default='', max_length=100, verbose_name='sistema operativo')),
                ('device_type', models.CharField(blank=True, default='', max_length=50, verbose_name='tipo de dispositivo')),
                ('user_agent', models.TextField(blank=True, default='', verbose_name='agente de usuario')),
                ('ip_address', models.GenericIPAddressField(blank=True, null=True, verbose_name='dirección IP')),
                ('first_seen', models.DateTimeField(default=django.utils.timezone.now, verbose_name='visto por primera vez')),
                ('last_seen', models.DateTimeField(default=django.utils.timezone.now, verbose_name='visto por última vez')),
                ('reviewed_at', models.DateTimeField(blank=True, null=True, verbose_name='revisado el')),
                ('review_note', models.CharField(blank=True, default='', max_length=255, verbose_name='nota de revisión')),
                ('reviewed_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='reviewed_devices', to=settings.AUTH_USER_MODEL)),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='trusted_device_records', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'verbose_name': 'dispositivo de confianza',
                'verbose_name_plural': 'dispositivos de confianza',
                'ordering': ['-last_seen'],
                'indexes': [models.Index(fields=['user', 'status'], name='users_trust_user_id_1fd1cb_idx'), models.Index(fields=['status', '-last_seen'], name='users_trust_status_b3bbd2_idx')],
                'unique_together': {('user', 'device_id')},
            },
        ),
    ]
