from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
SECRET_KEY = "demo-only-not-secret"
DEBUG = True
ALLOWED_HOSTS = ["*"]

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.staticfiles",
    "flow_explorer",
    "payroll",
]

MIDDLEWARE = [
    "flow_explorer.middleware.FlowExplorerMiddleware",
    "django.middleware.common.CommonMiddleware",
]

ROOT_URLCONF = "demo.urls"
TEMPLATES = []
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "db.sqlite3"}}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True
STATIC_URL = "/static/"

FLOW_EXPLORER = {
    "ENABLED": True,
    "CAPTURE_FUNCTIONS": True,
    "CAPTURE_SQL": True,
    "CAPTURE_ARGUMENTS": True,
    "CAPTURE_RETURN_VALUES": True,
    "CAPTURE_LOCALS": True,
    # Line-by-line variable history only where it matters (it is the expensive part).
    "TRACK_VARIABLE_CHANGES": ["payroll.*"],
}

# -- Celery (demo): filesystem broker, nothing else to install ------------------
_BROKER_DIR = BASE_DIR / ".broker"
for _d in ("queue", "processed"):
    (_BROKER_DIR / _d).mkdir(parents=True, exist_ok=True)
CELERY_BROKER_URL = "filesystem://"
CELERY_BROKER_TRANSPORT_OPTIONS = {
    "data_folder_in": str(_BROKER_DIR / "queue"),
    "data_folder_out": str(_BROKER_DIR / "queue"),
    "processed_folder": str(_BROKER_DIR / "processed"),
}
CELERY_TASK_IGNORE_RESULT = True
