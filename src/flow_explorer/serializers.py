"""Serializers for Django types. None of them may trigger database queries or
evaluate lazy objects."""

from __future__ import annotations

from django.db import models
from django.db.models.manager import BaseManager
from django.http import HttpRequest, HttpResponseBase
from django.utils.functional import LazyObject, empty

from flowtrace.serializer import Serializer, type_name


def _model(obj, ser: Serializer, depth: int, seen: set) -> dict:
    t = type(obj)
    meta = obj._meta
    data = obj.__dict__
    node = {"t": type_name(t), "kind": "model", "model": meta.label,
            "pk": ser.ser(data.get(meta.pk.attname), depth + 1, seen) if meta.pk else None}
    if depth >= ser.max_depth:
        node["cut"] = True
        return node
    seen.add(id(obj))
    try:
        fields = []
        for f in meta.concrete_fields:
            if f.attname in data:
                fields.append([f.attname, {"t": type_name(type(data[f.attname])), "redacted": True}
                               if ser.is_secret(f.attname)
                               else ser.ser(data[f.attname], depth + 1, seen)])
            else:
                fields.append([f.attname, {"t": "deferred", "r": "(deferred, not loaded)"}])
        cache = getattr(obj._state, "fields_cache", {}) or {}
        for name, rel in list(cache.items())[: ser.max_items]:
            fields.append([name, ser.ser(rel, depth + 1, seen)])
        node["fields"] = fields
    finally:
        seen.discard(id(obj))
    return node


def _queryset(qs, ser: Serializer, depth: int, seen: set) -> dict:
    node = {"t": type_name(type(qs)), "kind": "queryset", "model": qs.model._meta.label}
    cache = qs.__dict__.get("_result_cache")
    if cache is None:
        node["evaluated"] = False
        try:
            node["sql"] = str(qs.query)[:2000]
        except Exception:
            node["sql"] = "<could not compile>"
        return node
    node["evaluated"] = True
    node["len"] = len(cache)
    if depth >= ser.max_depth:
        node["cut"] = True
        return node
    node["items"] = [ser.ser(o, depth + 1, seen) for o in cache[: ser.max_items]]
    if len(cache) > ser.max_items:
        node["more"] = len(cache) - ser.max_items
    return node


def _manager(m, ser, depth, seen) -> dict:
    model = getattr(m, "model", None)
    return {"t": type_name(type(m)), "r": f"{model._meta.label}.{m.name or 'objects'}"
            if model is not None else "manager"}


def _lazy(obj, ser, depth, seen) -> dict:
    wrapped = obj.__dict__.get("_wrapped", empty)
    if wrapped is empty:
        return {"t": type_name(type(obj)), "r": "<lazy, not evaluated>"}
    return ser.ser(wrapped, depth, seen)


def _request(req, ser, depth, seen) -> dict:
    d = depth + 1
    fields = [["method", ser.text(req.method or "")], ["path", ser.text(req.path)],
              ["GET", ser.ser(req.GET.dict(), d, seen)]]
    if "_post" in req.__dict__:
        fields.append(["POST", ser.ser(req.POST.dict(), d, seen)])
    user = req.__dict__.get("user")
    if user is not None:
        fields.append(["user", ser.ser(user, d, seen)])
    rm = getattr(req, "resolver_match", None)
    if rm is not None:
        fields.append(["url_name", ser.text(rm.view_name or "")])
        fields.append(["kwargs", ser.ser(dict(rm.kwargs), d, seen)])
    return {"t": type_name(type(req)), "kind": "object", "fields": fields}


def _response(resp, ser, depth, seen) -> dict:
    fields = [["status_code", {"t": "int", "v": resp.status_code}],
              ["content_type", ser.text(resp.get("Content-Type", ""))]]
    if not getattr(resp, "streaming", False):
        content = resp.__dict__.get("_container")
        if content is not None:
            body = b"".join(content)
            fields.append(["length", {"t": "int", "v": len(body)}])
            if "json" in resp.get("Content-Type", "") or "text" in resp.get("Content-Type", ""):
                fields.append(["body", ser.text(body.decode("utf-8", "replace"))])
    return {"t": type_name(type(resp)), "kind": "object", "fields": fields}


def register() -> None:
    Serializer.register(models.Model, _model)
    Serializer.register(models.QuerySet, _queryset)
    Serializer.register(BaseManager, _manager)
    Serializer.register(HttpRequest, _request)
    Serializer.register(HttpResponseBase, _response)
    Serializer.register(LazyObject, _lazy)  # first: checked before everything else
