"""Repeat only the review step on saved queries, to measure a change in its wording.

    python -m bench.review --questions dev.json --databases dev_databases \
        --url http://localhost:8080/v1 --model my-model runs/before.jsonl runs/after.jsonl
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path

from nexus import prompt
from nexus.databases import connect
from nexus.engine import Settings, group, look_again
from nexus.llm import Model
from nexus.schema import pick_tables, render

from .generate import load
from .score import rerun


async def main() -> None:
    p = argparse.ArgumentParser()
    for name in ("questions", "databases", "url", "model"):
        p.add_argument(f"--{name}", required=True)
    p.add_argument("--extra", default="{}")
    p.add_argument("before")
    p.add_argument("after")
    a = p.parse_args()
    model = Model(a.url, a.model, os.getenv("LLM_API_KEY", ""), timeout=900, extra=json.loads(a.extra))
    questions = {q["question_id"]: q for q in load(a.questions)}
    out = Path(a.after)
    done = {r["question_id"] for r in load(a.after)} if out.exists() else set()
    opened: dict[str, tuple] = {}
    for saved in load(a.before):
        q = questions[saved["question_id"]]
        if q["question_id"] in done:
            continue
        if q["db_id"] not in opened:
            db = connect(str(Path(a.databases) / q["db_id"] / f"{q['db_id']}.sqlite"))
            opened[q["db_id"]] = (db, db.read_schema())
        db, schema = opened[q["db_id"]]
        readings = group(rerun(db, saved))
        tables = pick_tables(schema, q["question"], Settings().max_tables)
        messages = prompt.build(schema.dialect, render(schema, tables), q["question"], q.get("evidence") or "")
        saved["review"] = await look_again(model, messages, readings) if readings else None
        with out.open("a") as f:
            f.write(json.dumps(saved) + "\n")
        print(q["question_id"], saved["review"], flush=True)


if __name__ == "__main__":
    asyncio.run(main())
