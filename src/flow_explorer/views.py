from __future__ import annotations

from django.http import Http404, HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from flowtrack import api

from . import conf


def _guard():
    if not conf.enabled():
        raise Http404("Flow Explorer is disabled")


def _asset(name):
    asset = api.ui_asset(name)
    if asset is None:
        raise Http404
    body, ctype = asset
    resp = HttpResponse(body, content_type=ctype)
    resp["Cache-Control"] = "no-store"
    return resp


def index(request):
    _guard()
    return _asset("index.html")


def asset(request, name):
    _guard()
    return _asset(name)


def executions(request):
    _guard()
    return JsonResponse(api.list_executions(conf.store(), request.GET))


def execution(request, exec_id):
    _guard()
    data = api.execution_detail(conf.store(), exec_id)
    if data is None:
        raise Http404
    return JsonResponse(data)


def _json_only(request):
    # A cross-site <form> cannot send application/json without a CORS preflight,
    # so requiring it keeps other websites from changing local settings.
    if request.content_type != "application/json":
        raise Http404


@csrf_exempt
@require_POST
def clear(request):
    _guard()
    _json_only(request)
    conf.store().clear()
    return JsonResponse({"ok": True})


@csrf_exempt
@require_POST
def watch(request):
    _guard()
    _json_only(request)
    out = api.set_watch(conf.store(), request.body)
    if out is None:
        return JsonResponse({"error": "expected {name, on}"}, status=400)
    return JsonResponse(out)
