"""Say what a query does in plain words, read from the query itself and not from a model.

When Nexus is unsure it shows two readings side by side. These lines are how a person who does
not read SQL can tell them apart, so they must be true of the query that ran.
"""

from __future__ import annotations

import sqlglot
from sqlglot import exp


def describe(sql: str, dialect: str) -> dict[str, list[str]]:
    tree = sqlglot.parse_one(sql, dialect=dialect)
    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}

    def text(node: exp.Expression) -> str:
        node = node.copy()
        for col in node.find_all(exp.Column):
            col.set("table", None)
            col.set("db", None)
        for ident in node.find_all(exp.Identifier):
            ident.set("quoted", False)
        return " ".join(node.sql(dialect=dialect).split())

    def unique(items) -> list[str]:
        return list(dict.fromkeys(items))

    outer = tree
    while isinstance(outer, exp.SetOperation):
        outer = outer.this
    shows = [e.alias if e.alias and e.alias != e.name else text(e) for e in getattr(outer, "expressions", [])]
    filters = []
    for where in list(tree.find_all(exp.Where)) + list(tree.find_all(exp.Having)):
        cond = where.this
        filters += [text(p) for p in (cond.flatten() if isinstance(cond, exp.And) else [cond])]
    measures = [text(a) for a in tree.find_all(exp.AggFunc)]
    order = tree.args.get("order")
    limit = tree.args.get("limit")
    parts = {
        "Shows": unique(shows),
        "From": unique(t.name for t in tree.find_all(exp.Table) if t.name and t.name.lower() not in ctes),
        "Only where": unique(filters),
        "Calculates": unique(measures),
        "For each": unique(text(e) for g in tree.find_all(exp.Group) for e in g.expressions),
        "Sorted by": [text(e) for e in order.expressions] if order else [],
        "First": [text(limit.expression) + " rows"] if isinstance(limit, exp.Limit) and limit.expression else [],
    }
    return {k: v for k, v in parts.items() if v}


def differences(a: dict[str, list[str]], b: dict[str, list[str]]) -> list[str]:
    """The headings on which two descriptions disagree."""
    keys = list(dict.fromkeys([*a, *b]))
    return [k for k in keys if [x.lower() for x in a.get(k, [])] != [x.lower() for x in b.get(k, [])]]
