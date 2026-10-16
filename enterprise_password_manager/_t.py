import django
django.setup()
from django.conf import settings
import importlib

for path in settings.MIDDLEWARE:
    if not any(k in path for k in ('RequireLogin', 'SessionSecurity', 'UpdateActivity', 'ForcePasswordChange')):
        continue
    module_path, cls_name = path.rsplit('.', 1)
    try:
        mod = importlib.import_module(module_path)
        cls = getattr(mod, cls_name)
        cls.__call__ = lambda self, request: self.get_response(request)
    except Exception:
        pass

from django.test import Client
from apps.users.models import User

u = User.objects.filter(is_superuser=True).first() or User.objects.first()
c = Client()
c.force_login(u)
r = c.get('/vault/')
print('vault status', r.status_code)
html = r.content.decode()
for needle in ('family=Geist', 'v=20261015-1', 'data-bs-theme'):
    print('html', needle, '->', needle in html)
r2 = c.get('/secrets/')
print('secrets status', r2.status_code, 'Geist', 'family=Geist' in r2.content.decode())
r3 = c.get('/static/css/epm.css')
print('static css status', r3.status_code, 'has bn-primary', b'--bn-primary' in r3.content, 'len', len(r3.content))
