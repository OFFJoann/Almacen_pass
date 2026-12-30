import csv
import io
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.utils import timezone
from rest_framework.authtoken.models import Token

from apps.passwords.models import PasswordEntry, PasswordHistory, Share, Vault
from apps.passwords.views import _accessible_entries, _parse_keeper_csv
from apps.secrets.models import Secret, SecretShare
from apps.secrets.views import _active_shares_for
from apps.users.models import ActiveSession, Group, GroupMembership, TrustedDevice

User = get_user_model()
AGENT = 'Mozilla/5.0 Chrome/140.0'


def make_user(email):
    return User.objects.create_user(email=email, password='Clave-Segura-2026!', full_name=email)


class BaseTest(TestCase):
    def setUp(self):
        self.owner = make_user('dueno@example.com')
        self.other = make_user('otro@example.com')
        self.group = Group.objects.create(name='Equipo')
        GroupMembership.objects.create(user=self.other, group=self.group)
        self.entry = PasswordEntry(
            vault=Vault.objects.create(user=self.owner), name='Correo', url='https://mail.example.com/login',
        )
        self.entry.set_username('ana')
        self.entry.set_password('original')
        self.entry.set_notes('nota')
        self.entry.save()

    def web_login(self, user):
        self.client.force_login(user)
        self.client.defaults['HTTP_USER_AGENT'] = AGENT
        self.client.cookies['tico_device_id'] = 'dev-' + str(user.pk)[:8]
        TrustedDevice.objects.create(
            user=user, device_id='dev-' + str(user.pk)[:8], status=TrustedDevice.STATUS_APPROVED,
        )
        return self.open_session(user, trusted=True)

    def open_session(self, user, trusted):
        return ActiveSession.objects.create(
            user=user, session_key=self.client.session.session_key, ip_address='127.0.0.1',
            is_trusted=trusted, expires_at=timezone.now() + timedelta(hours=1),
        )


class ShareExpiryTest(BaseTest):
    def test_password_share(self):
        for target in ({'shared_with_user': self.other}, {'shared_with_group': self.group}):
            share = Share.objects.create(entry=self.entry, shared_by=self.owner, **target)
            self.assertIn(self.entry, _accessible_entries(self.other))
            share.expires_at = timezone.now() - timedelta(minutes=1)
            share.save()
            self.assertNotIn(self.entry, _accessible_entries(self.other))
        self.assertIn(self.entry, _accessible_entries(self.owner))

    def test_expired_share_blocked_in_web(self):
        share = Share.objects.create(entry=self.entry, shared_by=self.owner, shared_with_user=self.other)
        self.web_login(self.other)
        url = f'/vault/entry/{self.entry.pk}/copy-data/'
        self.assertEqual(self.client.get(url).json()['password'], 'original')
        Share.objects.filter(pk=share.pk).update(expires_at=timezone.now() - timedelta(minutes=1))
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_secret_share(self):
        secret = Secret(user=self.owner, type='api_key', name='API')
        secret.set_data({'api_key': 'x'})
        secret.save()
        self.web_login(self.other)
        url = f'/secrets/{secret.pk}/'
        self.assertEqual(self.client.get(url).status_code, 404)
        share = SecretShare.objects.create(secret=secret, shared_by=self.owner, shared_with_group=self.group)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertContains(self.client.get('/secrets/'), 'API')
        share.expires_at = timezone.now() - timedelta(minutes=1)
        share.save()
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertFalse(_active_shares_for(self.other).exists())


class KeeperImportTest(BaseTest):
    def test_formats(self):
        for sep in '\t;,':
            for encoding in ('utf-8', 'utf-8-sig', 'cp1252'):
                text = f'Nombre{sep}Usuario{sep}Clave{sep}Link\r\nBanco Ñ{sep}ana{sep}" cl{sep}ave"{sep}banco.com\r\n{sep}{sep}{sep}\r\n'
                self.assertEqual(_parse_keeper_csv(text.encode(encoding)), [{
                    'name': 'Banco Ñ', 'username': 'ana', 'password': f' cl{sep}ave', 'url': 'https://banco.com',
                }])

    def test_missing_columns(self):
        with self.assertRaisesMessage(ValueError, 'clave'):
            _parse_keeper_csv(b'Nombre,Usuario,Link\na,b,c\n')

    def test_upload(self):
        self.web_login(self.owner)
        file = SimpleUploadedFile('keeper.csv', b'Nombre\tUsuario\tClave\tLink\nWeb\tluis\ts3cr3t\thttps://web.com\n')
        self.client.post('/vault/import/', {'source': 'keeper', 'file': file})
        entry = PasswordEntry.objects.get(name='Web', vault__user=self.owner)
        self.assertEqual((entry.get_username(), entry.get_password(), entry.url), ('luis', 's3cr3t', 'https://web.com'))


class ExtensionApiTest(BaseTest):
    def api(self, user):
        ActiveSession.objects.get_or_create(user=user, defaults={
            'session_key': 'web-' + str(user.pk), 'ip_address': '127.0.0.1', 'is_trusted': True,
            'expires_at': timezone.now() + timedelta(hours=1),
        })
        return {'HTTP_AUTHORIZATION': 'Token ' + Token.objects.get_or_create(user=user)[0].key}

    def test_token_requires_approved_device(self):
        self.client.force_login(self.other)
        key = self.client.session.session_key
        session = self.open_session(self.other, trusted=False)
        self.client.cookies.clear()
        self.assertEqual(self.client.post('/api/auth/token/session/', HTTP_X_SESSION_ID=key).status_code, 403)
        session.is_trusted = True
        session.save()
        self.assertIn('token', self.client.post('/api/auth/token/session/', HTTP_X_SESSION_ID=key).json())

    def test_token_without_password_is_gone(self):
        response = self.client.post('/api/auth/token/mfa/', {'user_id': str(self.owner.pk), 'code': '000000'})
        self.assertEqual(response.status_code, 404)

    def test_revoked_token_answers_401(self):
        headers = self.api(self.owner)
        self.assertEqual(self.client.get('/api/auth/me/', **headers).status_code, 200)
        Token.objects.all().delete()
        self.assertEqual(self.client.get('/api/auth/me/', **headers).status_code, 401)

    def test_token_expires_with_web_session(self):
        for change in ({'expires_at': timezone.now() - timedelta(minutes=1)}, {'is_trusted': False}):
            headers = self.api(self.owner)
            self.assertEqual(self.client.get('/api/passwords/entries/', **headers).status_code, 200)
            ActiveSession.objects.filter(user=self.owner).update(**change)
            self.assertEqual(self.client.get('/api/auth/me/', **headers).status_code, 401)
            self.assertFalse(Token.objects.filter(user=self.owner).exists())
            ActiveSession.objects.filter(user=self.owner).delete()

    def test_old_token_is_replaced_in_new_session(self):
        old = Token.objects.create(user=self.other)
        self.client.force_login(self.other)
        key = self.client.session.session_key
        self.open_session(self.other, trusted=True)
        self.client.cookies.clear()
        new = self.client.post('/api/auth/token/session/', HTTP_X_SESSION_ID=key).json()['token']
        self.assertNotEqual(new, old.key)
        again = self.client.post('/api/auth/token/session/', HTTP_X_SESSION_ID=key).json()['token']
        self.assertEqual(new, again)

    def test_passphrase(self):
        data = self.client.get(
            '/api/passwords/generate/?passphrase=true&num_words=4', **self.api(self.owner)).json()
        self.assertRegex(data['password'], r'^([a-z]{6}-){3}[a-z]{6}$')
        self.assertGreater(data['entropy'], 70)

    def test_shared_badge_only_for_receiver(self):
        Share.objects.create(entry=self.entry, shared_by=self.owner, shared_with_user=self.other)
        get = lambda user: self.client.get('/api/passwords/entries/', **self.api(user)).json()['results'][0]
        self.assertIsNone(get(self.owner)['shared_by_email'])
        self.assertEqual(get(self.other)['shared_by_email'], self.owner.email)

    def test_password_update_keeps_history(self):
        self.client.patch(
            f'/api/passwords/entries/{self.entry.pk}/', {'password': 'nueva'},
            content_type='application/json', **self.api(self.owner),
        )
        self.entry.refresh_from_db()
        self.assertEqual((self.entry.get_password(), self.entry.get_notes()), ('nueva', 'nota'))
        self.assertEqual(PasswordHistory.objects.get(entry=self.entry).get_password(), 'original')


class RoboFormImportTest(BaseTest):
    TOTP = 'TOTP KEY$,,,,JBSWY3DPEHPK3PXP'

    def setUp(self):
        super().setUp()
        self.entry.delete()
        self.web_login(self.owner)

    def load(self, *rows, source='roboform', raw=None):
        if raw is None:
            buffer = io.StringIO()
            writer = csv.writer(buffer)
            writer.writerow(['Name', 'Url', 'MatchUrl', 'Login', 'Pwd', 'Note', 'Folder', 'RfFieldsV2'])
            writer.writerows([r[0], r[1], '', *r[2:]] for r in rows)
            raw = buffer.getvalue().encode()
        response = self.client.post(
            '/vault/import/', {'source': source, 'file': SimpleUploadedFile('r.csv', raw)},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        return response.json()

    def accounts(self):
        return sorted(
            (e.get_username(), e.get_password(), e.has_totp)
            for e in PasswordEntry.objects.filter(vault__user=self.owner)
        )

    def test_accounts_of_same_site_are_kept_apart(self):
        rows = [
            ('A', 'https://g.com', 'ana', 'p1', '', '', ''),
            ('B', 'https://g.com', 'luis', 'p2', '', '', self.TOTP),
            ('C', 'https://g.com', 'eva', 'p3', '', '', self.TOTP),
            ('D', 'https://g.com', 'ana', 'otra', '', '', self.TOTP),
        ]
        self.assertTrue(self.load(*rows)['ok'])
        self.assertEqual(self.accounts(), [
            ('ana', 'otra', True), ('ana', 'p1', False), ('eva', 'p3', True), ('luis', 'p2', True),
        ])

    def test_totp_row_completes_its_account(self):
        result = self.load(
            ('A', 'https://g.com', 'ana', 'p1', '', '', ''),
            ('A 2FA', 'https://www.g.com', 'Ana', '', '', '', self.TOTP),
            ('A 2FA', 'https://g.com', 'ana', 'p1', '', '', self.TOTP),
        )
        self.assertEqual(self.accounts(), [('ana', 'p1', True)])
        self.assertEqual(
            result['message'], 
            'Importación completada. Contraseñas nuevas: 1. '
            'Completadas con 2FA o datos que faltaban: 1. Ya existían: 1.')

    def test_folders_long_notes_and_rf_fields(self):
        note = 'x' * 140000
        self.load(
            ('A', 'https://a.com', '', '', note, '/Trabajo/Bancos', 'User ID$,,,,ana', 'Password$,,,,p1'),
            ('B', 'https://b.com', 'b', 'p', '', '/Trabajo', ''),
        )
        a = PasswordEntry.objects.get(name='A')
        self.assertEqual((a.get_username(), a.get_password(), a.get_notes()), ('ana', 'p1', note))
        self.assertEqual((a.folder.name, a.folder.parent.name), ('Bancos', 'Trabajo'))
        self.assertEqual(PasswordEntry.objects.get(name='B').folder, a.folder.parent)

    def test_failure_saves_nothing_and_explains(self):
        keeper = b'Nombre,Usuario,Clave\na,b,c\n'
        self.assertIn('link', self.load(raw=keeper, source='keeper')['message'])
        self.assertIn('RoboForm', self.load(raw=keeper)['message'])
        self.assertIn('columnas name', self.load(raw=keeper, source='csv')['message'])
        self.assertIn('No se encontraron registros', self.load()['message'])
        self.assertIn('origen elegido', self.load(raw=b'no es json', source='bitwarden')['message'])
        with patch.object(PasswordEntry, 'set_notes', side_effect=[None, RuntimeError('interno')]):
            result = self.load(*[(n, 'https://a.com', n, 'p', '', '', '') for n in 'ab'])
        self.assertFalse(result['ok'])
        self.assertNotIn('interno', result['message'])
        self.assertEqual(self.accounts(), [])
