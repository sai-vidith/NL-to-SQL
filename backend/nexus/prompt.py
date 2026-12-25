"""The words sent to the model. The schema comes first so that servers can cache it."""

from __future__ import annotations

import re

_ENGINE = {"sqlite": "SQLite", "postgres": "PostgreSQL"}

_RULES = """You write one {engine} query that answers a question about the database below.

Rules:
- Return exactly the columns the question asks for, in the order it asks, and nothing extra. Asked "which
  shop sold the most", return the shop only, not the amount used to rank it.
- Use only tables and columns that appear in the schema. Copy text values exactly as listed.
- Do not rely on a column marked mostly empty when a join gives the same thing.
- Use real division when a ratio, average or percentage is asked for.
- Leave NULLs out of rankings such as highest or lowest.
- Only SELECT. Never change data.
- Finish with the query in a ```sql block.

Database schema:

{schema}"""


def build(
    engine: str,
    schema_text: str,
    question: str,
    note: str = "",
    examples: list[tuple[str, str]] = (),
    previous: tuple[str, str] | None = None,
) -> list[dict]:
    user = ""
    if examples:
        shown = "\n\n".join(f"Question: {q}\n```sql\n{s}\n```" for q, s in examples)
        user += f"Questions this user has already confirmed, with the right query:\n\n{shown}\n\n"
    if previous:
        user += (
            f"The user's last question was: {previous[0]}\nIt was answered with:\n```sql\n{previous[1]}\n```\n"
            "If the new question builds on it, start from that query. Otherwise ignore it.\n\n"
        )
    user += f"Question: {question}"
    if note:
        user += f"\nNote: {note}"
    return [
        {"role": "system", "content": _RULES.format(engine=_ENGINE[engine], schema=schema_text)},
        {"role": "user", "content": user},
    ]


def review(messages: list[dict], options: list[tuple[str, str]]) -> list[dict]:
    """Ask for a second look at the finished queries. `options` holds each query and the shape of its result.

    Only the shape is sent (row count, column names, whether it came back blank), never the rows.
    """
    shown = "\n\n".join(f"Query {i}\n```sql\n{sql}\n```\nReturned {shape}." for i, (sql, shape) in enumerate(options, 1))
    return messages + [
        {"role": "assistant", "content": shown},
        {
            "role": "user",
            "content": "Check these queries strictly against the question: the right tables and joins, every "
            "condition and no extra ones, the right thing counted, nothing asked for left out. An extra helpful column, "
            "column names, order and rounding do not matter. Do not write a new query. "
            "Reply with two lines and nothing else.\nLine 1: the number of the query that answers the question "
            "exactly, or 0 if none does.\nLine 2: the reason in under 20 plain words.",
        },
    ]


_VERDICT = re.compile(r"^\W*(?:line 1\W+)?(?:query\s*)?(\d)\b[^\n]*\n*(.*)", re.S | re.I)


def read_review(text: str, options: int) -> tuple[int, str] | None:
    """(chosen number, reason), or None when the reply does not follow the format."""
    m = _VERDICT.match(text.strip())
    if not m or int(m.group(1)) > options:
        return None
    reason = re.sub(r"^line 2\W+", "", m.group(2).strip(), flags=re.I)
    return int(m.group(1)), " ".join(reason.split())[:200]


def repair(messages: list[dict], sql: str, problem: str) -> list[dict]:
    return messages + [
        {"role": "assistant", "content": f"```sql\n{sql}\n```"},
        {"role": "user", "content": f"That query failed: {problem}\nWrite a corrected query."},
    ]


_BLOCK = re.compile(r"```(?:sql|sqlite|postgresql|postgres)?\s*\n(.*?)```", re.S | re.I)


def extract_sql(text: str) -> str:
    """The last code block, or the text from the first SELECT or WITH when there is no block."""
    blocks = [b.strip() for b in _BLOCK.findall(text) if b.strip()]
    if blocks:
        return blocks[-1].rstrip(";").strip()
    m = re.search(r"\b(SELECT|WITH)\b.*", text, re.S | re.I)
    return (m.group(0) if m else text).replace("```", "").strip().rstrip(";").strip()
