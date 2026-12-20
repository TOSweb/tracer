"""System checks shown by `manage.py check` / `runserver`."""

import sys

from django.core.checks import Warning, register

ASYNC_MIN = (3, 12)


def python_version_warnings(version=None):
    version = version or sys.version_info
    if tuple(version[:2]) >= ASYNC_MIN:
        return []
    have = f"{version[0]}.{version[1]}"
    return [Warning(
        f"Flow Explorer can't record async code or other threads on Python {have} (it needs 3.12 or newer).",
        hint="Sync views under runserver/WSGI still work. Async views, any view served by an ASGI "
             "server (uvicorn, daphne) and threads need Python 3.12+: install it "
             "(for example: `uv python install 3.13`) and recreate your virtualenv with it.",
        id="flow_explorer.W001",
    )]


@register()
def check_python_version(app_configs, **kwargs):
    from . import conf

    return python_version_warnings() if conf.enabled() else []
