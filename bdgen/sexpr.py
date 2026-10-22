"""Minimal S-expression reader/writer for KiCad file formats.

KiCad 6+ stores symbols, schematics, netlists and boards as S-expressions.
This module gives us a dependency-free way to both consume the stock symbol
libraries (as grounded pin data) and emit netlists KiCad will accept.
"""
from __future__ import annotations

import io
from typing import Any


class Sym(str):
    """A bare token (unquoted atom).  Subclasses str so it prints naturally."""
    __slots__ = ()


def parse(text: str) -> list:
    """Parse a document containing one or more top-level S-expressions."""
    pos = 0
    n = len(text)
    out = []
    while True:
        pos = _skip_ws(text, pos, n)
        if pos >= n:
            return out
        node, pos = _parse_node(text, pos, n)
        out.append(node)


def parse_one(text: str):
    nodes = parse(text)
    if not nodes:
        raise ValueError("empty S-expression document")
    return nodes[0]


def _skip_ws(t: str, i: int, n: int) -> int:
    while i < n:
        c = t[i]
        if c in " \t\r\n":
            i += 1
        elif c == ";":                       # line comment
            while i < n and t[i] != "\n":
                i += 1
        else:
            return i
    return i


def _parse_node(t: str, i: int, n: int):
    if t[i] != "(":
        raise ValueError("expected '(' at offset %d" % i)
    i += 1
    items: list = []
    while True:
        i = _skip_ws(t, i, n)
        if i >= n:
            raise ValueError("unterminated list")
        c = t[i]
        if c == ")":
            return items, i + 1
        if c == "(":
            node, i = _parse_node(t, i, n)
            items.append(node)
        elif c == '"':
            s, i = _parse_string(t, i, n)
            items.append(s)
        else:
            a, i = _parse_atom(t, i, n)
            items.append(a)


def _parse_string(t: str, i: int, n: int):
    i += 1                                    # opening quote
    buf = io.StringIO()
    while i < n:
        c = t[i]
        if c == "\\" and i + 1 < n:
            nxt = t[i + 1]
            buf.write({"n": "\n", "t": "\t", "r": "\r"}.get(nxt, nxt))
            i += 2
            continue
        if c == '"':
            return buf.getvalue(), i + 1
        buf.write(c)
        i += 1
    raise ValueError("unterminated string")


def _parse_atom(t: str, i: int, n: int):
    start = i
    while i < n and t[i] not in ' \t\r\n()"':
        i += 1
    return Sym(t[start:i]), i


# --------------------------------------------------------------------------
# Writing
# --------------------------------------------------------------------------

_ESC = str.maketrans({'"': '\\"', "\\": "\\\\", "\n": "\\n"})


def dumps(node: Any, indent: int = 0, _level: int = 0) -> str:
    """Serialise back to KiCad-flavoured S-expression text."""
    buf = io.StringIO()
    _write(buf, node, indent, _level)
    return buf.getvalue()


def _write(buf, node, indent: int, level: int) -> None:
    if isinstance(node, list):
        pad = " " * (indent * level) if indent else ""
        buf.write("(")
        for k, item in enumerate(node):
            if k:
                if indent and isinstance(item, list):
                    buf.write("\n" + " " * (indent * (level + 1)))
                else:
                    buf.write(" ")
            _write(buf, item, indent, level + 1)
        if indent and any(isinstance(x, list) for x in node):
            buf.write("\n" + pad)
        buf.write(")")
    elif isinstance(node, Sym):
        buf.write(str(node))
    elif isinstance(node, bool):
        buf.write("yes" if node else "no")
    elif isinstance(node, (int, float)):
        buf.write(repr(node))
    else:
        buf.write('"' + str(node).translate(_ESC) + '"')


# --------------------------------------------------------------------------
# Navigation helpers
# --------------------------------------------------------------------------

def head(node) -> str:
    return str(node[0]) if isinstance(node, list) and node else ""


def children(node, tag: str) -> list:
    """Direct child lists whose head matches tag."""
    if not isinstance(node, list):
        return []
    return [c for c in node[1:] if isinstance(c, list) and head(c) == tag]


def child(node, tag: str):
    c = children(node, tag)
    return c[0] if c else None


def value(node, tag: str, index: int = 1, default=None):
    """First value of the first child with the given tag."""
    c = child(node, tag)
    if c is None or len(c) <= index:
        return default
    return c[index]


def walk(node):
    """Yield every list node, depth first."""
    if isinstance(node, list):
        yield node
        for c in node:
            if isinstance(c, list):
                yield from walk(c)
