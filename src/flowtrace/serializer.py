"""Safe, bounded serialization of arbitrary Python values into JSON-able nodes.

Rules:
* never call ``repr``/``str`` or properties on arbitrary objects (side effects,
  lazy database queries); only read ``__dict__`` / ``__slots__``;
* bounded depth, item count and string length;
* redaction by key / attribute / argument name;
* no references to the serialized objects are kept.

Node format (all keys short to keep traces small)::

    {"t": type name, "v": primitive value, "len": size, "items": [...],
     "entries": [[key, node], ...], "fields": [[name, node], ...],
     "kind": "model"|"object"|"queryset"|..., "more": n hidden items,
     "cut": depth limit reached, "redacted": True, "cycle": True,
     "origin": {"call": id, "path": "[3]"}}
"""

from __future__ import annotations

import datetime
import decimal
import enum
import math
import pathlib
import re
import types
import uuid
from collections import deque
from typing import Any, Callable

from .config import TraceConfig

PRIMITIVES = (type(None), bool, int, float, str, bytes, complex)
_FUNC_TYPES = (
    types.FunctionType,
    types.BuiltinFunctionType,
    types.MethodType,
    types.BuiltinMethodType,
    types.MethodWrapperType,
    types.WrapperDescriptorType,
)
_GEN_TYPES = (types.GeneratorType, types.CoroutineType, types.AsyncGeneratorType)

Handler = Callable[[Any, "Serializer", int, set], dict]


def type_name(t: type) -> str:
    return getattr(t, "__qualname__", None) or getattr(t, "__name__", "object")


class Serializer:
    #: (class, handler) pairs registered by framework adapters (e.g. Django models).
    handlers: list[tuple[type, Handler]] = []

    @classmethod
    def register(cls, klass: type, handler: Handler) -> None:
        cls.handlers = [(k, h) for k, h in cls.handlers if k is not klass]
        cls.handlers.insert(0, (klass, handler))

    def __init__(self, config: TraceConfig, origins: dict | None = None):
        self.max_depth = config.max_depth
        self.max_items = config.max_items
        self.max_string = config.max_string
        self.redact_re = re.compile(config.redact) if config.redact else None
        self.origins = origins
        self._found: list | None = None

    # -- public API --------------------------------------------------------
    def dump(self, obj: Any, found: list | None = None) -> dict:
        self._found = found
        try:
            return self.ser(obj, 0, set())
        except Exception as exc:  # serialization must never break the traced program
            return {"t": type_name(type(obj)), "r": f"<unserializable: {exc.__class__.__name__}>"}
        finally:
            self._found = None

    def named(self, name: str, obj: Any, found: list | None = None) -> dict:
        if self.is_secret(name):
            return {"t": type_name(type(obj)), "redacted": True}
        return self.dump(obj, found)

    def is_secret(self, name: Any) -> bool:
        return bool(self.redact_re and isinstance(name, str) and self.redact_re.search(name))

    # -- implementation ------------------------------------------------------
    def ser(self, obj: Any, depth: int, seen: set) -> dict:
        node = self._ser(obj, depth, seen)
        if self.origins and type(obj) not in PRIMITIVES:
            o = self.origins.get(id(obj))
            if o is not None and o[0] is obj:
                node["origin"] = {"call": o[1], "path": o[2]}
                if self._found is not None:
                    self._found.append((o[1], o[2]))
        return node

    def text(self, s: str) -> dict:
        if len(s) > self.max_string:
            return {"t": "str", "v": s[: self.max_string], "len": len(s)}
        return {"t": "str", "v": s}

    def _ser(self, obj: Any, depth: int, seen: set) -> dict:
        t = type(obj)  # never isinstance(): it may trigger lazy objects via __class__
        if obj is None:
            return {"t": "None"}
        if t is bool:
            return {"t": "bool", "v": obj}
        if t is int:
            return {"t": "int", "v": obj if abs(obj) < 2**53 else str(obj)}
        if t is float:
            return {"t": "float", "v": obj if math.isfinite(obj) else str(obj)}
        if t is str:
            return self.text(obj)
        if t in (bytes, bytearray):
            return {"t": t.__name__, "len": len(obj), "v": repr(bytes(obj[: self.max_string]))}
        if t is complex:
            return {"t": "complex", "v": str(obj)}
        if issubclass(t, (datetime.date, datetime.time)):
            return {"t": t.__name__, "v": obj.isoformat()}
        if issubclass(t, (datetime.timedelta, decimal.Decimal, uuid.UUID, pathlib.PurePath)):
            return {"t": t.__name__, "v": str(obj)}
        if issubclass(t, enum.Enum):
            return {"t": type_name(t), "v": f"{type_name(t)}.{obj.name}", "kind": "enum"}

        for klass, handler in self.handlers:
            if issubclass(t, klass):
                return handler(obj, self, depth, seen)

        if issubclass(t, BaseException):
            return {"t": type_name(t), "kind": "exception", "v": self._safe_str(obj)}
        if issubclass(t, _FUNC_TYPES):
            return {"t": "function", "r": getattr(obj, "__qualname__", getattr(obj, "__name__", "?"))}
        if issubclass(t, type):
            return {"t": "type", "r": f"{obj.__module__}.{obj.__qualname__}"}
        if issubclass(t, types.ModuleType):
            return {"t": "module", "r": obj.__name__}
        if issubclass(t, _GEN_TYPES):
            return {"t": type_name(t), "r": getattr(obj, "__qualname__", "")}

        if depth >= self.max_depth:
            return {"t": type_name(t), "cut": True, **self._size(obj, t)}
        oid = id(obj)
        if oid in seen:
            return {"t": type_name(t), "cycle": True}
        seen.add(oid)
        try:
            return self._container(obj, t, depth, seen)
        finally:
            seen.discard(oid)

    def _size(self, obj: Any, t: type) -> dict:
        if issubclass(t, (list, tuple, dict, set, frozenset, deque)):
            return {"len": len(obj)}
        return {}

    def _container(self, obj: Any, t: type, depth: int, seen: set) -> dict:
        d = depth + 1
        if issubclass(t, dict):
            entries = []
            for i, (k, v) in enumerate(obj.items()):
                if i >= self.max_items:
                    break
                key = k if type(k) is str else self._key(k)
                if self.is_secret(k):
                    entries.append([key, {"t": type_name(type(v)), "redacted": True}])
                else:
                    entries.append([key, self.ser(v, d, seen)])
            node = {"t": type_name(t), "len": len(obj), "entries": entries}
            if len(obj) > self.max_items:
                node["more"] = len(obj) - self.max_items
            return node
        if issubclass(t, tuple) and hasattr(obj, "_fields"):  # namedtuple
            return {
                "t": type_name(t),
                "kind": "object",
                "fields": [[f, self.ser(v, d, seen)] for f, v in zip(obj._fields, obj)],
            }
        if issubclass(t, (list, tuple, set, frozenset, deque)):
            seq = obj if issubclass(t, (list, tuple)) else list(obj)
            items = [self.ser(v, d, seen) for v in seq[: self.max_items]]
            node = {"t": type_name(t), "len": len(obj), "items": items}
            if len(obj) > self.max_items:
                node["more"] = len(obj) - self.max_items
            return node
        return self.object_fields(obj, t, d, seen)

    def object_fields(self, obj: Any, t: type, d: int, seen: set, kind: str = "object") -> dict:
        attrs: dict = {}
        try:
            raw = object.__getattribute__(obj, "__dict__")
            if type(raw) is dict:
                attrs = raw
        except AttributeError:
            pass
        if not attrs:
            for cls in t.__mro__:
                for slot in getattr(cls, "__slots__", ()) or ():
                    if isinstance(slot, str) and not slot.startswith("__"):
                        try:
                            attrs[slot] = object.__getattribute__(obj, slot)
                        except AttributeError:
                            pass
        fields = []
        n = 0
        for k, v in attrs.items():
            if type(k) is not str or k.startswith("__"):
                continue
            if n >= self.max_items:
                break
            n += 1
            fields.append([k, {"t": type_name(type(v)), "redacted": True} if self.is_secret(k)
                           else self.ser(v, d, seen)])
        return {"t": type_name(t), "kind": kind, "fields": fields}

    def _key(self, k: Any) -> str:
        t = type(k)
        if t in (int, float, bool, type(None)):
            return repr(k)
        if t is tuple:
            return "(" + ", ".join(self._key(x) for x in k[:5]) + ")"
        if issubclass(t, (datetime.date, decimal.Decimal, uuid.UUID)):
            return str(k)
        if issubclass(t, enum.Enum):
            return f"{type_name(t)}.{k.name}"
        return f"<{type_name(t)}>"

    def _safe_str(self, exc: BaseException) -> str:
        try:
            s = str(exc)
        except Exception:
            s = "<unprintable>"
        return s[: self.max_string]
