"""Ask each benchmark question the way the app does, and save every query that was written.

Scoring is a separate step (score.py), so changing a rule never means asking the model again.
Safe to stop and restart: finished questions are skipped.

    python -m bench.generate --questions dev.json --databases dev_databases \
        --url http://localhost:8080/v1 --model my-model --out runs/my-model.jsonl
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
from pathlib import Path

import httpx

from nexus import prompt
from nexus.databases import connect
from nexus.engine import Attempt, Settings, group, look_again, write_and_run
from nexus.llm import Model
from nexus.schema import pick_tables, render


def load(path: str) -> list[dict]:
    text = Path(path).read_text()
    return json.loads(text) if text.lstrip().startswith("[") else [json.loads(x) for x in text.splitlines()]


async def batch(model: Model, messages: list[dict], temperature: float, n: int) -> list[str]:
    if n == 0:
        return []
    body = {"model": model.name, "messages": messages, "temperature": temperature, "n": n, **(model.extra or {})}
    async with httpx.AsyncClient(timeout=model.timeout) as http:
        r = await http.post(f"{model.base_url}/chat/completions", json=body)
        r.raise_for_status()
        return [c["message"].get("content") or "" for c in r.json()["choices"]]


async def main() -> None:
    p = argparse.ArgumentParser()
    for name in ("questions", "databases", "url", "model", "out"):
        p.add_argument(f"--{name}", required=True)
    p.add_argument("--parallel", type=int, default=1, help="questions at a time")
    p.add_argument("--every", type=int, default=1, help="use every Nth question of each database")
    p.add_argument("--offset", type=int, default=0, help="where --every starts counting")
    p.add_argument("--batch", action="store_true", help="ask for a round in one request (llama.cpp and vLLM)")
    p.add_argument("--extra", default="{}", help='extra request fields as JSON, e.g. {"reasoning_effort":"low"}')
    a = p.parse_args()

    model = Model(a.url, a.model, os.getenv("LLM_API_KEY", ""), timeout=900, extra=json.loads(a.extra))
    s = Settings(timeout=30, max_rows=100_000)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    done = {json.loads(line)["question_id"] for line in out.open()} if out.exists() else set()

    # Grouped by database so that a server can reuse the part of the prompt that holds the schema.
    by_db: dict[str, list[dict]] = {}
    for q in load(a.questions):
        by_db.setdefault(q["db_id"], []).append(q)
    todo = [q for name in sorted(by_db) for q in by_db[name][a.offset :: a.every] if q["question_id"] not in done]
    opened: dict[str, tuple] = {}
    gate = asyncio.Semaphore(a.parallel)
    start, count = time.time(), 0

    async def one(q: dict) -> None:
        nonlocal count
        async with gate:
            if q["db_id"] not in opened:
                db = connect(str(Path(a.databases) / q["db_id"] / f"{q['db_id']}.sqlite"))
                opened[q["db_id"]] = (db, db.read_schema())
            db, schema = opened[q["db_id"]]
            tables = pick_tables(schema, q["question"], s.max_tables)
            messages = prompt.build(schema.dialect, render(schema, tables), q["question"], q.get("evidence") or "")
            t = time.time()

            async def versions(first: int, count: int) -> list[Attempt]:
                """Versions `first` to `first + count`; version 0 is the one written at temperature 0."""
                cold = 1 if first == 0 else 0
                drafts = [""] * count
                if a.batch:
                    drafts = await batch(model, messages, 0.0, cold) + await batch(model, messages, s.temperature, count - cold)
                heat = [0.0] * cold + [s.temperature] * (count - cold)
                return await asyncio.gather(
                    *(write_and_run(model, db, schema, messages, h, s, d) for h, d in zip(heat, drafts))
                )

            # The same two rounds as the app: more versions only when the first ones disagree.
            tries = await versions(0, s.first_round)
            best = group(tries)
            if not best or best[0].votes < len(tries):
                tries += await versions(len(tries), s.second_round)
                best = group(tries)
            review = await look_again(model, messages, best) if best else None
            if any(x.model_down for x in tries):
                print(q["question_id"], "skipped, model error:", tries[0].problems, flush=True)
                return
            row = {
                "question_id": q["question_id"],
                "db_id": q["db_id"],
                "seconds": round(time.time() - t, 1),
                "tables": [x.name for x in tables],
                "review": review,
                "attempts": [{"sql": x.sql, "ok": x.result is not None, "problems": x.problems} for x in tries],
            }
            with out.open("a") as f:
                f.write(json.dumps(row) + "\n")
            count += 1
            print(f"{count}/{len(todo)}  {time.time() - start:.0f}s", flush=True)

    await asyncio.gather(*(one(q) for q in todo))


if __name__ == "__main__":
    asyncio.run(main())
