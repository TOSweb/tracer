"""Tracer configuration. Framework independent."""

from __future__ import annotations

import fnmatch
import os
import sys
import sysconfig
from dataclasses import dataclass, field

# Keys / argument names / attribute names whose values are never captured.
DEFAULT_REDACT = (
    r"(?i)(password|passwd|passphrase|secret|token|api[-_]?key|authorization|"
    r"credential|cookie|session[-_]?(id|key)|csrf|private[-_]?key|signature|"
    r"(?<![a-z])pwd(?![a-z]))"
)

DEFAULT_EXCLUDE = [
    "*.migrations.*",
    "*/migrations/*",
    "*.settings",
    "*.settings.*",
    "manage",
    "*/manage.py",
]


def _package_dir(modname: str) -> str | None:
    mod = sys.modules.get(modname)
    if mod is None or not getattr(mod, "__file__", None):
        return None
    return os.path.realpath(os.path.dirname(mod.__file__))


def _system_dirs() -> list[str]:
    """Directories that never contain user code: stdlib, site-packages, this tool."""
    dirs: set[str] = set()
    for key in ("stdlib", "platstdlib", "purelib", "platlib"):
        p = sysconfig.get_paths().get(key)
        if p:
            dirs.add(os.path.realpath(p))
    for p in sys.path:
        if p and ("site-packages" in p or "dist-packages" in p):
            dirs.add(os.path.realpath(p))
    for name in ("flowtrack", "flow_explorer"):
        d = _package_dir(name)
        if d:
            dirs.add(d)
    return sorted(dirs)


_NEVER: dict = {}
_never_dirs: list[str] | None = None


def never_user_code(code) -> bool:
    """True for code that no configuration ever traces (stdlib, site-packages,
    this tool). Used to switch such code off permanently in sys.monitoring."""
    global _never_dirs
    r = _NEVER.get(code.co_filename)
    if r is None:
        if _never_dirs is None:
            _never_dirs = [d.rstrip(os.sep) + os.sep for d in _system_dirs()]
        fn = code.co_filename
        r = fn.startswith("<") or any(os.path.realpath(fn).startswith(d) for d in _never_dirs)
        _NEVER[fn] = r
    return r


@dataclass
class TraceConfig:
    #: Directory roots whose code is traced. Empty means the current working directory.
    include: list[str] = field(default_factory=list)
    #: fnmatch patterns matched against module names and file paths.
    exclude: list[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDE))

    capture_functions: bool = True
    capture_arguments: bool = True
    capture_return_values: bool = True
    capture_locals: bool = True
    #: Record which lines executed (cheap). Powers the executed-line view in code cards.
    capture_lines: bool = True
    #: Line-by-line variable change tracking (expensive). True, False or a list of
    #: fnmatch patterns against "module.qualname", e.g. ["payroll.services.*"].
    track_variable_changes: bool | list[str] = False
    #: Functions (``module.qualname``) switched to step-by-step from the UI.
    watch: frozenset = frozenset()

    #: "auto" (sys.monitoring on 3.12+, else settrace), "monitoring" or "settrace".
    backend: str = "auto"

    max_calls: int = 5000
    max_depth: int = 4
    max_items: int = 50
    max_string: int = 300
    max_var_events: int = 500
    # step-by-step history in long loops: after this many passes over a line,
    # keep only every Nth pass (the final value is always kept). 0 = keep all.
    var_sample_after: int = 50
    var_sample_every: int = 10
    var_preview_items: int = 10  # list/dict items kept per history snapshot
    redact: str = DEFAULT_REDACT

    def __post_init__(self) -> None:
        self._code_cache: dict = {}
        roots = self.include or [os.getcwd()]
        self._roots = [os.path.realpath(r).rstrip(os.sep) + os.sep for r in roots]
        self._system = [d.rstrip(os.sep) + os.sep for d in _system_dirs()]
        self._path_cache: dict[str, str | None] = {}

    # -- filtering -------------------------------------------------------
    def _user_path(self, filename: str) -> str | None:
        """Return the real path if *filename* is user code, else None."""
        cached = self._path_cache.get(filename, False)
        if cached is not False:
            return cached
        result = None
        if not filename.startswith("<"):
            path = os.path.realpath(filename)
            if not any(path.startswith(s) for s in self._system) and any(
                path.startswith(r) for r in self._roots
            ):
                result = path
        self._path_cache[filename] = result
        return result

    def display_path(self, path: str) -> str:
        for r in self._roots:
            if path.startswith(r):
                return path[len(r):]
        return path

    def is_excluded(self, module: str, path: str) -> bool:
        return any(
            fnmatch.fnmatchcase(module, p) or fnmatch.fnmatchcase(path, p) for p in self.exclude
        )

    def set_watch(self, names) -> None:
        """Replace the UI-chosen step-by-step functions (cheap when unchanged)."""
        names = frozenset(names)
        if names != self.watch:
            self.watch = names
            self._code_cache.clear()

    def tracks_variables(self, dotted: str) -> bool:
        if dotted in self.watch:
            return True
        tv = self.track_variable_changes
        if isinstance(tv, bool):
            return tv
        return any(fnmatch.fnmatchcase(dotted, p) for p in tv)
