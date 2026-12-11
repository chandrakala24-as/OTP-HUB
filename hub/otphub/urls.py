"""URL map: the hub API (/v1, /admin, /healthz, /readyz) and the admin dashboard (everything else)."""

from __future__ import annotations

from django.urls import include, path, re_path

from hub.views_spa import dashboard

urlpatterns = [
    path("", include("hub.api.urls")),
    # The dashboard is a single-page app: any other path loads index.html.
    re_path(r"^(?!v1/|admin/|healthz$|readyz$|docs$|openapi\.json$|static/).*$", dashboard),
]

handler400 = "hub.errors.json_bad_request"
handler403 = "hub.errors.json_forbidden"
handler404 = "hub.errors.json_not_found"
handler500 = "hub.errors.json_server_error"
