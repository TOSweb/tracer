"""Request recording, for WSGI and ASGI. Add near the top of MIDDLEWARE:

    "flow_explorer.middleware.FlowExplorerMiddleware",
"""

from __future__ import annotations

import inspect
import logging

from asgiref.sync import iscoroutinefunction, markcoroutinefunction
from django.urls import NoReverseMatch, reverse

from flowtrack.tracer import Tracer, current

from . import conf
from .sql import ensure_wrappers

log = logging.getLogger("flow_explorer")


def _view_qualnames(view_func) -> set[str]:
    names = set()
    cls = getattr(view_func, "view_class", None) or getattr(view_func, "cls", None)
    if cls is not None:  # class-based view / DRF view: its handler methods
        for m in ("dispatch", "get", "post", "put", "patch", "delete", "list", "retrieve",
                  "create", "update", "destroy"):
            names.add(f"{cls.__qualname__}.{m}")
    fn = inspect.unwrap(view_func)
    if hasattr(fn, "__qualname__"):
        names.add(fn.__qualname__)
    return names


class FlowExplorerMiddleware:
    sync_capable = True
    async_capable = True

    def __init__(self, get_response):
        self.get_response = get_response
        self.is_async = iscoroutinefunction(get_response)
        if self.is_async:
            markcoroutinefunction(self)

    def _ignored(self, path: str) -> bool:
        from django.conf import settings

        prefixes = list(conf.get()["IGNORE_PATHS"])
        for name in ("STATIC_URL", "MEDIA_URL"):
            url = getattr(settings, name, None)
            # an unset MEDIA_URL resolves to "/" which would match everything
            if url and str(url).startswith("/") and str(url) != "/":
                prefixes.append(str(url))
        try:
            prefixes.append(reverse("flow_explorer:index"))
        except NoReverseMatch:
            pass
        return any(path.startswith(p) for p in prefixes)

    def _should_record(self, request) -> bool:
        return conf.enabled() and current() is None and not self._ignored(request.path)

    # -- lifecycle ---------------------------------------------------------
    def _begin(self, request) -> Tracer:
        tracer = Tracer(conf.trace_config(), label=f"{request.method} {request.get_full_path()}",
                        kind="request")
        tracer.meta["request"] = {
            "method": request.method,
            "path": request.path,
            "query": tracer.serializer.dump(request.GET.dict()),
            "headers": tracer.serializer.dump(dict(request.headers.items())),
            "remote_addr": request.META.get("REMOTE_ADDR"),
            "asgi": self.is_async,
        }
        request._flow_tracer = tracer
        if conf.get()["CAPTURE_SQL"]:
            ensure_wrappers()
        return tracer.start()

    def _finish(self, request, tracer: Tracer, response):
        if "_post" in request.__dict__:
            tracer.meta["request"]["post"] = tracer.serializer.dump(request.POST.dict())
        rm = getattr(request, "resolver_match", None)
        if rm is not None:
            tracer.meta["request"]["view"] = rm._func_path
            tracer.meta["request"]["url_name"] = rm.view_name
        tracer.meta["response"] = {
            "status": response.status_code,
            "content_type": response.get("Content-Type", ""),
            "length": None if getattr(response, "streaming", False) else len(response.content),
        }
        try:
            conf.store().save(tracer.to_dict())
            response["X-Flow-Explorer-Id"] = tracer.id
        except Exception:  # storage must never break the application
            log.exception("flow_explorer: could not store trace")
        return response

    def __call__(self, request):
        if self.is_async:
            return self.__acall__(request)
        if not self._should_record(request):
            return self.get_response(request)
        tracer = self._begin(request)
        try:
            response = self.get_response(request)
        finally:
            tracer.stop()
        return self._finish(request, tracer, response)

    async def __acall__(self, request):
        if not self._should_record(request):
            return await self.get_response(request)
        # The context variable set here follows the request into async views and
        # into the worker threads Django uses for sync views and the ORM.
        tracer = self._begin(request)
        try:
            response = await self.get_response(request)
        finally:
            tracer.stop()
        return self._finish(request, tracer, response)

    def process_view(self, request, view_func, view_args, view_kwargs):
        tracer = getattr(request, "_flow_tracer", None)
        if tracer is not None:
            tracer.view_qualnames |= _view_qualnames(view_func)
        return None

    def process_exception(self, request, exception):
        tracer = getattr(request, "_flow_tracer", None)
        if tracer is not None:
            tracer.record_exception(exception)
        return None
