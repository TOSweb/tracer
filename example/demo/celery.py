"""Celery app for the demo. Uses kombu's filesystem transport, so no Redis or
RabbitMQ is needed:  celery -A demo worker -P solo -l info"""

import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "demo.settings")

app = Celery("demo")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
