"""WSGI entry point. Production runs it with gunicorn (see the Dockerfile)."""

from __future__ import annotations

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "otphub.settings")

application = get_wsgi_application()
