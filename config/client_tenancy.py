"""CLIENT-TENANCY: one server, one PostgreSQL database per client (docs/CUSTOMER_SERVER.md, step 1).

A client's real install is one server and one database. The customer server serves many clients from one
process: the request's host name picks the client, and ``ClientTenantMiddleware`` points this thread's
``connections["default"]`` at that client's database for the length of the request, exactly as the demo's
``config.demo_sandbox._use`` does. Nothing in the business code (posting, inventory, cashbox, ledgers,
reports) knows about it: every ``transaction.atomic()`` and ``select_for_update()`` that runs on ``default``
simply runs on the client's database.

Everything is behind ``CLIENT_TENANCY`` (default False). When it is off this module does nothing.

Settings
--------
CLIENT_TENANCY      bool, default False.
CLIENT_TENANTS      JSON: {"<slug>": {"hosts": ["shop.example.com"], "db": "t_<slug>", "user": "t_<slug>"}}
TENANT_<SLUG>_DB_PASSWORD   one environment variable per client (never in the code or the JSON).
TENANT_<SLUG>_SECRET_KEY    the client's own Django SECRET_KEY (>= 50 characters, different from SECRET_KEY and from every
                            other client's). Required.
TENANT_<SLUG>_SECRET_KEY_FALLBACKS   optional, comma separated: that client's previous keys while rotating.

ALLOWED_HOSTS must include every tenant host (settings.py adds them when CLIENT_TENANCY is on, so Django's
own host check, which runs later in CommonMiddleware, accepts them).

How a request is handled
------------------------
* ``CLIENT_PORTAL_HOST`` (optional): the shared front door, «كود الشركة» (config/client_portal.py). No database.
  Its ``/ops/requests/`` is the team's desk (change_requests/desk_api.py): token only, one client's database at a time.
* Host not in the registry: a plain 404, no database connection is opened. ``/healthz/`` alone answers
  without a client, with a static OK that touches no database (the real health view reads the database).
* Host in the registry: the default connection is closed and re-pointed at the client's NAME/USER/PASSWORD,
  then the database's marker is checked before anything else runs: ``current_database()`` and
  ``current_user`` must be ``t_<slug>`` and the database comment (``COMMENT ON DATABASE``) must be
  ``hesba-tenant:<slug>``. Anything else closes the connection, is logged, and answers 503, so a wrong
  setting can never open another client's data.
* In every case the connection is closed and the original settings are restored afterwards.

Per-client SECRET_KEY
---------------------
For the length of a client's request (and of a management command run ``as_tenant``) ``settings.SECRET_KEY`` is the
client's own key and ``settings.SECRET_KEY_FALLBACKS`` is that client's own list (empty unless it set
``TENANT_<SLUG>_SECRET_KEY_FALLBACKS``), never the global key and never another client's. Both are put back in ``finally``.
So a signed cookie, a signed share link, a session auth hash or a password-reset token made for one client is worthless
at another, even if everything else about the two accounts were identical.

Why assigning the setting is enough: everything that signs or hashes reads ``settings.SECRET_KEY`` (or
``SECRET_KEY_FALLBACKS``) at the moment it is used, in Django 5.2 and in this project (``signing.get_cookie_signer``,
``Signer.__init__``, ``utils.crypto.salted_hmac``, ``PasswordResetTokenGenerator.secret`` / ``.secret_fallbacks`` as
properties, ``AbstractBaseUser.get_session_auth_hash``, the session backends and the messages cookie, which all go through
those). Nothing keeps a key or a Signer made at import time. ``django.conf.settings`` caches each value in its own
``__dict__``, so poking ``settings._wrapped`` directly would leave the cached global key in place; assigning through
``settings.SECRET_KEY = ...`` goes through ``LazySettings.__setattr__``, which drops the cached entry first.

THREADS ARE NOT SUPPORTED. The swap changes the process-wide settings object, exactly like the swap of the database
settings does (connections are thread-local, settings are not). The customer server runs gunicorn ``sync`` workers, one
request at a time per process, and must never be given ``--threads``/``gthread``. For local testing use
``runserver --nothreading``. ``build_registry`` cannot enforce this; docs/CUSTOMER_SERVER.md states it.
"""

import contextlib
import json
import logging
import re
import threading
from contextvars import ContextVar
from dataclasses import dataclass, field

from decouple import config
from django.conf import settings
from django.core.cache.backends.base import default_key_func
from django.core.exceptions import ImproperlyConfigured
from django.core.management.base import CommandError
from django.db import connections
from django.http import HttpResponse, HttpResponseNotFound, JsonResponse
from django.http.request import split_domain_port

logger = logging.getLogger(__name__)

SLUG = re.compile(r"^[a-z0-9_]{3,30}$")
_HOST = re.compile(r"^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$")
HEALTH_PATH = "/healthz/"
MARKER_PREFIX = "hesba-tenant:"
_FIELDS = {"hosts", "db", "user"}

MARKER_SQL = (
    "SELECT current_database(), current_user, shobj_description(d.oid, 'pg_database') "
    "FROM pg_database d WHERE d.datname = current_database()"
)

_current = ContextVar("hesba_client_tenant", default=None)


def current_tenant():
    """The slug of the client the current request belongs to, or None (tenancy off, or outside a request)."""

    return _current.get()


@dataclass(frozen=True)
class Tenant:
    slug: str
    hosts: tuple
    db: str
    user: str
    password: str = field(repr=False)
    secret_key: str = field(repr=False)
    secret_key_fallbacks: tuple = field(default=(), repr=False)

    @property
    def marker(self):
        return f"{MARKER_PREFIX}{self.slug}"


MIN_SECRET_KEY_LENGTH = 50


def password_variable(slug):
    return f"TENANT_{slug.upper()}_DB_PASSWORD"


def secret_key_variable(slug):
    return f"TENANT_{slug.upper()}_SECRET_KEY"


def secret_key_fallbacks_variable(slug):
    return f"TENANT_{slug.upper()}_SECRET_KEY_FALLBACKS"


def _no_duplicate_keys(pairs):
    seen = {}
    for key, value in pairs:
        if key in seen:
            raise ImproperlyConfigured(f"CLIENT_TENANTS names the client {key!r} twice.")
        seen[key] = value
    return seen


def _parse(raw):
    if isinstance(raw, dict):
        return raw
    if not str(raw or "").strip():
        raise ImproperlyConfigured("CLIENT_TENANCY is on but CLIENT_TENANTS is empty.")
    try:
        parsed = json.loads(raw, object_pairs_hook=_no_duplicate_keys)
    except json.JSONDecodeError as error:
        raise ImproperlyConfigured(f"CLIENT_TENANTS is not valid JSON: {error}") from None
    if not isinstance(parsed, dict):
        raise ImproperlyConfigured("CLIENT_TENANTS must be a JSON object keyed by client slug.")
    return parsed


def env_password(name):
    return config(name, default="")


def _secret_keys(slug, lookup, global_secret_key, owner_of_key):
    """The client's SECRET_KEY and its optional fallbacks, validated. Messages name variables, never values."""

    name = secret_key_variable(slug)
    key = lookup(name)
    if not key:
        raise ImproperlyConfigured(f"Set {name} for client {slug!r}.")
    fallbacks_name = secret_key_fallbacks_variable(slug)
    fallbacks = []
    for fallback in (part.strip() for part in (lookup(fallbacks_name) or "").split(",")):
        if fallback and fallback not in fallbacks:
            fallbacks.append(fallback)
    for variable, value in [(name, key)] + [(fallbacks_name, fallback) for fallback in fallbacks]:
        if len(value) < MIN_SECRET_KEY_LENGTH:
            raise ImproperlyConfigured(f"{variable} must be at least {MIN_SECRET_KEY_LENGTH} characters.")
        if value == global_secret_key:
            raise ImproperlyConfigured(f"{variable} must differ from the global SECRET_KEY.")
        owner = owner_of_key.setdefault(value, slug)
        if owner != slug:
            raise ImproperlyConfigured(f"{variable} must differ from the secret keys of client {owner!r}.")
    if key in fallbacks:
        raise ImproperlyConfigured(f"{fallbacks_name} must not repeat {name}.")
    return key, tuple(fallbacks)


def build_registry(raw, lookup=env_password, global_secret_key=None):
    """Validate ``raw`` (the JSON text or the parsed dict) and return {slug: Tenant}.

    ``lookup(name)`` returns an environment variable's value ("" when unset). ``global_secret_key`` is the server's own
    SECRET_KEY, which no client may share (default: ``settings.SECRET_KEY``, so only pass it while settings are still
    being built). Any violation raises ImproperlyConfigured."""

    if global_secret_key is None:
        global_secret_key = settings.SECRET_KEY
    tenants, owner_of_host, owner_of_key = {}, {}, {}
    entries = _parse(raw)
    if not entries:
        raise ImproperlyConfigured("CLIENT_TENANCY is on but CLIENT_TENANTS names no client.")
    for slug, entry in entries.items():
        if not isinstance(slug, str) or not SLUG.fullmatch(slug):
            raise ImproperlyConfigured(f"Client slug {slug!r} must match {SLUG.pattern}.")
        if not isinstance(entry, dict) or set(entry) != _FIELDS:
            raise ImproperlyConfigured(f"Client {slug!r} must have exactly the keys hosts, db and user.")
        expected = f"t_{slug}"
        if entry["db"] != expected or entry["user"] != expected:
            raise ImproperlyConfigured(f"Client {slug!r}: db and user must both be {expected!r}.")
        raw_hosts = entry["hosts"]
        if not isinstance(raw_hosts, list) or not raw_hosts or not all(isinstance(h, str) for h in raw_hosts):
            raise ImproperlyConfigured(f"Client {slug!r} needs a non-empty list of hosts.")
        hosts = []
        for host in raw_hosts:
            host = host.strip().lower()
            if not _HOST.fullmatch(host):
                raise ImproperlyConfigured(f"Client {slug!r}: {host!r} is not a plain host name (no port, scheme or wildcard).")
            if owner_of_host.setdefault(host, slug) != slug:
                raise ImproperlyConfigured(f"Host {host!r} belongs to both {owner_of_host[host]!r} and {slug!r}.")
            if host not in hosts:
                hosts.append(host)
        password = lookup(password_variable(slug))
        if not password:
            raise ImproperlyConfigured(f"Set {password_variable(slug)} for client {slug!r}.")
        secret_key, fallbacks = _secret_keys(slug, lookup, global_secret_key, owner_of_key)
        tenants[slug] = Tenant(slug, tuple(hosts), expected, expected, password, secret_key, fallbacks)
    return tenants


def validate_startup(databases, demo_sandboxes, raw_tenants, lookup=env_password, global_secret_key=None):
    """Everything settings.py checks when CLIENT_TENANCY is on. Returns the registry.

    settings.py passes its own SECRET_KEY as ``global_secret_key`` (django.conf.settings is not ready yet there)."""

    if databases["default"]["ENGINE"].endswith("sqlite3"):
        raise ImproperlyConfigured("CLIENT_TENANCY needs PostgreSQL; it cannot run on SQLite.")
    if demo_sandboxes:
        raise ImproperlyConfigured("CLIENT_TENANCY and DEMO_SANDBOXES cannot be on together.")
    return build_registry(raw_tenants, lookup, global_secret_key)


def tenant_hosts(raw_tenants):
    """Every tenant host (lower-cased), for ALLOWED_HOSTS. Validation is build_registry's job."""

    hosts = []
    for entry in _parse(raw_tenants).values():
        if isinstance(entry, dict) and isinstance(entry.get("hosts"), list):
            hosts += [h.strip().lower() for h in entry["hosts"] if isinstance(h, str)]
    return hosts


def tenant_cache_key(key, key_prefix, version):
    """CACHES KEY_FUNCTION: Django's default key, prefixed with the client's slug while serving one."""

    base = default_key_func(key, key_prefix, version)
    slug = current_tenant()
    return f"{slug}:{base}" if slug else base


def request_host(request):
    """The request's host without port, lower-cased, or "" (never raises DisallowedHost)."""

    if settings.USE_X_FORWARDED_HOST and "HTTP_X_FORWARDED_HOST" in request.META:
        raw = request.META["HTTP_X_FORWARDED_HOST"]
    elif "HTTP_HOST" in request.META:
        raw = request.META["HTTP_HOST"]
    else:
        raw = request.META.get("SERVER_NAME", "")
    domain, _port = split_domain_port(raw)
    return domain.rstrip(".").lower()


def _forget_per_database_caches():
    """Django keeps some per-database caches keyed by the alias, which is always ``default`` here. ContentType ids
    can differ between clients (a client provisioned later, or migrated in another order), so its cache is emptied
    on every switch: one client's ids must never be used to read or check another client's permissions."""

    from django.contrib.contenttypes.models import ContentType

    ContentType.objects.clear_cache()


@contextlib.contextmanager
def tenant_secret_key(tenant):
    """For the length of the block, ``settings.SECRET_KEY`` / ``SECRET_KEY_FALLBACKS`` are the tenant's (see the module
    docstring: why this works, and why threads are unsupported). Always restores both, even on an exception.

    Assigned through ``django.conf.settings`` (not ``settings._wrapped``) so LazySettings drops its cached copy of the
    old value; the originals are read back through the same public path."""

    original_key, original_fallbacks = settings.SECRET_KEY, settings.SECRET_KEY_FALLBACKS
    try:
        settings.SECRET_KEY = tenant.secret_key
        settings.SECRET_KEY_FALLBACKS = list(tenant.secret_key_fallbacks)
        yield
    finally:
        settings.SECRET_KEY = original_key
        settings.SECRET_KEY_FALLBACKS = original_fallbacks


class MarkerMismatch(Exception):
    """The database reached is not the one the registry promised."""


_SWAP_LOCK = threading.Lock()


class ClientTenantMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response
        self.tenants = {}
        self.by_host = {}
        if getattr(settings, "CLIENT_TENANCY", False):
            self.tenants = build_registry(settings.CLIENT_TENANTS, global_secret_key=settings.SECRET_KEY)
            self.by_host = {host: tenant for tenant in self.tenants.values() for host in tenant.hosts}
        # CLIENT-PORTAL: the shared front door (config/client_portal.py); settings.py has already checked it.
        self.portal_host = (getattr(settings, "CLIENT_PORTAL_HOST", "") or "").strip().lower() if self.tenants else ""

    def __call__(self, request):
        if not self.tenants:
            return self.get_response(request)
        tenant = self.by_host.get(request_host(request))
        if tenant is None:
            if request.path == HEALTH_PATH:
                # No client, so nothing of theirs to read: answer without touching any database.
                response = JsonResponse({"status": "ok"})
                response["Cache-Control"] = "no-store"
                return response
            if self.portal_host and request_host(request) == self.portal_host:
                if request.path.startswith("/ops/requests/"):  # HG-160: the team's desk for «طلب تعديل», every client's requests
                    from change_requests.desk_api import respond as desk

                    return desk(request, self.tenants)
                from config.client_portal import respond  # no database: the registry is in memory

                return respond(request, self.tenants, self.portal_host)
            return HttpResponseNotFound("Not found", content_type="text/plain")
        # SEC-004: settings.SECRET_KEY is process-wide, so two requests of different clients must never overlap in
        # one process. Sync workers already serve one request at a time (free to take); if threads are ever turned on
        # by mistake, requests wait their turn here instead of signing one client's cookies with another's key.
        with _SWAP_LOCK:
            return self._serve(request, tenant)

    def _serve(self, request, tenant):
        connection = connections["default"]
        original = connection.settings_dict
        token = _current.set(tenant.slug)
        try:
            connection.close()
            connection.settings_dict = {
                **original, "NAME": tenant.db, "USER": tenant.user, "PASSWORD": tenant.password,
            }
            _forget_per_database_caches()
            try:
                self._verify(connection, tenant)
            except Exception:
                logger.exception("Client database check failed for tenant %r", tenant.slug)
                return HttpResponse("Service unavailable", status=503, content_type="text/plain")
            with tenant_secret_key(tenant):
                return self.get_response(request)
        finally:
            try:
                connection.close()  # still pointed at the client's database, so a client's connection is never kept
            finally:
                connection.settings_dict = original
                _current.reset(token)
                _forget_per_database_caches()

    @staticmethod
    def _verify(connection, tenant):
        with connection.cursor() as cursor:
            cursor.execute(MARKER_SQL)
            row = cursor.fetchone()
        expected = (tenant.db, tenant.user, tenant.marker)
        if row is None or tuple(row) != expected:
            raise MarkerMismatch(f"expected {expected!r}, got {row!r}")


# -- management commands (provision_tenant, migrate_tenants, backup_tenants, ...) ---------------------------------


@contextlib.contextmanager
def as_tenant(tenant):
    """Point ``connections["default"]`` at the tenant's database and user, exactly as the middleware does.

    The connection is closed before and after (so neither side ever reuses the other's session) and the original
    settings, the SECRET_KEY and the current-tenant marker are always restored."""

    connection = connections["default"]
    original = connection.settings_dict
    token = _current.set(tenant.slug)
    try:
        connection.close()
        connection.settings_dict = {**original, "NAME": tenant.db, "USER": tenant.user, "PASSWORD": tenant.password}
        _forget_per_database_caches()
        with tenant_secret_key(tenant):
            yield connection
    finally:
        try:
            connection.close()
        finally:
            connection.settings_dict = original
            _current.reset(token)
            _forget_per_database_caches()


def command_registry():
    """The registry for a management command, or a CommandError that says why there is none."""

    if not getattr(settings, "CLIENT_TENANCY", False):
        raise CommandError("CLIENT_TENANCY is off; there is no customer-server registry to work from.")
    try:
        return build_registry(settings.CLIENT_TENANTS, global_secret_key=settings.SECRET_KEY)
    except ImproperlyConfigured as error:
        raise CommandError(f"CLIENT_TENANTS is invalid: {error}") from None


def select_tenants(registry, slug=None):
    """The tenants to work on, sorted by slug: all of them, or just ``slug`` (CommandError if unknown)."""

    if slug is None:
        return [registry[name] for name in sorted(registry)]
    if slug not in registry:
        raise CommandError(f"Unknown client {slug!r}; known clients: {', '.join(sorted(registry))}.")
    return [registry[slug]]


def _describe_failure(error):
    """The error's class and SQLSTATE only: a connection error's text names the server, port and user."""

    # Django wraps the driver's error and keeps it as __cause__; the SQLSTATE is on the driver's.
    state = getattr(error, "sqlstate", None) or getattr(error.__cause__, "sqlstate", None)
    return f"{type(error).__name__}, SQLSTATE {state}" if state else type(error).__name__


def run_for_each_tenant(tenants, work, stdout):
    """Run ``work(tenant)`` once per tenant, each as that client (``as_tenant``), after the marker check.

    One client failing never stops the others. Prints ``OK <slug>`` or ``FAILED <slug> (<error class>)``: never a
    password, a host or an error message. Returns the slugs that failed."""

    failed = []
    for tenant in tenants:
        try:
            with as_tenant(tenant) as connection:
                # Never act on a database that is not the one the registry promised (same check as every request).
                ClientTenantMiddleware._verify(connection, tenant)
                work(tenant)
        except Exception as error:  # noqa: BLE001 - reported per client; the loop must go on
            logger.exception("Work for tenant %r failed", tenant.slug)
            failed.append(tenant.slug)
            stdout.write(f"FAILED {tenant.slug} ({_describe_failure(error)})\n")
        else:
            stdout.write(f"OK {tenant.slug}\n")
    return failed
