"""Score the queries saved by generate.py.

    python -m bench.score --questions dev.json --databases dev_databases runs/my-model.jsonl

A query is right when it returns the same set of rows as the benchmark's own query, which is
BIRD's rule for execution accuracy. Everything else here replays the app's own voting code on
the saved queries, so the numbers describe what the app would have done.
"""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from itertools import combinations
from pathlib import Path

from nexus.compare import answer_key
from nexus.databases import QueryFailed, connect
from nexus.engine import Attempt, Settings, group, verdict

from .generate import load

MAX_ROWS = 100_000


def rerun(db, saved: dict) -> list[Attempt]:
    """Run the saved queries again, so that only the SQL has to be kept on disk."""
    attempts, seen = [], {}
    for a in saved["attempts"]:
        attempt = Attempt(sql=a["sql"], problems=a["problems"])
        if a["ok"]:
            if a["sql"] not in seen:
                try:
                    r = db.run(a["sql"], MAX_ROWS, 60)
                    seen[a["sql"]] = (r, answer_key(r))
                except QueryFailed:
                    seen[a["sql"]] = (None, "")
            attempt.result, attempt.key = seen[a["sql"]]
        attempts.append(attempt)
    return attempts


def replay(job: tuple[dict, dict, str]) -> dict:
    """Run the saved queries for one question and work out what each policy would have answered."""
    question, saved, folder = job
    db = connect(str(Path(folder) / question["db_id"] / f"{question['db_id']}.sqlite"))
    gold = set(db.run(question["SQL"], MAX_ROWS, 60).rows)
    attempts = rerun(db, saved)

    def right(result) -> bool:
        return result is not None and set(result.rows) == gold

    def holds(result) -> bool:
        """The right answer is there, possibly beside extra columns such as the number used to rank."""
        if result is None or not gold:
            return right(result)
        width = len(next(iter(gold)))
        extra = len(result.columns) - width
        if not 0 <= extra <= 3:
            return False
        rows = result.rows
        return any({tuple(r[i] for i in pick) for r in rows} == gold for pick in combinations(range(len(result.columns)), width))

    s = Settings()
    used = attempts[: s.first_round]
    readings = group(used)
    if not readings or readings[0].votes < len(used):
        used = attempts
        readings = group(used)
    votes = readings[0].votes if readings else 0
    return {
        "question_id": question["question_id"],
        "difficulty": question["difficulty"],
        "first_draft": right(attempts[0].result) and not attempts[0].problems,
        "one_try": right(attempts[0].result),
        "voted": bool(readings) and right(readings[0].result),
        "votes": votes,
        "tries": len(used),
        "voted_holds": bool(readings) and holds(readings[0].result),
        "review": saved["review"][0] if saved.get("review") else None,
        "by_vote": bool(readings) and votes / len(used) >= s.agree,
        "agreed": bool(readings) and verdict(readings, len(used), saved.get("review"), s) == "agreed",
        "in_top3": any(right(r.result) for r in readings[:3]),
    }


def share(rows: list[dict], key: str) -> str:
    n = sum(r[key] for r in rows)
    return f"{n}/{len(rows)} = {100 * n / len(rows):.1f}%" if rows else "none"


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--questions", required=True)
    p.add_argument("--databases", required=True)
    p.add_argument("--out", help="write one line per question here")
    p.add_argument("--workers", type=int, default=2)
    p.add_argument("run")
    a = p.parse_args()
    questions = {q["question_id"]: q for q in load(a.questions)}
    jobs = [(questions[r["question_id"]], r, a.databases) for r in load(a.run)]
    with ProcessPoolExecutor(a.workers) as pool:
        rows = list(pool.map(replay, jobs))
    if a.out:
        Path(a.out).write_text("".join(json.dumps(r) + "\n" for r in rows))

    print(f"Questions: {len(rows)}\n")
    print("Always answering")
    print("  First draft, no checks     ", share(rows, "first_draft"))
    print("  One try, with one fix      ", share(rows, "one_try"))
    print("  Voting over 3 to 5 versions", share(rows, "voted"))
    for level in ("simple", "moderate", "challenging"):
        print(f"    {level:<24} ", share([r for r in rows if r["difficulty"] == level], "voted"))
    print("    allowing extra columns   ", share(rows, "voted_holds"))

    def policy(name: str, key: str) -> None:
        yes, no = [r for r in rows if r[key]], [r for r in rows if not r[key]]
        print(f"\n{name}")
        print("  Gives an answer            ", share(rows, key))
        print("    right                    ", share(yes, "voted"))
        print("    allowing extra columns   ", share(yes, "voted_holds"))
        print(f"  Says it is not sure         {len(no)}")
        print("    would have been right    ", share(no, "voted"))
        print("    right one among the shown", share(no, "in_top3"))

    policy("Vote only", "by_vote")
    policy("Vote and review (what the app does)", "agreed")
    print(f"\nModel calls per question: {sum(r['tries'] + 1 for r in rows) / len(rows):.1f} plus fixes")


if __name__ == "__main__":
    main()
