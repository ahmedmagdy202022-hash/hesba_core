"""PWA: the service worker, served from the site root so its scope is the whole app.

It exists so browsers offer to install Hesba as an app icon (Start menu / desktop on Windows,
home screen on phones). It deliberately caches nothing: every page is signed-in financial data or
carries a CSRF token, and one server may host many customers. Offline POS sync lives in
static/hesba/js/pos_offline.js (localStorage queue) and does not use service workers.
"""

from django.contrib.auth.decorators import login_not_required
from django.http import HttpResponse
from django.views.decorators.http import require_safe

SERVICE_WORKER_JS = """\
/* Hesba service worker. Install-only: it caches nothing and never answers a request itself.
   Pages are signed-in financial data, so they are always fetched fresh from the server. */
self.addEventListener('install', function () { self.skipWaiting(); });
self.addEventListener('activate', function (event) { event.waitUntil(self.clients.claim()); });
/* Older Chrome on Android only offered install when a fetch handler existed. This one does nothing:
   it never answers a request, so the browser handles every request exactly as if there were no worker. */
self.addEventListener('fetch', function () {});
"""


@login_not_required
@require_safe
def service_worker(request):
    response = HttpResponse(SERVICE_WORKER_JS, content_type="application/javascript")
    response["Cache-Control"] = "no-cache"
    return response
