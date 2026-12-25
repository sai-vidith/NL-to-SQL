"""Pick a chart from the shape of the result. No model involved, so the same data always looks the same."""

from __future__ import annotations

import datetime as dt
import decimal
import re

from .databases import Result

_DATE = re.compile(r"^\d{4}(-\d{2}(-\d{2}([ T].*)?)?|-?Q[1-4])$")


def kind(name: str, values: list) -> str:
    """'number', 'time' or 'text' for one column."""
    seen = [v for v in values if v is not None]
    if not seen:
        return "text"
    if all(isinstance(v, (dt.date, dt.datetime)) for v in seen):
        return "time"
    if all(isinstance(v, str) and _DATE.match(v) for v in seen):
        return "time"
    if all(isinstance(v, (int, float, decimal.Decimal)) and not isinstance(v, bool) for v in seen):
        lower = name.lower()
        if lower == "year" and all(1900 <= v <= 2100 for v in seen):
            return "time"
        return "text" if lower == "id" or lower.endswith("_id") else "number"
    return "text"


def pick(result: Result) -> dict | None:
    """{'type': 'line' or 'bar', 'x': index, 'y': [indexes]}, or None when a table says it better."""
    rows = result.rows
    if not 2 <= len(rows) <= 400:
        return None
    kinds = [kind(c, [r[i] for r in rows]) for i, c in enumerate(result.columns)]
    numbers = [i for i, k in enumerate(kinds) if k == "number"]
    labels = [i for i, k in enumerate(kinds) if k != "number"]
    if not numbers or len(labels) != 1:
        return None
    x = labels[0]
    names = [r[x] for r in rows]
    if len(set(names)) != len(names):
        return None
    y = numbers[:1]
    if kinds[x] == "time" and len(rows) >= 3:
        return {"type": "line", "x": x, "y": y}
    return {"type": "bar", "x": x, "y": y} if len(rows) <= 30 else None
