"""Read-only connections. Each call opens its own short-lived connection."""

from __future__ import annotations

import datetime as dt
import decimal
import math
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from .schema import Column, ForeignKey, Schema, Table

MAX_VALUES = 12  # a text column with at most this many distinct values has all of them listed
MAX_VALUE_LENGTH = 40
SAMPLE_ROWS = 20_000  # look at the first rows only, so that opening a very large table stays quick


class QueryFailed(Exception):
    """The database rejected or stopped the query. The message goes back to the model."""


@dataclass
class Result:
    columns: list[str]
    rows: list[tuple]
    truncated: bool = False
    ms: float = 0.0
    kinds: list[str] = field(default_factory=list)


class Database(Protocol):
    dialect: str

    def read_schema(self) -> Schema: ...
    def run(self, sql: str, max_rows: int, timeout: float) -> Result: ...


def connect(url: str) -> Database:
    if url.startswith(("postgres://", "postgresql://")):
        return Postgres(url)
    return SQLite(url.removeprefix("sqlite:///"))


def plain(value: Any) -> Any:
    """Turn a database value into something JSON can hold."""
    if isinstance(value, decimal.Decimal):
        value = float(value) if value % 1 else int(value)
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (dt.date, dt.datetime, dt.time)):
        return value.isoformat()
    if isinstance(value, (bytes, memoryview)):
        return f"<{len(bytes(value))} bytes>"
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return str(value)


def _shorten(values: list[Any]) -> list[str]:
    return [str(v) for v in values if v is not None and 0 < len(str(v)) <= MAX_VALUE_LENGTH]


class SQLite:
    dialect = "sqlite"

    def __init__(self, path: str) -> None:
        self.path = Path(path).resolve()
        if not self.path.is_file():
            raise FileNotFoundError(f"No SQLite file at {self.path}")

    def _open(self) -> sqlite3.Connection:
        con = sqlite3.connect(f"{self.path.as_uri()}?mode=ro", uri=True, check_same_thread=False)
        con.text_factory = lambda b: b.decode("utf-8", "replace")
        con.execute("PRAGMA query_only = ON")
        return con

    @staticmethod
    def _authorise(action: int, *_: Any) -> int:
        allowed = (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE)
        return sqlite3.SQLITE_OK if action in allowed else sqlite3.SQLITE_DENY

    def run(self, sql: str, max_rows: int, timeout: float) -> Result:
        con = self._open()
        try:
            con.set_authorizer(self._authorise)
            con.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 20_000_000)  # one value cannot fill the memory
            start = time.perf_counter()
            con.set_progress_handler(lambda: time.perf_counter() - start > timeout, 20_000)
            cur = con.execute(sql)
            rows = cur.fetchmany(max_rows + 1)
            ms = (time.perf_counter() - start) * 1000
            columns = [d[0] for d in cur.description or []]
            return Result(columns, rows[:max_rows], len(rows) > max_rows, ms)
        except sqlite3.OperationalError as e:
            if "interrupted" in str(e):
                raise QueryFailed(f"The query ran for more than {timeout:g} seconds and was stopped.") from None
            raise QueryFailed(str(e)) from None
        except (sqlite3.Error, sqlite3.Warning, OverflowError) as e:
            raise QueryFailed(str(e)) from None
        finally:
            con.close()

    def read_schema(self) -> Schema:
        con = self._open()
        try:
            names = [
                r[0]
                for r in con.execute(
                    "SELECT name FROM sqlite_master WHERE type IN ('table', 'view') "
                    "AND name NOT LIKE 'sqlite_%' ORDER BY rowid"
                )
            ]
            tables = [self._table(con, n) for n in names]
        finally:
            con.close()
        # A foreign key may leave out the column it points to, meaning the primary key.
        by_name = {t.name.lower(): t for t in tables}
        for t in tables:
            for f in t.foreign_keys:
                if not f.ref_column and (ref := by_name.get(f.ref_table.lower())):
                    f.ref_column = next((c.name for c in ref.columns if c.pk), "rowid")
        return Schema("sqlite", tables)

    def _table(self, con: sqlite3.Connection, name: str) -> Table:
        q = '"' + name.replace('"', '""') + '"'
        info = con.execute(f"PRAGMA table_info({q})").fetchall()
        single_pk = sum(1 for r in info if r[5]) == 1
        cols = [Column(r[1], (r[2] or "").upper(), pk=bool(r[5]) and single_pk) for r in info]
        fks = [ForeignKey(r[3], r[2], r[4] or "") for r in con.execute(f"PRAGMA foreign_key_list({q})")]
        rows = con.execute(f"SELECT count(*) FROM {q}").fetchone()[0]
        keys = {f.column.lower() for f in fks}
        self._empty_shares(con, q, cols)
        for c in cols:
            if c.pk or c.name.lower() in keys or not any(k in c.type for k in ("CHAR", "TEXT", "CLOB")) and c.type:
                continue
            cq = '"' + c.name.replace('"', '""') + '"'
            sample = f"(SELECT {cq} AS v FROM {q} LIMIT {SAMPLE_ROWS})"
            found = con.execute(
                f"SELECT v FROM {sample} WHERE v IS NOT NULL GROUP BY v ORDER BY count(*) DESC, v LIMIT {MAX_VALUES + 1}"
            ).fetchall()
            values = _shorten([r[0] for r in found])
            if len(found) <= MAX_VALUES:
                c.values, c.values_complete = values, rows <= SAMPLE_ROWS and len(values) == len(found)
            else:
                c.values = values[:3]
        return Table(name, cols, fks, rows)


    @staticmethod
    def _empty_shares(con: sqlite3.Connection, table: str, cols: list[Column]) -> None:
        # In groups, because SQLite limits how many columns one query may return.
        for i in range(0, len(cols), 500):
            group = cols[i : i + 500]
            names = ['"' + c.name.replace('"', '""') + '"' for c in group]
            counts = ", ".join(f"count(NULLIF({n}, ''))" for n in names)
            total, *filled = con.execute(f"SELECT count(*), {counts} FROM (SELECT * FROM {table} LIMIT {SAMPLE_ROWS})").fetchone()
            for c, n in zip(group, filled):
                c.empty = 1 - n / total if total else 0.0


class Postgres:
    dialect = "postgres"

    def __init__(self, url: str) -> None:
        self.url = url

    def _open(self, timeout: float):
        import psycopg

        try:
            con = psycopg.connect(self.url, connect_timeout=10)
        except psycopg.Error as e:
            raise QueryFailed(f"Could not connect to the database: {type(e).__name__}") from None
        con.read_only = True
        con.execute("SELECT set_config('statement_timeout', %s, true)", (str(int(timeout * 1000)),))
        return con

    def run(self, sql: str, max_rows: int, timeout: float) -> Result:
        import psycopg

        con = self._open(timeout)
        try:
            start = time.perf_counter()
            cur = con.execute(sql.encode())  # bytes and no parameters: % signs are left alone
            rows = cur.fetchmany(max_rows + 1)
            ms = (time.perf_counter() - start) * 1000
            columns = [d.name for d in cur.description or []]
            return Result(columns, rows[:max_rows], len(rows) > max_rows, ms)
        except psycopg.errors.QueryCanceled:
            raise QueryFailed(f"The query ran for more than {timeout:g} seconds and was stopped.") from None
        except psycopg.Error as e:
            raise QueryFailed(str(e).splitlines()[0] if str(e) else type(e).__name__) from None
        finally:
            con.rollback()
            con.close()

    def read_schema(self) -> Schema:
        con = self._open(30)
        try:
            tables: dict[str, Table] = {}
            text_columns: set[tuple[str, str]] = set()
            for name, comment, rows in con.execute(
                "SELECT c.relname, obj_description(c.oid), c.reltuples::bigint FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm') "
                "AND NOT c.relispartition ORDER BY c.oid"
            ).fetchall():
                tables[name] = Table(name, [], rows=rows if rows >= 0 else None, comment=comment or "")
            for table, column, kind, comment, pk, textual in con.execute(
                "SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod), "
                "col_description(c.oid, a.attnum), COALESCE(i.indnkeyatts = 1 AND a.attnum = i.indkey[0], false), "
                "ty.typcategory IN ('S', 'E') "
                "FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid JOIN pg_type ty ON ty.oid = a.atttypid "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "LEFT JOIN pg_index i ON i.indrelid = c.oid AND i.indisprimary "
                "WHERE n.nspname = 'public' AND a.attnum > 0 AND NOT a.attisdropped ORDER BY c.oid, a.attnum"
            ).fetchall():
                if table in tables:
                    tables[table].columns.append(Column(column, kind.upper(), pk=pk, comment=comment or ""))
                    if textual:  # text and enum types
                        text_columns.add((table, column))
            for table, column, ref_table, ref_column in con.execute(
                "SELECT c.relname, a.attname, r.relname, ra.attname FROM pg_constraint k "
                "JOIN pg_class c ON c.oid = k.conrelid JOIN pg_class r ON r.oid = k.confrelid "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "CROSS JOIN LATERAL unnest(k.conkey, k.confkey) AS u(a, b) "
                "JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = u.a "
                "JOIN pg_attribute ra ON ra.attrelid = r.oid AND ra.attnum = u.b "
                "WHERE k.contype = 'f' AND n.nspname = 'public'"
            ).fetchall():
                if table in tables:
                    tables[table].foreign_keys.append(ForeignKey(column, ref_table, ref_column))
            self._values(con, tables, text_columns)
            return Schema("postgres", list(tables.values()))
        finally:
            con.rollback()
            con.close()

    def _values(self, con, tables: dict[str, Table], text_columns: set[tuple[str, str]]) -> None:
        from psycopg import sql as s

        for t in tables.values():
            keys = {f.column for f in t.foreign_keys}
            if t.columns:
                counts = s.SQL(", ").join(s.SQL("count({})").format(s.Identifier(c.name)) for c in t.columns)
                total, *filled = con.execute(
                    s.SQL("SELECT count(*), {} FROM (SELECT * FROM {} LIMIT {}) x").format(
                        counts, s.Identifier(t.name), s.Literal(SAMPLE_ROWS)
                    )
                ).fetchone()
                for c, n in zip(t.columns, filled):
                    c.empty = 1 - n / total if total else 0.0
            for c in t.columns:
                if c.pk or c.name in keys or (t.name, c.name) not in text_columns:
                    continue
                found = con.execute(
                    s.SQL(
                        "SELECT v::text FROM (SELECT {c} AS v FROM {t} LIMIT {m}) x WHERE v IS NOT NULL "
                        "GROUP BY v ORDER BY count(*) DESC, v::text LIMIT {n}"
                    ).format(c=s.Identifier(c.name), t=s.Identifier(t.name), n=s.Literal(MAX_VALUES + 1), m=s.Literal(SAMPLE_ROWS))
                ).fetchall()
                values = _shorten([r[0] for r in found])
                if len(found) <= MAX_VALUES:
                    c.values = values
                    c.values_complete = (t.rows or 0) <= SAMPLE_ROWS and len(values) == len(found)
                else:
                    c.values = values[:3]
