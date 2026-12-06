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

ALLOWED_HOSTS must include every tenant host (settings.py adds them when CLIENT_TENANCY is on, so Django's
own host check, which runs later in CommonMiddleware, accepts them).

How a request is handled
------------------------
* Host not in the registry: a plain 404, no database connection is opened. ``/healthz/`` alone answers
  without a client, with a static OK that touches no database (the real health view reads the database).
* Host in the registry: the default connection is closed and re-pointed at the client's NAME/USER/PASSWORD,
  then the database's marker is checked before anything else runs: ``current_database()`` and
  ``current_user`` must be ``t_<slug>`` and the database comment (``COMMENT ON DATABASE``) must be
  ``hesba-tenant:<slug>``. Anything else closes the connection, is logged, and answers 503, so a wrong
  setting can never open another client's data.
* In every case the connection is closed and the original settings are restored afterwards.
"""

import contextlib
import json
import logging
import re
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

    @property
    def marker(self):
        return f"{MARKER_PREFIX}{self.slug}"


def password_variable(slug):
    return f"TENANT_{slug.upper()}_DB_PASSWORD"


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


def build_registry(raw, lookup=env_password):
    """Validate ``raw`` (the JSON text or the parsed dict) and return {slug: Tenant}.

    ``lookup(name)`` returns an environment variable's value ("" when unset).
    Any violation raises ImproperlyConfigured."""

    tenants, owner_of_host = {}, {}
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
        tenants[slug] = Tenant(slug, tuple(hosts), expected, expected, password)
    return tenants


def validate_startup(databases, demo_sandboxes, raw_tenants, lookup=env_password):
    """Everything settings.py checks when CLIENT_TENANCY is on. Returns the registry."""

    if databases["default"]["ENGINE"].endswith("sqlite3"):
        raise ImproperlyConfigured("CLIENT_TENANCY needs PostgreSQL; it cannot run on SQLite.")
    if demo_sandboxes:
        raise ImproperlyConfigured("CLIENT_TENANCY and DEMO_SANDBOXES cannot be on together.")
    return build_registry(raw_tenants, lookup)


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


class MarkerMismatch(Exception):
    """The database reached is not the one the registry promised."""


class ClientTenantMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response
        self.tenants = {}
        self.by_host = {}
        if getattr(settings, "CLIENT_TENANCY", False):
            self.tenants = build_registry(settings.CLIENT_TENANTS)
            self.by_host = {host: tenant for tenant in self.tenants.values() for host in tenant.hosts}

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
            return HttpResponseNotFound("Not found", content_type="text/plain")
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
    settings and the current-tenant marker are always restored."""

    connection = connections["default"]
    original = connection.settings_dict
    token = _current.set(tenant.slug)
    try:
        connection.close()
        connection.settings_dict = {**original, "NAME": tenant.db, "USER": tenant.user, "PASSWORD": tenant.password}
        _forget_per_database_caches()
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
        return build_registry(settings.CLIENT_TENANTS)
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
