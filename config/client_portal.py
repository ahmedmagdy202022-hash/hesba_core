"""CLIENT-PORTAL: the customer server's front door at one shared address (docs/CUSTOMER_SERVER.md).

Every client has its own address under one wildcard domain (``c2.hesba.nuzmtech.com``). The bare domain itself
(``CLIENT_PORTAL_HOST``, e.g. ``hesba.nuzmtech.com``) belongs to no client: it shows one box, «كود الشركة», and sends
the visitor to their own client's sign-in page. Nothing else.

It never opens a database. The page is a template with no request context (so no context processor, session or
user lookup runs); the code is matched against the tenant registry the middleware already holds in memory. It
does not sign anyone in, keeps no cookie and shows no client's name: a client's address is already public, so
the code reveals nothing that the address does not.

What the visitor may type, matched case-insensitively, spaces dropped and Arabic-Indic digits read as Latin:
* the client's slug (``c002``), which is also its client code (``C002``);
* the first label of the client's address under the portal domain (``c2`` for ``c2.hesba.nuzmtech.com``),
  or that whole address.
"""

from django.core.exceptions import ImproperlyConfigured
from django.http import HttpResponse, HttpResponseNotFound, HttpResponseRedirect
from django.template.loader import render_to_string

TEMPLATE = "portal/company_code.html"
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
MAX_CODE = 253  # the longest host name


def check_portal_host(portal_host, tenant_hosts, host_pattern):
    """settings.py: the portal address must be a plain host name that no client uses. Returns it lower-cased."""

    host = (portal_host or "").strip().lower()
    if not host:
        return ""
    if not host_pattern.fullmatch(host):
        raise ImproperlyConfigured(f"CLIENT_PORTAL_HOST {host!r} is not a plain host name (no port, scheme or wildcard).")
    if host in tenant_hosts:
        raise ImproperlyConfigured(f"CLIENT_PORTAL_HOST {host!r} is also a client's address; the portal must be its own host.")
    return host


def normalise(code):
    code = "".join((code or "").split()).translate(_DIGITS).lower().rstrip(".")
    return code[:MAX_CODE]


def home_host(tenant, portal_host):
    """The client's address under the portal domain, else its first address."""

    suffix = "." + portal_host
    return next((host for host in tenant.hosts if host.endswith(suffix)), tenant.hosts[0])


def find_tenant(code, tenants, portal_host):
    code = normalise(code)
    if not code:
        return None
    if code in tenants:
        return tenants[code]
    suffix = "." + portal_host
    for tenant in tenants.values():
        for host in tenant.hosts:
            if not host.endswith(suffix):
                continue
            if code == host or code == host[: -len(suffix)]:
                return tenant
    return None


def _page(context, status=200):
    response = HttpResponse(render_to_string(TEMPLATE, context), status=status)
    response["Cache-Control"] = "no-store"
    response["X-Frame-Options"] = "DENY"
    return response


def respond(request, tenants, portal_host):
    """The whole portal. Only ``/`` answers; ``/login/`` and ``/accounts/login/`` lead back to it."""

    lang = "en" if request.GET.get("lang") == "en" else "ar"
    if request.path in ("/login/", "/accounts/login/"):
        return HttpResponseRedirect("/" + ("?lang=en" if lang == "en" else ""))
    if request.path != "/":
        return HttpResponseNotFound("Not found", content_type="text/plain")
    if request.method not in ("GET", "HEAD"):
        response = HttpResponse("Method not allowed", status=405, content_type="text/plain")
        response["Allow"] = "GET, HEAD"
        return response
    typed = request.GET.get("code")
    context = {"lang": lang, "code": (typed or "")[:64], "not_found": False}
    if typed is None:
        return _page(context)
    tenant = find_tenant(typed, tenants, portal_host)
    if tenant is None:
        context["not_found"] = True
        return _page(context)
    scheme = "https" if request.is_secure() else "http"
    target = f"{scheme}://{home_host(tenant, portal_host)}/login/"
    if lang == "en":
        target += "?lang=en"
    return HttpResponseRedirect(target)
