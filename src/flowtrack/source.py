"""Function source snapshots and HTML syntax highlighting.

Sources are snapshotted at trace time so a recorded execution keeps showing the
code that actually ran, even after the file is edited.
"""

from __future__ import annotations

import ast
import builtins
import functools
import html
import inspect
import io
import keyword
import textwrap
import tokenize
from types import CodeType

_snapshots: dict[CodeType, dict | None] = {}
_BUILTINS = frozenset(dir(builtins))


def snapshot(code: CodeType) -> dict | None:
    if code in _snapshots:
        return _snapshots[code]
    snap = None
    try:
        lines, start = inspect.getsourcelines(code)
        text = textwrap.dedent("".join(lines)).rstrip("\n")
        snap = {
            "start": start,
            "end": start + len(lines) - 1,
            "code": text,
            "assigns": _assignments(text, start),
            "spans": _statement_spans(text, start),
        }
    except (OSError, TypeError, IndexError):
        pass
    _snapshots[code] = snap
    return snap


def _assignments(text: str, start: int) -> dict[str, list[int]]:
    """Map local name -> source lines that assign it (absolute line numbers)."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return {}
    out: dict[str, list[int]] = {}
    body = tree.body[0] if tree.body else None
    for node in ast.walk(body) if body is not None else ():
        if node is body:
            continue
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            out.setdefault(node.id, []).append(node.lineno + start - 1)
    for k in out:
        out[k] = sorted(set(out[k]))
    return out


def _statement_spans(text: str, start: int) -> list[list[int]]:
    """[first, last] absolute lines of each statement inside the function. For
    compound statements (if/for/with/...) only the header lines. Used to tell
    'not executed' lines from continuation lines, comments and blanks."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    func = tree.body[0] if tree.body else None
    if func is None:
        return []
    spans = []
    off = start - 1
    body = getattr(func, "body", [])
    doc = (body[0] if body and isinstance(body[0], ast.Expr)
           and isinstance(getattr(body[0], "value", None), ast.Constant)
           and isinstance(body[0].value.value, str) else None)
    for node in ast.walk(func):
        if node is func or node is doc or not isinstance(node, ast.stmt):
            continue
        inner = getattr(node, "body", None)
        if isinstance(inner, list) and inner and isinstance(inner[0], ast.AST):
            end = max(node.lineno, inner[0].lineno - 1)
        else:
            end = node.end_lineno or node.lineno
        spans.append([node.lineno + off, end + off])
    spans.sort()
    return spans


@functools.lru_cache(maxsize=1024)
def highlight(text: str) -> tuple[str, ...]:
    """Return one HTML string per source line with token <span>s."""
    lines = text.split("\n")
    per_line: list[list[tuple[int, int, str]]] = [[] for _ in lines]
    prev = ""
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text + "\n").readline):
            cls = _classify(tok, prev)
            if cls:
                (sr, sc), (er, ec) = tok.start, tok.end
                for r in range(sr, er + 1):
                    if r - 1 >= len(lines):
                        break
                    s = sc if r == sr else 0
                    e = ec if r == er else len(lines[r - 1])
                    per_line[r - 1].append((s, e, cls))
            if tok.type not in (tokenize.NL, tokenize.NEWLINE, tokenize.COMMENT,
                                tokenize.INDENT, tokenize.DEDENT):
                prev = tok.string
    except (tokenize.TokenError, SyntaxError):
        pass
    out = []
    for line, segs in zip(lines, per_line):
        pos, buf = 0, []
        for s, e, cls in sorted(segs):
            if s < pos:
                continue
            buf.append(html.escape(line[pos:s]))
            buf.append(f'<span class="{cls}">{html.escape(line[s:e])}</span>')
            pos = e
        buf.append(html.escape(line[pos:]))
        out.append("".join(buf))
    return tuple(out)


_STRING_TYPES = {tokenize.STRING}
for _n in ("FSTRING_START", "FSTRING_MIDDLE", "FSTRING_END",
           "TSTRING_START", "TSTRING_MIDDLE", "TSTRING_END"):
    if hasattr(tokenize, _n):
        _STRING_TYPES.add(getattr(tokenize, _n))


def _classify(tok: tokenize.TokenInfo, prev: str) -> str | None:
    if tok.type == tokenize.NAME:
        s = tok.string
        if prev == "def":
            return "fn"
        if prev == "class":
            return "cn"
        if prev == "@":
            return "de"
        if s in ("True", "False", "None"):
            return "co"
        if keyword.iskeyword(s):
            return "kw"
        if s in ("self", "cls"):
            return "se"
        if s in _BUILTINS:
            return "bi"
        return None
    if tok.type in _STRING_TYPES:
        return "st"
    if tok.type == tokenize.NUMBER:
        return "nu"
    if tok.type == tokenize.COMMENT:
        return "cm"
    if tok.type == tokenize.OP and tok.string == "@":
        return "de"
    return None
