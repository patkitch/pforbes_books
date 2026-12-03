"""Dedicated HTTPS accounting rehearsal. Never points at the existing ops DB."""
import os
from django.core.exceptions import ImproperlyConfigured
from .settings import *

if os.environ.get("ACCOUNTING_HOSTED_REHEARSAL")!="yes":
    raise ImproperlyConfigured("Explicit hosted rehearsal opt-in required.")
host=os.environ.get("ACCOUNTING_HOST","").strip().lower()
if not host or "." not in host or any(c not in "abcdefghijklmnopqrstuvwxyz0123456789.-" for c in host) or host=="ops.pforbesart.com" or host=="pforbes-books-uuad7.ondigitalocean.app":
    raise ImproperlyConfigured("Use a separate dedicated accounting hostname.")
if not os.environ.get("ACCOUNTING_DATABASE_URL") or not os.environ.get("ACCOUNTING_SECRET_KEY"):
    raise ImproperlyConfigured("Dedicated accounting database and secret required.")
if len(os.environ["ACCOUNTING_SECRET_KEY"])<50:
    raise ImproperlyConfigured("Use a strong dedicated Django secret.")
DATABASES={"default":env.db_url("ACCOUNTING_DATABASE_URL")}
db=DATABASES["default"]
if db["ENGINE"]!="django.db.backends.postgresql" or db["NAME"]!="pforbes_accounting_rehearsal" or db["USER"]!="pforbes_accounting_rehearsal":
    raise ImproperlyConfigured("Use a dedicated rehearsal PostgreSQL database and role.")
if not db.get("HOST") or db["HOST"] in ("localhost","127.0.0.1","::1"):
    raise ImproperlyConfigured("Hosted rehearsal requires a dedicated remote database.")
db.setdefault("OPTIONS",{})["sslmode"]="require"
SECRET_KEY=os.environ["ACCOUNTING_SECRET_KEY"]
DEBUG=False
ALLOWED_HOSTS=[host]
CSRF_TRUSTED_ORIGINS=["https://"+host]
SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO","https")
SECURE_SSL_REDIRECT=True
SESSION_COOKIE_SECURE=True
CSRF_COOKIE_SECURE=True
SESSION_COOKIE_HTTPONLY=True
SESSION_COOKIE_SAMESITE="Lax"
SESSION_ENGINE="django.contrib.sessions.backends.db"
SECURE_HSTS_SECONDS=3600
SECURE_REFERRER_POLICY="same-origin"
X_FRAME_OPTIONS="DENY"
INSTALLED_APPS=[a for a in INSTALLED_APPS if a.startswith("django.contrib.")]
INSTALLED_APPS += ["accounting.apps.AccountingConfig","accounting_contacts.apps.AccountingContactsConfig","accounting_imports.apps.AccountingImportsConfig","accounting_profile.apps.AccountingProfileConfig"]
ROOT_URLCONF="config.urls_accounting_hosted"
# No financial posting on the first online rehearsal.
ACCOUNTING_HOSTED_READ_ONLY=True
# Conversion boundary independent of report year; keep rehearsal default until cutover.
ACCOUNTING_LEDGER_START=os.environ.get("ACCOUNTING_LEDGER_START","2026-01-01")

# Keep the existing Windows migration history untouched.
MIGRATION_MODULES={"accounting":"accounting.hosted_migrations"}
STATIC_URL="/static/"

# Log CSRF rejection reasons without request bodies, cookies or credentials.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"csrf_console": {"class": "logging.StreamHandler"}},
    "loggers": {
        "django.security.csrf": {
            "handlers": ["csrf_console"],
            "level": "WARNING",
            "propagate": False,
        },
    },
}
