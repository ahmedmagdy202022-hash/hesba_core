"""HG-160: tell the scheduler that a request has just arrived, so the round starts now instead of at the next hourly run.

Off unless ``CHANGE_DESK_WAKE_URL`` (https) and its token are set. The call says nothing about the client or the request. It runs in
its own short thread after the commit: the customer never waits for it, and it touches neither the database nor the settings that a
client's request swaps. At most one every ten minutes from each server process: a run takes every ticket that is waiting. A wake
that is lost or skipped costs nothing: the hourly run finds the request in the database.

``CHANGE_DESK_WAKE_HEADERS`` (JSON) holds any extra headers the scheduler's address asks for.
"""

import json
import logging
import threading
import time
import urllib.request

from django.conf import settings
from django.db import transaction

logger = logging.getLogger(__name__)

QUIET = 600  # seconds
_last = {"at": None}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # the token goes to the configured address only


def _post(url, token, extra):
    try:
        headers = {**json.loads(extra or "{}"), "Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        request = urllib.request.Request(url, data=b"{}", headers=headers)
        urllib.request.build_opener(_NoRedirect).open(request, timeout=5).close()
    except Exception as error:  # noqa: BLE001 - the hourly run is the safety net
        logger.warning("The change request desk was not woken (%s); the hourly run will find the request.", type(error).__name__)


def _start(url, token, extra):
    now = time.monotonic()
    if _last["at"] is None or now - _last["at"] >= QUIET:
        _last["at"] = now
        threading.Thread(target=_post, args=(url, token, extra), daemon=True).start()


def after_commit():
    url, token, extra = settings.CHANGE_DESK_WAKE_URL, settings.CHANGE_DESK_WAKE_TOKEN, settings.CHANGE_DESK_WAKE_HEADERS
    if token and (url.startswith("https://") or (settings.DEBUG and url.startswith("http://127.0.0.1:"))):
        transaction.on_commit(lambda: _start(url, token, extra))
