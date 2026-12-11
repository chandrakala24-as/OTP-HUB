"""Celery app: the delivery worker (push, email, SMS, WhatsApp) and the periodic jobs.

    celery -A otphub worker --beat --loglevel INFO

--beat runs the schedule (spike alerts, marking expired codes) inside the worker. Run exactly one
beat: with several worker instances, start the others without --beat.
"""

from __future__ import annotations

import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "otphub.settings")

app = Celery("otphub")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
