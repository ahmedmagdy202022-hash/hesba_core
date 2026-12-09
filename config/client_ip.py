"""SEC-003: the visitor's own address, for the sign-in lock and the public pages' rate limits.

Behind Render every request reaches Django from Render's proxy: ``REMOTE_ADDR`` is one of a few internal 10.x addresses
shared by every visitor (seen in the customer server's access log, 9 Dec 2026). Counting by it meant twenty wrong
passwords from anyone locked the sign-in for everyone behind the same proxy, and a flood was never told apart from the
shop's own traffic.

When the server is configured as behind a trusted proxy (``TRUST_PROXY_SSL_HEADER``, set on Render), the address is:
1. ``CF-Connecting-IP``: Render's edge is Cloudflare, which sets this itself, whatever the browser sent;
2. else the right-most public address in ``X-Forwarded-For``: Render's own hops (10.x) are skipped, and anything to
   the left of the address Render's edge appended is the browser's to invent;
3. else ``REMOTE_ADDR``.
Anything that is not a valid IP address falls back to ``REMOTE_ADDR``. Off a trusted proxy (a laptop, any other host)
the forwarded headers could be typed by the visitor, so only ``REMOTE_ADDR`` is used. (The showcase's copy limit,
``config.demo_sandbox.client_address``, is older and reads the headers always; it guards no account, so it stays.)
"""

import ipaddress

from django.conf import settings


def _valid(value):
    value = (value or "").strip()
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return ""
    return value


def _public(value):
    value = _valid(value)
    return value if value and ipaddress.ip_address(value).is_global else ""


def client_ip(request):
    remote = (request.META.get("REMOTE_ADDR") or "")[:64]
    if not getattr(settings, "BEHIND_TRUSTED_PROXY", False):
        return remote
    cloudflare = _valid(request.META.get("HTTP_CF_CONNECTING_IP"))
    if cloudflare:
        return cloudflare
    for hop in reversed(request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")):
        hop = hop.strip()
        if _public(hop):
            return hop
        if not _valid(hop):
            break  # junk: stop rather than read further left, where the browser writes what it likes
    return remote
