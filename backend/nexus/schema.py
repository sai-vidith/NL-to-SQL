"""What the model is told about a database.

The schema is read from the live database, never typed in by hand. For each text column with
few distinct values we also keep those values, because most wrong queries on real databases come
from guessing how a value is written ('Delivered' or 'delivered', 'KA' or 'Karnataka').
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from dataclasses import dataclass, field


@dataclass
class Column:
    name: str
    type: str
    pk: bool = False
    comment: str = ""
    values: list[str] = field(default_factory=list)
    values_complete: bool = False  # True when `values` is every distinct value in the column
    empty: float = 0.0  # share of rows with nothing in this column


@dataclass
class ForeignKey:
    column: str
    ref_table: str
    ref_column: str


@dataclass
class Table:
    name: str
    columns: list[Column]
    foreign_keys: list[ForeignKey] = field(default_factory=list)
    rows: int | None = None
    comment: str = ""

    def column(self, name: str) -> Column | None:
        return next((c for c in self.columns if c.name.lower() == name.lower()), None)


@dataclass
class Schema:
    dialect: str  # "sqlite" or "postgres", the names sqlglot uses
    tables: list[Table]

    def table(self, name: str) -> Table | None:
        return next((t for t in self.tables if t.name.lower() == name.lower()), None)

    def as_mapping(self) -> dict[str, dict[str, str]]:
        return {t.name: {c.name: c.type or "TEXT" for c in t.columns} for t in self.tables}

    @property
    def fingerprint(self) -> str:
        """Changes when a table, column, type or key changes. Row counts do not count."""
        parts = [self.dialect]
        for t in sorted(self.tables, key=lambda t: t.name):
            parts.append(t.name)
            parts += [f"{c.name}:{c.type}:{c.pk}" for c in t.columns]
            parts += [f"{f.column}>{f.ref_table}.{f.ref_column}" for f in t.foreign_keys]
        return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:16]


# ── Rendering ────────────────────────────────────────────────────────────────

_PLAIN = re.compile(r"^[a-z_][a-z0-9_]*$")


def quote(name: str, dialect: str) -> str:
    """Quote a name only when it needs it, so prompts stay short."""
    plain = _PLAIN.match(name) if dialect == "postgres" else _PLAIN.match(name.lower())
    return name if plain else '"' + name.replace('"', '""') + '"'


def render(schema: Schema, tables: list[Table] | None = None) -> str:
    """The schema as CREATE TABLE text with notes, which models read better than JSON."""
    d = schema.dialect
    out = []
    for t in tables if tables is not None else schema.tables:
        head = f"CREATE TABLE {quote(t.name, d)} ("
        notes = [n for n in (f"{t.rows} rows" if t.rows is not None else "", t.comment) if n]
        if notes:
            head += "  -- " + "; ".join(notes)
        lines = [head]
        for c in t.columns:
            line = f"  {quote(c.name, d)} {c.type}".rstrip() + (" PRIMARY KEY" if c.pk else "") + ","
            notes = [c.comment] if c.comment else []
            if c.empty >= 0.5:  # real databases are full of columns that look right and hold almost nothing
                notes.append(f"{min(99, int(c.empty * 100)) if c.empty < 1 else 100}% empty")
            if c.values:
                shown = ", ".join("'" + v.replace("'", "''") + "'" for v in c.values)
                notes.append(("values: " if c.values_complete else "e.g. ") + shown)
            if notes:
                line += "  -- " + "; ".join(notes)
            lines.append(line)
        for f in t.foreign_keys:
            lines.append(
                f"  FOREIGN KEY ({quote(f.column, d)}) REFERENCES "
                f"{quote(f.ref_table, d)}({quote(f.ref_column, d)}),"
            )
        lines.append(");")
        out.append("\n".join(lines))
    return "\n\n".join(out)


# ── Picking tables for large databases ───────────────────────────────────────

_STOP = set(
    "a an the of in on for to and or by with is are was were be been what which who whom how many much "
    "list show give me find all each per from that this those these their its it as at than there did do "
    "does have has had please tell name number total".split()
)


def words(text: str) -> list[str]:
    """Split names and sentences the same way: snake_case, camelCase, and simple plurals."""
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    found = re.findall(r"[a-z]+|\d+", text.lower())
    out = []
    for w in found:
        if w in _STOP:
            continue
        if len(w) > 4 and w.endswith("ies"):
            w = w[:-3] + "y"
        elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.append(w)
    return out


def pick_tables(schema: Schema, question: str, limit: int) -> list[Table]:
    """Choose the tables a question is about, plus the tables needed to join them.

    BM25 over table names, column names, comments and sample values. No embedding service: the
    names in a schema are short and literal, and this is free, instant and easy to explain.
    """
    if len(schema.tables) <= limit:
        return schema.tables

    docs = []
    for t in schema.tables:
        bag: Counter[str] = Counter()
        for w in words(t.name):
            bag[w] += 4
        for w in words(t.comment):
            bag[w] += 1
        for c in t.columns:
            for w in words(c.name):
                bag[w] += 2
            for w in words(c.comment + " " + " ".join(c.values)):
                bag[w] += 1
        docs.append(bag)

    n = len(docs)
    avg = sum(sum(d.values()) for d in docs) / n
    query = set(words(question))
    scores = []
    for bag in docs:
        size = sum(bag.values())
        s = 0.0
        for w in query:
            tf = bag.get(w, 0)
            if tf:
                df = sum(1 for d in docs if w in d)
                idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
                s += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * size / avg))
        scores.append(s)

    order = sorted(range(n), key=lambda i: -scores[i])
    seeds = [i for i in order if scores[i] > 0][: max(2, limit // 2)] or order[: limit // 2]
    chosen = list(seeds)

    index = {t.name.lower(): i for i, t in enumerate(schema.tables)}
    links: dict[int, set[int]] = {i: set() for i in range(n)}
    for i, t in enumerate(schema.tables):
        for f in t.foreign_keys:
            j = index.get(f.ref_table.lower())
            if j is not None and j != i:
                links[i].add(j)
                links[j].add(i)

    # A join table such as order_items is rarely named in the question, so follow the keys.
    for a in seeds:
        for b in seeds:
            if a < b:
                for i in _path(links, a, b):
                    if i not in chosen and len(chosen) < limit:
                        chosen.append(i)
    neighbours = sorted({j for i in seeds for j in links[i]} - set(chosen), key=lambda i: -scores[i])
    for i in neighbours + order:
        if len(chosen) >= limit:
            break
        if i not in chosen:
            chosen.append(i)
    return [schema.tables[i] for i in sorted(chosen)]


def _path(links: dict[int, set[int]], a: int, b: int) -> list[int]:
    """Tables strictly between a and b on a shortest foreign key path."""
    came = {a: a}
    queue = [a]
    for node in queue:
        if node == b:
            break
        for nxt in sorted(links[node]):
            if nxt not in came:
                came[nxt] = node
                queue.append(nxt)
    if b not in came:
        return []
    path, node = [], came[b]
    while node != a:
        path.append(node)
        node = came[node]
    return path
