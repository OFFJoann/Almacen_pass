import django
django.setup()
from django.conf import settings
import importlib
for path in settings.MIDDLEWARE:
    if not any(k in path for k in ('RequireLogin', 'SessionSecurity', 'UpdateActivity', 'ForcePasswordChange')):
        continue
    m, c = path.rsplit('.', 1)
    try:
        getattr(importlib.import_module(m), c).__call__ = lambda self, request: self.get_response(request)
    except Exception:
        pass

from django.test import Client
from django.urls import reverse
from apps.users.models import User

u = User.objects.filter(is_superuser=True).first() or User.objects.first()
c = Client(); c.force_login(u)
names = ['passwords:dashboard', 'passwords:vault', 'passwords:trash', 'passwords:obsolete',
         'passwords:import', 'secrets:list', 'audit:my_activity', 'notifications:list',
         'passwords:password_generator', 'passwords:folder_create', 'passwords:category_create',
         'passwords:entry_create', 'authentication:setup_mfa']
for n in names:
    try:
        url = reverse(n)
    except Exception as e:
        print(f'{n}: reverse FAIL {e}'); continue
    r = c.get(url)
    flag = 'OK' if r.status_code == 200 else '!!'
    print(f'{flag} {r.status_code} {n} {url}')
