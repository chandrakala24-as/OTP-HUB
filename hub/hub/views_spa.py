"""The admin dashboard (React + TypeScript single-page app), served by the hub on the same origin.

WhiteNoise serves the built files (index.html, /assets/...). Any other dashboard path, such as
/apps/123 after a page reload, gets index.html, and the dashboard's router shows the right page.
"""

from __future__ import annotations

from django.conf import settings
from django.http import HttpRequest, HttpResponse, JsonResponse

from .errors import error_body


def dashboard(request: HttpRequest, *args: object, **kwargs: object) -> HttpResponse:
    if request.method not in ("GET", "HEAD"):
        return JsonResponse(error_body("method_not_allowed", "Method not allowed"), status=405)
    index = settings.DASHBOARD_DIR / "index.html"
    if not index.is_file():
        return JsonResponse(
            error_body("not_found", "The admin dashboard is not built. Run `npm run build` in dashboard/."),
            status=404,
        )
    response = HttpResponse(index.read_bytes(), content_type="text/html; charset=utf-8")
    response.headers["Cache-Control"] = "no-cache"
    return response
