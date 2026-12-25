"""Question in, answer out, with an honest label on it.

The model writes the query several times. Every version is checked and run, and versions that
return the same answer are counted together. The model then reviews the finished queries against
the question. When most versions agree and the review picks the same answer, that is the answer.
Otherwise Nexus says it is not sure and shows the leading readings instead of quietly picking one.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from . import prompt
from .compare import answer_key, is_blank
from .databases import Database, QueryFailed, Result
from .guard import Refused, check
from .llm import Model, ModelError
from .schema import Schema, pick_tables, render


@dataclass
class Settings:
    first_round: int = 3  # versions written at once
    second_round: int = 2  # written only when the first round does not fully agree
    agree: float = 0.6  # share of versions that must match to call it an answer
    temperature: float = 0.7
    max_tables: int = 12
    max_rows: int = 1000
    timeout: float = 10.0


@dataclass
class Attempt:
    sql: str = ""
    result: Result | None = None
    key: str = ""
    problems: list[str] = field(default_factory=list)  # one entry per failed try
    model_down: bool = False


@dataclass
class Reading:
    sql: str
    result: Result
    votes: int


@dataclass
class Outcome:
    status: str  # "agreed", "unsure" or "failed"
    readings: list[Reading]
    attempts: list[Attempt]
    tables: list[str]
    message: str = ""
    review: tuple[int, str] | None = None  # the reading the review chose (0 for none) and why


Tell = Callable[[dict], Awaitable[None]]


async def _quiet(_: dict) -> None:
    pass


async def write_and_run(
    model: Model, db: Database, schema: Schema, messages: list[dict], temperature: float, s: Settings, draft: str = ""
) -> Attempt:
    """One version: write, check, run, and let the model fix a failure once.

    `draft` is a first reply the caller already has; the benchmark uses it to batch requests.
    """
    attempt = Attempt()
    for _ in range(2):
        try:
            text, draft = draft or await model.chat(messages, temperature), ""
        except ModelError as e:
            attempt.problems.append(str(e))
            attempt.model_down = True
            return attempt
        attempt.sql = prompt.extract_sql(text)
        try:
            safe = check(attempt.sql, schema, s.max_rows)
            attempt.result = await asyncio.to_thread(db.run, safe, s.max_rows, s.timeout)
            attempt.key = answer_key(attempt.result)
            return attempt
        except (Refused, QueryFailed) as e:
            attempt.problems.append(str(e))
            messages = prompt.repair(messages, attempt.sql, str(e))
    return attempt


def group(attempts: list[Attempt]) -> list[Reading]:
    """Count matching answers. Ties go to an answer that is not blank, then to the earliest."""
    groups: dict[str, list[Attempt]] = {}
    for a in attempts:
        if a.result is not None:
            groups.setdefault(a.key, []).append(a)
    ranked = sorted(groups.values(), key=lambda g: (-len(g), is_blank(g[0].result)))
    return [Reading(g[0].sql, g[0].result, len(g)) for g in ranked]


def shape(result: Result) -> str:
    n = len(result.rows)
    rows = f"more than {n} rows" if result.truncated else "1 row" if n == 1 else f"{n} rows"
    blank = ", all of it NULL" if n and is_blank(result) else ""
    return f"{rows} with columns {', '.join(result.columns)}{blank}"


async def look_again(model: Model, messages: list[dict], readings: list[Reading]) -> tuple[int, str] | None:
    options = [(r.sql, shape(r.result)) for r in readings[:3]]
    try:
        return prompt.read_review(await model.chat(prompt.review(messages, options), 0.0), len(options))
    except ModelError:
        return None  # the answer still stands on the vote


async def ask(
    model: Model,
    db: Database,
    schema: Schema,
    question: str,
    settings: Settings | None = None,
    note: str = "",
    examples: list[tuple[str, str]] = (),
    previous: tuple[str, str] | None = None,
    tell: Tell = _quiet,
) -> Outcome:
    s = settings or Settings()
    tables = pick_tables(schema, question, s.max_tables)
    names = [t.name for t in tables]
    await tell({"step": "tables", "tables": names, "of": len(schema.tables)})
    messages = prompt.build(schema.dialect, render(schema, tables), question, note, examples, previous)
    attempts: list[Attempt] = []
    finished = 0

    async def one(temperature: float) -> Attempt:
        nonlocal finished
        a = await write_and_run(model, db, schema, messages, temperature, s)
        finished += 1
        await tell({"step": "attempt", "done": finished, "ok": a.result is not None, "problems": a.problems})
        return a

    # The first version is written at temperature 0, the model's single best guess. Versions are kept
    # in the order they were asked for, not the order they finished, so ties always break the same way.
    attempts += await asyncio.gather(*(one(0.0 if i == 0 else s.temperature) for i in range(s.first_round)))
    readings = group(attempts)
    if not (readings and readings[0].votes == len(attempts)) and not all(a.model_down for a in attempts):
        await tell({"step": "more"})
        attempts += await asyncio.gather(*(one(s.temperature) for _ in range(s.second_round)))
        readings = group(attempts)

    if not readings:
        last = attempts[-1].problems[-1] if attempts and attempts[-1].problems else ""
        return Outcome("failed", [], attempts, names, last)
    await tell({"step": "review"})
    review = await look_again(model, messages, readings)
    return Outcome(verdict(readings, len(attempts), review, s), readings, attempts, names, review=review)


def verdict(readings: list[Reading], tries: int, review: tuple[int, str] | None, s: Settings) -> str:
    agreed = readings[0].votes / tries >= s.agree
    return "agreed" if agreed and (review is None or review[0] == 1) else "unsure"
