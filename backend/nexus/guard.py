"""The check every query passes before it reaches the database.

Three layers, each able to stop a bad query alone:
  1. This file: the query must parse as one read-only statement and use only known tables,
     known columns and no function that reads files, sleeps or reaches the network.
  2. databases.py: the connection itself is read-only and has a time limit.
  3. The operator: give Nexus a database user that only has SELECT rights.

A query that does not parse is refused. There is no fallback to searching for keywords.
"""

from __future__ import annotations

import sqlglot
from sqlglot import exp
from sqlglot.errors import OptimizeError, ParseError, TokenError
from sqlglot.optimizer.qualify import qualify

from .schema import Schema


class Refused(Exception):
    """The query was not run. The message is safe to show and to send back to the model."""


# Anything that writes or changes state, wherever it appears in the tree. Postgres allows
# WITH x AS (DELETE ... RETURNING *) SELECT ..., so checking only the top of the tree is not enough.
_WRITES = (
    exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create, exp.Drop, exp.Alter,
    exp.TruncateTable, exp.Command, exp.Into, exp.Set, exp.Pragma, exp.Attach, exp.Detach,
    exp.Copy, exp.Transaction, exp.Commit, exp.Rollback, exp.Use, exp.Lock, exp.Grant,
)  # fmt: skip

_BAD_PREFIXES = ("pg_", "lo_", "dblink", "xp_", "sp_", "query_to_", "table_to_", "database_to_", "schema_to_", "cursor_to_")
_BAD_FUNCTIONS = {
    "load_extension", "readfile", "writefile", "edit", "fts3_tokenizer", "set_config", "current_setting",
    "setval", "nextval", "randomblob", "zeroblob",
}  # fmt: skip


def check(sql: str, schema: Schema, max_rows: int) -> str:
    """Return the query to run, with a row limit applied, or raise Refused."""
    try:
        statements = [s for s in sqlglot.parse(sql, dialect=schema.dialect) if s is not None]
    except (ParseError, TokenError) as e:
        raise Refused(f"The query could not be parsed: {str(e).splitlines()[0]}") from None
    if len(statements) != 1:
        raise Refused(f"Expected one query, got {len(statements)}.")
    tree = statements[0]

    if not isinstance(tree, exp.Query):
        raise Refused("Only SELECT queries are allowed.")
    for node in tree.walk():
        if isinstance(node, _WRITES):
            raise Refused(f"The query tries to change something ({type(node).__name__}).")
        if isinstance(node, exp.Func):
            name = (node.name if isinstance(node, exp.Anonymous) else node.sql_name()).lower()
            if name in _BAD_FUNCTIONS or name.startswith(_BAD_PREFIXES):
                raise Refused(f"The function {name} is not allowed.")

    _check_names(tree, schema)
    return _limit(tree, max_rows).sql(dialect=schema.dialect)


def _check_names(tree: exp.Expression, schema: Schema) -> None:
    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    for t in tree.find_all(exp.Table):
        if t.args.get("db") and t.args["db"].name.lower() not in ("public", "main"):
            raise Refused(f"The table {t.sql()} is outside this database.")
        if not t.name:  # a table function such as generate_series(...)
            continue
        if t.name.lower() not in ctes and schema.table(t.name) is None:
            raise Refused(f"There is no table called {t.name}.")
    try:
        qualify(
            tree.copy(),
            dialect=schema.dialect,
            schema=schema.as_mapping(),
            expand_stars=False,
            quote_identifiers=False,
            validate_qualify_columns=True,
        )
    except OptimizeError as e:
        text = str(e).splitlines()[0]
        # Only refuse when a name is truly missing. sqlglot is stricter than the databases about
        # some legal queries, and those should be left for the database to judge.
        for col in tree.find_all(exp.Column):
            if not _known_column(col.name, tree, schema):
                raise Refused(f"There is no column called {col.name}. {text}") from None


def _known_column(name: str, tree: exp.Expression, schema: Schema) -> bool:
    name = name.lower()
    if name in ("rowid", "*", ""):
        return True
    if any(t.column(name) for t in schema.tables):
        return True
    if any(a.alias.lower() == name for a in tree.find_all(exp.Alias)):
        return True
    return any(name == c.name.lower() for ta in tree.find_all(exp.TableAlias) for c in ta.columns)


def _limit(tree: exp.Query, max_rows: int) -> exp.Query:
    """Fetch one row more than we show, so we can say when a result was cut short."""
    limit = tree.args.get("limit")
    if isinstance(limit, exp.Limit) and isinstance(limit.expression, exp.Literal):
        if limit.expression.is_int and int(limit.expression.this) <= max_rows:
            return tree
    elif limit is not None:
        return tree  # LIMIT with an expression, or FETCH FIRST; the fetch itself is capped too
    if limit is not None and tree.args.get("offset"):
        return tree
    return tree.limit(max_rows + 1)
