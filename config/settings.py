from pathlib import Path

from decouple import Csv, config
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent

DEBUG = config("DEBUG", default=True, cast=bool)
_DEVELOPMENT_SECRET_KEY = "dev-only-change-before-production"
SECRET_KEY = config("SECRET_KEY", default=_DEVELOPMENT_SECRET_KEY)
if not DEBUG and SECRET_KEY == _DEVELOPMENT_SECRET_KEY:
    raise ImproperlyConfigured("Set a strong SECRET_KEY whenever DEBUG is false.")

ALLOWED_HOSTS = config(
    "ALLOWED_HOSTS",
    default="localhost,127.0.0.1,.app.github.dev",
    cast=Csv(),
)
# DEMO-001: Render publishes the service's own hostname; accept it without a manual setting.
RENDER_EXTERNAL_HOSTNAME = config("RENDER_EXTERNAL_HOSTNAME", default="").strip()
if RENDER_EXTERNAL_HOSTNAME and RENDER_EXTERNAL_HOSTNAME not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append(RENDER_EXTERNAL_HOSTNAME)

DJANGO_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
]

LOCAL_APPS = [
    "accounts",
    "permissions",
    "settings_core",
    "master_data",
    "inventory",
    "purchases",
    "sales",
    "cashboxes",
    "reports",
    "closing",
    "audit",
    "imports",
    "barcode",
    "expenses",
    "shareholders",  # HG-146
    "pricing",
    "taxes",
    "einvoice",
    "units",
    "batches",
    "variants",
    "serials",
    "installments",
    "fixed_assets",
    "shifts",
    "parties",
    "search",
    "offline_pos",
    "staff",
    "appointments",
    "agreements",
    "restaurant",
    "projects",
    "manufacturing",
    "printing",
    "entities",
    "ledger",
    "medical",
    "education",
    "workorders",
    "orders",
    "pharmacy",
    "attendance",
    "payroll",
    "promotions",
    "loyalty",
    "banking",
    "cheques",
    "onlinestore",
    "shipping",
    "ereceipt",
    "messaging",
    "feedback",
    "change_requests",  # HG-156: «طلب تعديل» from any screen, answered by the team
    "approvals",
    "attachments",
    "settlements",  # HG-069: which payment settles which invoice
    "deposits",  # HG-069 (S5): deposits at booking
    "payments",  # HG-070 (S4): online payment links (Paymob first)
    "giftcards",  # HG-071 (S6): gift cards (a liability until spent)
    "ai",  # HG-078 (A0): one AI provider layer, mock unless a server sets it live
    "guarantees",  # HG-123 (C4): letters of guarantee and their renewal dates (memo only, no money moves)
    "tenders",  # HG-126 (C8): tender study and price analysis (no money moves; winning calls the projects services)
]

INSTALLED_APPS = DJANGO_APPS + LOCAL_APPS

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    # OPS-001: serves collected static files in production without a separate web server.
    "whitenoise.middleware.WhiteNoiseMiddleware",
    # CLIENT-TENANCY: on the customer server the host name picks the client's own database. A no-op unless
    # CLIENT_TENANCY is on; must run before the demo sandbox, sessions and anything else that reads the database.
    "config.client_tenancy.ClientTenantMiddleware",
    # DEMO-SANDBOX: on a showcase install, each visitor works in a private copy
    # of the demo database. A no-op everywhere else; must run before sessions.
    "config.demo_sandbox.DemoSandboxMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    # UX Wave 3: ?lang=en renders dates and decimals in English (display only).
    "config.middleware.PageLanguageMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.auth.middleware.LoginRequiredMiddleware",
    "accounts.middleware.ForcePasswordChangeMiddleware",
    # The contracting client (11 Dec 2026): a custody user («عهدة») sees the expenses register only (expenses.custody).
    "expenses.custody.CustodyFenceMiddleware",
    # HG-157: a user whose role is «حضور وانصراف فقط» sees «حضوري وانصرافي» and their profile, nothing else (attendance.only).
    "attendance.only.AttendanceOnlyFenceMiddleware",
    "settings_core.module_gate.ModuleGateMiddleware",
    # ENT-002: which entity the signed-in user is working in (menu, words, books).
    "entities.current.CurrentEntityMiddleware",
    # DEMO-TRACK: on a showcase, note which pages each visitor opens. A no-op elsewhere.
    "feedback.tracking.DemoVisitMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "config.middleware.NoStoreHtmlMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "config.demo.demo_context",
                "change_requests.context.change_requests",
                "reports.report_tools.report_tools",
            ],
        },
    },
]

DATABASE_BACKEND = config("DATABASE_BACKEND", default="sqlite").strip().lower()
# DEPLOY-001: one connection string, pasted as the provider shows it
# (e.g. Supabase -> Connect -> Session pooler). It wins over the POSTGRES_* parts.
DATABASE_URL = config("DATABASE_URL", default="").strip()
if DATABASE_URL:
    from urllib.parse import parse_qs, unquote, urlsplit

    _url = urlsplit(DATABASE_URL)
    if _url.scheme not in {"postgres", "postgresql"}:
        raise ImproperlyConfigured("DATABASE_URL must start with postgresql://")
    _query = {key: values[-1] for key, values in parse_qs(_url.query).items()}
    _local = (_url.hostname or "") in {"localhost", "127.0.0.1", "::1"}
    DATABASE_BACKEND = "postgresql"
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": unquote(_url.path.lstrip("/")) or "postgres",
            "USER": unquote(_url.username or ""),
            "PASSWORD": unquote(_url.password or ""),
            "HOST": _url.hostname or "",
            "PORT": str(_url.port or 5432),
            "CONN_MAX_AGE": config("DATABASE_CONN_MAX_AGE", default=60, cast=int),
            "CONN_HEALTH_CHECKS": True,
            # A remote database is always reached over TLS unless the URL says otherwise.
            "OPTIONS": {"sslmode": _query.get("sslmode", "prefer" if _local else "require")},
        }
    }
elif DATABASE_BACKEND == "sqlite":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": config("SQLITE_PATH", default=str(BASE_DIR / "db.sqlite3")),
        }
    }
elif DATABASE_BACKEND in {"postgres", "postgresql"}:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": config("POSTGRES_DB"),
            "USER": config("POSTGRES_USER"),
            "PASSWORD": config("POSTGRES_PASSWORD"),
            "HOST": config("POSTGRES_HOST", default="localhost"),
            "PORT": config("POSTGRES_PORT", default="5432"),
            "CONN_MAX_AGE": config("DATABASE_CONN_MAX_AGE", default=60, cast=int),
        }
    }
    postgres_sslmode = config("POSTGRES_SSLMODE", default="").strip()
    if postgres_sslmode:
        DATABASES["default"]["OPTIONS"] = {"sslmode": postgres_sslmode}
else:
    raise ImproperlyConfigured(
        "DATABASE_BACKEND must be either 'sqlite' or 'postgresql'."
    )

# DEMO-FEEDBACK: testers' notes live outside every demo copy, in their own
# database. FEEDBACK_DATABASE_URL (PostgreSQL, e.g. a free Supabase project)
# keeps them across restarts; otherwise a local SQLite file.
FEEDBACK_DATABASE_URL = config("FEEDBACK_DATABASE_URL", default="").strip()
if FEEDBACK_DATABASE_URL:
    from urllib.parse import parse_qs as _fb_qs, unquote as _fb_unquote, urlsplit as _fb_split

    _fb = _fb_split(FEEDBACK_DATABASE_URL)
    if _fb.scheme not in {"postgres", "postgresql"}:
        raise ImproperlyConfigured("FEEDBACK_DATABASE_URL must start with postgresql://")
    _fb_query = {key: values[-1] for key, values in _fb_qs(_fb.query).items()}
    DATABASES["feedback"] = {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": _fb_unquote(_fb.path.lstrip("/")) or "postgres",
        "USER": _fb_unquote(_fb.username or ""),
        "PASSWORD": _fb_unquote(_fb.password or ""),
        "HOST": _fb.hostname or "",
        "PORT": str(_fb.port or 5432),
        "CONN_HEALTH_CHECKS": True,
        "OPTIONS": {"sslmode": _fb_query.get("sslmode", "require")},
    }
else:
    DATABASES["feedback"] = {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": config("FEEDBACK_SQLITE_PATH", default=str(BASE_DIR / "feedback.sqlite3")),
    }
DATABASE_ROUTERS = ["feedback.router.FeedbackRouter"]

# USERS-001: passwords set from the users screen and the password page are
# checked here; there were no rules before.
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 8}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "ar"
TIME_ZONE = "Africa/Cairo"
USE_I18N = True
USE_TZ = True
# TEST-002: keeps a test run on one Cairo calendar day even if it crosses midnight.
TEST_RUNNER = "hesba_testing.runner.HesbaTestRunner"
STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / config("STATIC_ROOT", default="staticfiles")
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# OPS-001: hashed, compressed static files once DEBUG is off (run collectstatic
# on deploy). Development and the test suite keep the plain storage.
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
        if DEBUG
        else "whitenoise.storage.CompressedManifestStaticFilesStorage"
    },
}

# OPS-001: nightly backups (manage.py backup_data) land here; keep the last N.
BACKUP_DIR = Path(config("BACKUP_DIR", default=str(BASE_DIR / "backups")))
BACKUP_KEEP = config("BACKUP_KEEP", default=14, cast=int)
# POS-003: an offline sale older than this is refused at sync (enter it by hand).
POS_OFFLINE_MAX_DAYS = config("POS_OFFLINE_MAX_DAYS", default=7, cast=int)

# S1 (HG-072): attachments are stored in the database. The size cap is per file; the content-type list can only
# narrow what the code can verify by magic bytes (jpeg, png, webp, pdf), never widen it. SVG and HTML never pass.
ATTACHMENTS_MAX_BYTES = config("ATTACHMENTS_MAX_BYTES", default=5 * 1024 * 1024, cast=int)
ATTACHMENTS_SIGNATURE_MAX_BYTES = config("ATTACHMENTS_SIGNATURE_MAX_BYTES", default=512 * 1024, cast=int)
ATTACHMENTS_MAX_PER_OWNER = config("ATTACHMENTS_MAX_PER_OWNER", default=20, cast=int)
ATTACHMENTS_MAX_BYTES_PER_OWNER = config("ATTACHMENTS_MAX_BYTES_PER_OWNER", default=25 * 1024 * 1024, cast=int)
# All attachments together may take at most this share of DATABASE_SIZE_LIMIT_MB (0 turns the guard off).
ATTACHMENTS_GLOBAL_SHARE = config("ATTACHMENTS_GLOBAL_SHARE", default=0.2, cast=float)
ATTACHMENTS_ALLOWED_TYPES = config("ATTACHMENTS_ALLOWED_TYPES", default="image/jpeg,image/png,image/webp,application/pdf", cast=Csv())
# USAGE-002: the client's database plan limit (Supabase free plan: 500 MB).
DATABASE_SIZE_LIMIT_MB = config("DATABASE_SIZE_LIMIT_MB", default=500, cast=int)
# BACKUP-003: the nightly encrypted backup goes to the client's own Google Drive.
# The OAuth client belongs to the Hesba app (Google Cloud console, "Web application",
# publishing status "In production", scope drive.file only); see docs/BACKUP_DRIVE_SETUP.md.
GOOGLE_OAUTH_CLIENT_ID = config("GOOGLE_OAUTH_CLIENT_ID", default="")
GOOGLE_OAUTH_CLIENT_SECRET = config("GOOGLE_OAUTH_CLIENT_SECRET", default="")
BACKUP_DRIVE_KEEP = config("BACKUP_DRIVE_KEEP", default=30, cast=int)
# Secret for /ops/nightly/, called once a day by an external scheduler on hosts without cron.
# Empty disables the endpoint.
NIGHTLY_TOKEN = config("NIGHTLY_TOKEN", default="")
CHANGE_REQUESTS_TOKEN = config("CHANGE_REQUESTS_TOKEN", default="")  # HG-156: single installs only; the customer server uses TENANT_<SLUG>_CHANGE_REQUESTS_TOKEN
# HG-160: the team's desk on CLIENT_PORTAL_HOST (change_requests/desk_api.py). Set once for the server; a new client needs nothing.
CHANGE_DESK_WORKER_TOKEN = config("CHANGE_DESK_WORKER_TOKEN", default="")  # takes tickets, writes drafts
CHANGE_DESK_REVIEWER_TOKEN = config("CHANGE_DESK_REVIEWER_TOKEN", default="")  # reads drafts; decides nothing without a signature
CHANGE_DESK_KEYS = config("CHANGE_DESK_KEYS", default="")  # JSON of PUBLIC keys (change_requests/desk_sign.py)
CHANGE_DESK_POLICY = config("CHANGE_DESK_POLICY", default="")  # signed, tiered or reviewed; empty = nothing is published
CHANGE_DESK_WAKE_URL = config("CHANGE_DESK_WAKE_URL", default="")  # optional: the scheduler, told when a request arrives
CHANGE_DESK_WAKE_TOKEN = config("CHANGE_DESK_WAKE_TOKEN", default="")
CHANGE_DESK_WAKE_HEADERS = config("CHANGE_DESK_WAKE_HEADERS", default="")  # JSON
RUNNING_RELEASE = config("RENDER_GIT_COMMIT", default="").strip().lower()  # Render sets it: the commit this process runs

# DIGEST-002: the daily follow-up email. Any SMTP provider works (Gmail with an
# app password, Brevo, Resend, Zoho...). Empty EMAIL_HOST means "not set up":
# the settings screen says so and nothing is sent.
EMAIL_HOST = config("EMAIL_HOST", default="")
EMAIL_PORT = config("EMAIL_PORT", default=587, cast=int)
EMAIL_HOST_USER = config("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = config("EMAIL_HOST_PASSWORD", default="")
EMAIL_USE_TLS = config("EMAIL_USE_TLS", default=True, cast=bool)
EMAIL_USE_SSL = config("EMAIL_USE_SSL", default=False, cast=bool)
EMAIL_TIMEOUT = 20
DEFAULT_FROM_EMAIL = config("DEFAULT_FROM_EMAIL", default=EMAIL_HOST_USER or "hesba@localhost")
# The address the app is reached at, for links inside emails (e.g. https://shop.onrender.com).
PUBLIC_BASE_URL = config("PUBLIC_BASE_URL", default="").rstrip("/")
# ACCOUNT-RECOVERY: how long a password-reset link in the recovery email keeps working (Django's default is 3 days).
PASSWORD_RESET_TIMEOUT = config("PASSWORD_RESET_TIMEOUT", default=3 * 3600, cast=int)
# ACCOUNT-RECOVERY: a WhatsApp/phone number (digits, international form, e.g. 2010xxxxxxxx) shown on the recovery page
# when outgoing email is not set up. Empty shows no contact link. Server-wide, so on the customer server it is
# support's own number, never one client's.
SUPPORT_CONTACT_WHATSAPP = config("SUPPORT_CONTACT_WHATSAPP", default="")
# S8: the most campaign messages that reach the outbox in one day (placeholder default; the rest waits for the next days).
MESSAGING_CAMPAIGN_DAILY_CAP = config("MESSAGING_CAMPAIGN_DAILY_CAP", default=50, cast=int)

# S4 (HG-070): the online payment gateway. Keys live in the server's environment only, never in the database or the
# repository. A real Paymob call needs PAYMOB_LIVE=True *and* all four keys; with a key missing nothing is connected.
# PAYMENT_GATEWAY_MOCK uses Paymob's own code with in-process answers (no network, no money) for development.
PAYMOB_LIVE = config("PAYMOB_LIVE", default=False, cast=bool)
PAYMOB_API_KEY = config("PAYMOB_API_KEY", default="")
PAYMOB_HMAC_SECRET = config("PAYMOB_HMAC_SECRET", default="")
PAYMOB_INTEGRATION_ID = config("PAYMOB_INTEGRATION_ID", default="")
PAYMOB_IFRAME_ID = config("PAYMOB_IFRAME_ID", default="")
PAYMENT_GATEWAY_MOCK = config("PAYMENT_GATEWAY_MOCK", default=False, cast=bool)
PAYMENT_LINK_HOURS = config("PAYMENT_LINK_HOURS", default=72, cast=int)

# A0 (HG-078): the AI provider layer. AI_MODE is mock, live or off. Left empty it is mock while DEBUG is on and off
# (nothing connected, every call refused) once DEBUG is off; an explicit mock with DEBUG off refuses to start
# (ai.E001), and live without the key refuses too (ai.E002). Keys live in the server's environment only, never in the
# database or the repository. The voice is Ahmed's choice: the default below is a placeholder that live refuses.
# A showcase (DEMO_MODE) is the one exception: there an empty AI_MODE is mock even with DEBUG off, and every mock answer
# is labelled as a sample (HG-078 deviation 7). Live on a sandboxed showcase is still refused (ai.E006).
AI_MODE = config("AI_MODE", default="").strip().lower()
ELEVENLABS_API_KEY = config("ELEVENLABS_API_KEY", default="")
ELEVENLABS_VOICE_ID = config("ELEVENLABS_VOICE_ID", default="hesba-placeholder-voice")
ELEVENLABS_MODEL_ID = config("ELEVENLABS_MODEL_ID", default="eleven_multilingual_v2")
# The daily AI call cap is a setting each company can change (SystemSetting ai_daily_call_cap); this caps it from above.
AI_DAILY_CALL_CAP_MAX = config("AI_DAILY_CALL_CAP_MAX", default=500, cast=int)
# A2 (HG-080): «اسأل حسبة» routes each question with Anthropic's model (the official SDK, built in live mode only).
# Live without ANTHROPIC_API_KEY connects nothing for it. The model stays the default unless Ahmed decides otherwise.
ANTHROPIC_API_KEY = config("ANTHROPIC_API_KEY", default="")
ANTHROPIC_MODEL = config("ANTHROPIC_MODEL", default="claude-opus-5-5").strip()
# The most questions one person may ask in a Cairo day, inside the company's daily cap.
AI_ASK_USER_DAILY_CAP = config("AI_ASK_USER_DAILY_CAP", default=20, cast=int)
# A3 (HG-081): the most invoice photos one person may have read in a Cairo day, inside the company's daily cap. The
# reader uses the same ANTHROPIC_API_KEY and ANTHROPIC_MODEL as «اسأل حسبة»; no other setting is needed.
AI_INVOICE_PHOTO_USER_DAILY_CAP = config("AI_INVOICE_PHOTO_USER_DAILY_CAP", default=10, cast=int)

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    # The level sits on the handler: records propagated up from "django.*"
    # skip the root logger's own level check.
    "handlers": {"console": {"class": "logging.StreamHandler", "level": config("LOG_LEVEL", default="ERROR" if DEBUG else "WARNING")}},
    "root": {"handlers": ["console"], "level": "DEBUG"},
}
# R2: demo feedback notes are logged as a backup copy (Render -> Logs); they
# must reach the console whatever LOG_LEVEL the rest of the app uses.
LOGGING["handlers"]["feedback_console"] = {"class": "logging.StreamHandler", "level": "INFO"}
LOGGING["loggers"] = {"hesba.feedback": {"handlers": ["feedback_console"], "level": "INFO", "propagate": False}}


LOGIN_URL = "/login/"

# ADMIN-001: Django Admin is a developer tool. It is open to superusers only
# (see config/urls.py), and its address can be moved off the default.
ADMIN_URL = config("ADMIN_URL", default="admin/")
if not ADMIN_URL.endswith("/"):
    ADMIN_URL += "/"
# /start/ decides between setup and the dashboard. Pointing straight at either
# one is what used to trap a finished installation on its own first-run screen.
LOGIN_REDIRECT_URL = "/start/"
LOGOUT_REDIRECT_URL = "/login/"
# A stale token (usually a tab rendered before the last login) gets a readable
# Arabic/English page instead of Django's raw 403.
CSRF_FAILURE_VIEW = "accounts.views.csrf_failure"


CSRF_TRUSTED_ORIGINS = config(
    "CSRF_TRUSTED_ORIGINS",
    default="https://*.app.github.dev,https://localhost:8000,http://localhost:8000,https://localhost:8010,http://localhost:8010",
    cast=Csv(),
)
if RENDER_EXTERNAL_HOSTNAME and f"https://{RENDER_EXTERNAL_HOSTNAME}" not in CSRF_TRUSTED_ORIGINS:
    CSRF_TRUSTED_ORIGINS.append(f"https://{RENDER_EXTERNAL_HOSTNAME}")

# DEMO-001: a throw-away showcase install. The start script fills an empty
# database with sample business and the login page shows the demo logins.
# Never set this on a client's database.
DEMO_MODE = config("DEMO_MODE", default=False, cast=bool)
DEMO_PASSWORD = config("DEMO_PASSWORD", default="Demo-pass-1")
# DEMO-SANDBOX: each visitor of a showcase gets a private copy of the demo
# database (SQLite only), so testers never see or reset each other's work.
DEMO_SANDBOXES = config("DEMO_SANDBOXES", default=False, cast=bool)
DEMO_SANDBOX_DIR = config("DEMO_SANDBOX_DIR", default="")
DEMO_SANDBOX_TTL_DAYS = config("DEMO_SANDBOX_TTL_DAYS", default=10, cast=int)
DEMO_SANDBOX_MAX = config("DEMO_SANDBOX_MAX", default=200, cast=int)
# DEMO-TRIAL: one trial per visitor, this many days from their first copy (0: no limit). After it the copy is
# removed and every page shows «التجربة خلصت» with DEMO_CONTACT_WHATSAPP (digits with the country code, e.g. 2010...).
DEMO_TRIAL_DAYS = config("DEMO_TRIAL_DAYS", default=7, cast=int)
DEMO_CONTACT_WHATSAPP = config("DEMO_CONTACT_WHATSAPP", default="")
# CLIENT-TENANCY: the customer server (docs/CUSTOMER_SERVER.md): one server, one PostgreSQL database per client,
# picked per request by host name. Off by default; the demo and a single client's install never set it.
CLIENT_TENANCY = config("CLIENT_TENANCY", default=False, cast=bool)
CLIENT_TENANTS = config("CLIENT_TENANTS", default="")  # JSON; each client's TENANT_<SLUG>_DB_PASSWORD and TENANT_<SLUG>_SECRET_KEY
if CLIENT_TENANCY:
    from config.client_tenancy import tenant_hosts, validate_startup

    validate_startup(DATABASES, DEMO_SANDBOXES, CLIENT_TENANTS, global_secret_key=SECRET_KEY)
    # A client's connection must never be reused for another client's request.
    DATABASES["default"]["CONN_MAX_AGE"] = 0
    # Django's host check (CommonMiddleware) runs after the tenant is picked, so tenant hosts must be allowed.
    ALLOWED_HOSTS += [host for host in tenant_hosts(CLIENT_TENANTS) if host not in ALLOWED_HOSTS]
# CLIENT-PORTAL: the bare shared domain (e.g. hesba.nuzmtech.com) asks for the company code and sends the visitor to their
# own client's address. Optional; only read on the customer server. Must be a plain host that no client uses.
CLIENT_PORTAL_HOST = config("CLIENT_PORTAL_HOST", default="")
if CLIENT_TENANCY and CLIENT_PORTAL_HOST:
    from config.client_portal import check_portal_host
    from config.client_tenancy import _HOST

    CLIENT_PORTAL_HOST = check_portal_host(CLIENT_PORTAL_HOST, tenant_hosts(CLIENT_TENANTS), _HOST)
    if CLIENT_PORTAL_HOST not in ALLOWED_HOSTS:
        ALLOWED_HOSTS.append(CLIENT_PORTAL_HOST)
# Cache keys carry the current client's slug (unchanged when there is none); the default LocMem cache, as before.
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "KEY_FUNCTION": "config.client_tenancy.tenant_cache_key",
    }
}

# DEMO-FEEDBACK: the inbox of testers' notes opens only with this key.
FEEDBACK_VIEW_TOKEN = config("FEEDBACK_VIEW_TOKEN", default="")
FEEDBACK_NOTIFY_EMAIL = config("FEEDBACK_NOTIFY_EMAIL", default="")

# Secure defaults activate automatically in production and remain independently
# configurable for platforms that terminate TLS at a trusted reverse proxy.
SECURE_SSL_REDIRECT = config("SECURE_SSL_REDIRECT", default=not DEBUG, cast=bool)
SESSION_COOKIE_SECURE = config("SESSION_COOKIE_SECURE", default=not DEBUG, cast=bool)
# SEC-001: a session left idle for SESSION_IDLE_HOURS signs out; every request
# pushes the expiry forward, so an active cashier is never thrown out mid-shift.
SESSION_COOKIE_AGE = config("SESSION_IDLE_HOURS", default=10, cast=int) * 3600
SESSION_SAVE_EVERY_REQUEST = True
LOGIN_MAX_FAILURES = config("LOGIN_MAX_FAILURES", default=5, cast=int)
LOGIN_MAX_FAILURES_PER_IP = config("LOGIN_MAX_FAILURES_PER_IP", default=20, cast=int)
LOGIN_LOCK_MINUTES = config("LOGIN_LOCK_MINUTES", default=15, cast=int)
# SEC-002: how long, in seconds, the password step waits for the authenticator code.
TWO_FACTOR_PENDING_SECONDS = config("TWO_FACTOR_PENDING_SECONDS", default=200, cast=int)
TWO_FACTOR_ISSUER = "Hesba"
# SHARE-001: how long a shared document link keeps working.
SHARE_LINK_DAYS = config("SHARE_LINK_DAYS", default=60, cast=int)
# M6 (HG-085): how long a lab patient's result link keeps working (health data: kept short).
MEDICAL_LINK_DAYS = config("MEDICAL_LINK_DAYS", default=7, cast=int)
# E3 (HG-101): how long a guardian portal link keeps working (a revoked one stops at once).
EDU_PORTAL_DAYS = config("EDU_PORTAL_DAYS", default=30, cast=int)
CSRF_COOKIE_SECURE = config("CSRF_COOKIE_SECURE", default=not DEBUG, cast=bool)
SECURE_HSTS_SECONDS = config(
    "SECURE_HSTS_SECONDS", default=0 if DEBUG else 31536000, cast=int
)
SECURE_HSTS_INCLUDE_SUBDOMAINS = config(
    "SECURE_HSTS_INCLUDE_SUBDOMAINS", default=not DEBUG, cast=bool
)
SECURE_HSTS_PRELOAD = config("SECURE_HSTS_PRELOAD", default=False, cast=bool)
# SEC-003: behind a trusted proxy (Render) the visitor's address comes from the proxy's headers (config/client_ip.py).
BEHIND_TRUSTED_PROXY = config("TRUST_PROXY_SSL_HEADER", default=False, cast=bool)
if BEHIND_TRUSTED_PROXY:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
