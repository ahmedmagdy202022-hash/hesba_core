"""HG-150: the site's location from a pasted map link (the contracting client, 15 Dec 2026).

The manager is rarely standing on the site when setting it up. What they have is a link: one an engineer sent from the site on
WhatsApp, or one copied from Google Maps' «مشاركة». This reads the latitude and longitude out of it.

* A full link carries the point in its text (``!3d…!4d…``, ``?q=lat,lng``, ``/search/lat,lng``, ``@lat,lng``, ``geo:``), read here
  without any request. A plain «lat, lng» pair, as Google Maps copies it, is read the same way.
* A short Google link (``maps.app.goo.gl/…``) carries nothing; Google's redirect does. Only then does the server ask, and it asks
  Google only: https, Google's own hosts, the default port, no cookies, at most a few hops, a short timeout, and the bodies are
  never read. A hop that leaves Google, or any other host, is refused before anything is sent to it.

A short link to a *named* place (a shop, an airport) redirects to the name alone (``?q=name&ftid=…``); Google sends the point only
to its own page script, so it cannot be read here without a paid Places lookup. A dropped pin, or a location sent from the site,
carries the point and works.

Nothing found means a clear message, and the manager drops a pin or types the two numbers by hand as before.
"""

import re
import urllib.error
import urllib.request
from urllib.parse import unquote_plus, urljoin, urlsplit

from django.core.exceptions import ValidationError

#: Longest pasted text read, and the most redirects followed for a short link.
MAX_TEXT = 2000
MAX_HOPS = 4
TIMEOUT_SECONDS = 4

_NUMBER = r"([-+]?\d{1,3}(?:\.\d+)?)"
_END = r"(?![\w.])"  # a whole number is fine (``!3d30``), but "5th" is no coordinate (Codex on #531)
_PAIR = _NUMBER + r"\s*[,،]\s*" + _NUMBER + _END
# Most exact first: the pin of a place, then a searched point, then the map's centre.
_PATTERNS = (
    re.compile(r"!3d" + _NUMBER + r"!4d" + _NUMBER + _END),
    re.compile(r"[?&](?:q|query|ll|destination|daddr)=(?:loc:)?\s*" + _PAIR),
    re.compile(r"/(?:search|place)/" + _PAIR),
    re.compile(r"\bgeo:" + _PAIR),
    # the map's centre only when nothing names the point, whatever the parameters' order (Codex on #531)
    re.compile(r"/@" + _NUMBER + r"," + _NUMBER + _END),
    re.compile(r"[?&](?:center|sll)=\s*" + _PAIR),
)
_PLAIN = re.compile(r"^\s*" + _PAIR + r"\s*$")
_URL = re.compile(r"(?:https?://|geo:)\S+", re.IGNORECASE)
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹٫", "01234567890123456789.")

#: Short-link hosts: the server asks these, and the Google hosts they redirect through, and nothing else.
SHORT_HOSTS = ("maps.app.goo.gl", "goo.gl")
_GOOGLE = re.compile(r"^(?:[a-z0-9-]+\.)*google\.(?:com|[a-z]{2}|com?\.[a-z]{2})$")


def _decoded(text):
    for _ in range(3):  # Google wraps a link in another (a consent page's ``continue=``), encoded again each time
        clearer = unquote_plus(text)
        if clearer == text:
            break
        text = clearer
    return text


def point_in(text):
    """The (latitude, longitude) written in a link or a plain pair, as two strings, or None. No request is made."""

    text = _decoded(str(text or "")[:MAX_TEXT].translate(_DIGITS))
    plain = _PLAIN.match(text)
    if plain:
        return plain.group(1), plain.group(2)
    for pattern in _PATTERNS:
        found = pattern.search(text)
        if found:
            return found.group(1), found.group(2)
    return None


def _first_link(text):
    found = _URL.search(str(text or "")[:MAX_TEXT])
    return found.group(0).rstrip(".,،)»\"'") if found else ""


def _google(host):
    return bool(_GOOGLE.match(host)) or host in SHORT_HOSTS


def _safe(url, first):
    """Whether the server may ask this address: https, the default port, and a Google host (a short-link host for the first)."""

    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or port not in (None, 443) or parts.username or parts.password:
        return False
    if first:
        return host == "maps.app.goo.gl" or (host == "goo.gl" and parts.path.startswith("/maps"))
    return _google(host)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # every hop is checked here before it is followed


def _next_hop(url):
    """The Location the address redirects to, or "" when it does not. The body is never read."""

    opener = urllib.request.build_opener(_NoRedirect)
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; Hesba)", "Accept": "text/html"})
    try:
        with opener.open(request, timeout=TIMEOUT_SECONDS):
            return ""
    except urllib.error.HTTPError as reply:
        location = reply.headers.get("Location", "") if 300 <= reply.code < 400 else ""
        reply.close()
        return location


def resolve(text):
    """The (latitude, longitude) of a pasted link, following a Google short link when there is one. Returns
    ``(point or None, source host, followed)``; ``followed`` says Google answered with a page but no point (a named place)."""

    link = _first_link(text)
    point = point_in(link or text)
    host = (urlsplit(link).hostname or "").lower() if link.lower().startswith("http") else ""
    if point is not None or not link:
        return point, host, False
    url = link
    if not _safe(url, first=True):
        return None, host, False
    followed = False
    for _ in range(MAX_HOPS):
        try:
            location = _next_hop(url)
        except (urllib.error.URLError, OSError, ValueError):
            return None, host, False
        if not location:
            return None, host, followed
        url = urljoin(url, location)
        point = point_in(url)
        if point is not None:
            return point, host, True
        if not _safe(url, first=False):
            return None, host, False
        followed = True
    return None, host, False


def coordinates(text, words):
    """The two numbers from a pasted link, for ``site._point`` to check, or a ValidationError the manager can act on."""

    try:
        point, host, followed = resolve(text)
    except ValueError:  # a malformed link (``https://[maps…``) or Location that urllib.parse cannot split (Codex on #531)
        point, host, followed = None, "", False
    if point is None:
        raise ValidationError(words["link_place"] if followed else words["link"])
    return point[0], point[1], host
