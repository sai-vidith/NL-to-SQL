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
from pathlib import Path

from nexus.compare import answer_key
from nexus.databases import QueryFailed, connect
from nexus.engine import Attempt, Settings, group

from .generate import load

MAX_ROWS = 100_000


def replay(job: tuple[dict, dict, str]) -> dict:
    """Run the saved queries for one question and work out what each policy would have answered."""
    question, saved, folder = job
    db = connect(str(Path(folder) / question["db_id"] / f"{question['db_id']}.sqlite"))
    gold = set(db.run(question["SQL"], MAX_ROWS, 60).rows)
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

    def right(result) -> bool:
        return result is not None and set(result.rows) == gold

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
        "agreed": bool(readings) and votes / len(used) >= s.agree,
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
    agreed = [r for r in rows if r["agreed"]]
    unsure = [r for r in rows if not r["agreed"]]
    print("\nWhat the app does")
    print(f"  Answers                     {len(agreed)}/{len(rows)} = {100 * len(agreed) / len(rows):.1f}%")
    print("    of those, right          ", share(agreed, "voted"))
    print(f"  Says it is not sure         {len(unsure)}/{len(rows)}")
    print("    leading reading right    ", share(unsure, "voted"))
    print("    right one among the shown", share(unsure, "in_top3"))
    print("\nBy how many versions agreed")
    for tries, votes in sorted({(r["tries"], r["votes"]) for r in rows}, key=lambda t: -t[1] / t[0]):
        print(f"  {votes} of {tries}                     ", share([r for r in rows if (r["tries"], r["votes"]) == (tries, votes)], "voted"))
    good = [r["votes"] / r["tries"] for r in rows if r["voted"]]
    bad = [r["votes"] / r["tries"] for r in rows if not r["voted"]]
    if good and bad:
        auroc = sum((g > b) + 0.5 * (g == b) for g in good for b in bad) / (len(good) * len(bad))
        print(f"\nHow well agreement separates right from wrong (AUROC, 0.5 is a coin flip): {auroc:.2f}")
    print(f"Model calls per question: {sum(r['tries'] for r in rows) / len(rows):.1f} plus fixes")


if __name__ == "__main__":
    main()
