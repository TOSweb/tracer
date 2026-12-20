try:
    from .celery import app as celery_app
except ImportError:  # Celery is optional for the demo
    celery_app = None
