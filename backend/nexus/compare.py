"""Decide when two queries gave the same answer."""

from __future__ import annotations

import hashlib

from .databases import Result, plain


def _cell(value) -> str:
    value = plain(value)
    if value is None:
        return "∅"
    if isinstance(value, bool):
        return str(int(value))
    if isinstance(value, (int, float)):
        # 6 significant digits: 33.333333 and 33.33333333 are the same answer.
        return f"{float(value):.6g}"
    return str(value)


def answer_key(result: Result) -> str:
    """Equal for equal answers, whatever the row order, column order or column names."""
    rows = [[_cell(v) for v in row] for row in result.rows]
    if rows:
        columns = list(zip(*rows))
        order = sorted(range(len(columns)), key=lambda i: (sorted(columns[i]), columns[i]))
        rows = sorted([row[i] for i in order] for row in rows)
    digest = hashlib.sha256()
    digest.update(f"{len(result.columns)}|{result.truncated}".encode())
    for row in rows:
        digest.update(("\x1e" + "\x1f".join(row)).encode())
    return digest.hexdigest()[:16]


def is_blank(result: Result) -> bool:
    """No rows, or nothing but NULLs: allowed, but often the sign of a wrong filter."""
    return all(v is None for row in result.rows for v in row)
