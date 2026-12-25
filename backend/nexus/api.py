"""The web API. `create_app` takes a Config, so tests can start a clean copy."""

from __future__ import annotations

import asyncio
import json
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from fastapi import Depends, FastAPI, Header, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import charts, sample, uploads
from .config import Config, load
from .databases import Database, QueryFailed, Result, connect, plain
from .engine import Outcome, Settings, ask
from .explain import describe, differences
from .guard import Refused, check
from .schema import Schema
from .store import Store

SAMPLE = "Sample shop"
# Written by hand for the sample shop, so the first screen works before a model key is set.
STARTERS = {
    "Revenue by month, counting only completed payments": (
        "SELECT strftime('%Y-%m', paid_on) AS month, round(sum(amount)) AS revenue "
        "FROM payments WHERE status = 'Completed' GROUP BY month ORDER BY month"
    ),
    "Which five cities have the most customers?": (
        "SELECT city, count(*) AS customers FROM customers WHERE city IS NOT NULL "
        "GROUP BY city ORDER BY customers DESC LIMIT 5"
    ),
    "Which products have never been ordered?": (
        "SELECT name, category FROM products WHERE id NOT IN (SELECT product_id FROM order_items)"
    ),
}


@dataclass
class Source:
    name: str
    db: Database
    schema: Schema
    uploaded: bool = False


class Previous(BaseModel):
    question: str = Field(max_length=1000)
    sql: str = Field(max_length=20_000)


class Ask(BaseModel):
    question: str = Field(min_length=3, max_length=1000)
    previous: Previous | None = None


class Query(BaseModel):
    sql: str = Field(min_length=1, max_length=20_000)


class Confirm(Query):
    question: str = Field(min_length=3, max_length=1000)


class Question(BaseModel):
    question: str = Field(min_length=3, max_length=1000)


def result_json(r: Result) -> dict:
    return {
        "columns": r.columns,
        "rows": [[plain(v) for v in row] for row in r.rows],
        "truncated": r.truncated,
        "ms": round(r.ms, 1),
        "chart": charts.pick(r),
    }


def reading_json(sql: str, result: Result, votes: int, dialect: str) -> dict:
    return {"sql": sql, "votes": votes, "explains": describe(sql, dialect), "result": result_json(result)}


def create_app(config: Config) -> FastAPI:
    settings = Settings()
    store = Store(config.data / "nexus.sqlite")
    sources: dict[str, Source] = {}
    problems: dict[str, str] = {}

    def open_all() -> None:
        shop = config.data / "sample_shop.sqlite"
        if not shop.exists():
            sample.build(shop)
        for q, s in STARTERS.items():
            store.confirm(SAMPLE, q, s)
        wanted = {SAMPLE: f"sqlite:///{shop}", **config.databases}
        for name, url in wanted.items():
            try:
                db = connect(url)
                sources[name] = Source(name, db, db.read_schema())
            except (OSError, QueryFailed) as e:
                problems[name] = str(e)
        for path in sorted((config.data / "uploads").glob("*.sqlite")):
            db = connect(str(path))
            sources[path.stem] = Source(path.stem, db, db.read_schema(), uploaded=True)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        await asyncio.to_thread(open_all)
        yield

    def signed_in(authorization: str = Header("")) -> None:
        given = authorization.removeprefix("Bearer ")
        if config.password and not secrets.compare_digest(given.encode(), config.password.encode()):
            raise HTTPException(401, "Wrong or missing password.")

    def source(name: str) -> Source:
        if name not in sources:
            raise HTTPException(404, f"No database called {name}.")
        return sources[name]

    async def run(src: Source, sql: str) -> Result:
        safe = check(sql, src.schema, settings.max_rows)
        return await asyncio.to_thread(src.db.run, safe, settings.max_rows, settings.timeout)

    app = FastAPI(title="Nexus", lifespan=lifespan)
    guarded = [Depends(signed_in)]

    @app.get("/api/status")
    def status() -> dict:
        return {
            "model": config.model.name if config.model else None,
            "needs_password": bool(config.password),
            "uploads": config.allow_uploads,
        }

    @app.get("/api/databases", dependencies=guarded)
    def databases() -> dict:
        return {
            "databases": [
                {"name": s.name, "engine": s.schema.dialect, "tables": len(s.schema.tables), "uploaded": s.uploaded}
                for s in sources.values()
            ],
            "problems": problems,
        }

    @app.post("/api/databases", dependencies=guarded, status_code=201)
    async def upload(file: UploadFile) -> dict:
        if not config.allow_uploads:
            raise HTTPException(403, "Uploads are turned off.")
        raw = await file.read(uploads.MAX_BYTES + 1)
        try:
            path = await asyncio.to_thread(uploads.save, raw, file.filename or "data", config.data / "uploads")
        except uploads.BadFile as e:
            raise HTTPException(400, str(e)) from None
        db = connect(str(path))
        sources[path.stem] = Source(path.stem, db, await asyncio.to_thread(db.read_schema), uploaded=True)
        return {"name": path.stem}

    @app.get("/api/databases/{name}", dependencies=guarded)
    async def details(name: str) -> dict:
        src = source(name)
        src.schema = await asyncio.to_thread(src.db.read_schema)  # picks up tables added since the last look
        return {
            "name": name,
            "engine": src.schema.dialect,
            "starters": list(STARTERS) if name == SAMPLE else [],
            "tables": [
                {
                    "name": t.name,
                    "rows": t.rows,
                    "columns": [{"name": c.name, "type": c.type, "pk": c.pk, "values": c.values} for c in t.columns],
                    "links": [{"column": f.column, "to": f"{f.ref_table}.{f.ref_column}"} for f in t.foreign_keys],
                }
                for t in src.schema.tables
            ],
        }

    def outcome_json(src: Source, question: str, out: Outcome) -> dict:
        shown = out.readings[: 1 if out.status == "agreed" else 3]
        readings = [reading_json(r.sql, r.result, r.votes, src.schema.dialect) for r in shown]
        for r in readings[1:]:
            r["differs_in"] = differences(readings[0]["explains"], r["explains"])
        best = out.readings[0] if out.readings else None
        votes, tries = (best.votes if best else 0), len(out.attempts)
        store.add_question(src.name, question, out.status, best.sql if best else None, votes, tries)
        return {
            "type": "answer",
            "status": out.status,
            "question": question,
            "readings": readings,
            "tries": tries,
            "tables": out.tables,
            "message": out.message,
            "review": {"picked": out.review[0], "reason": out.review[1]} if out.review else None,
        }

    @app.post("/api/databases/{name}/ask", dependencies=guarded)
    async def ask_question(name: str, body: Ask) -> StreamingResponse:
        src = source(name)
        question = body.question.strip()

        async def work(send) -> None:
            known = store.confirmed(name, question)
            if known:
                try:
                    result = await run(src, known)
                except (Refused, QueryFailed):
                    pass  # the database has changed since it was confirmed, so write it again
                else:
                    store.add_question(name, question, "confirmed", known, 1, 1)
                    reading = reading_json(known, result, 1, src.schema.dialect)
                    await send({"type": "answer", "status": "confirmed", "question": question, "readings": [reading],
                                "tries": 1, "tables": [], "message": "", "review": None})  # fmt: skip
                    return
            if config.model is None:
                await send({"type": "error", "message": "No AI model is set up yet. Add GROQ_API_KEY to backend/.env and restart. The sample questions work without one."})  # fmt: skip
                return
            previous = (body.previous.question, body.previous.sql) if body.previous else None
            out = await ask(
                config.model, src.db, src.schema, question, settings,
                examples=store.similar(name, question), previous=previous,
                tell=lambda e: send({"type": "progress", **e}),
            )  # fmt: skip
            await send(outcome_json(src, question, out))

        return StreamingResponse(events(work), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    @app.post("/api/databases/{name}/run", dependencies=guarded)
    async def run_query(name: str, body: Query) -> dict:
        src = source(name)
        try:
            result = await run(src, body.sql)
        except (Refused, QueryFailed) as e:
            raise HTTPException(400, str(e)) from None
        return reading_json(body.sql, result, 1, src.schema.dialect)

    @app.post("/api/databases/{name}/confirm", dependencies=guarded, status_code=204)
    async def confirm(name: str, body: Confirm) -> None:
        src = source(name)
        try:
            await run(src, body.sql)
        except (Refused, QueryFailed) as e:
            raise HTTPException(400, str(e)) from None
        store.confirm(name, body.question.strip(), body.sql)

    @app.post("/api/databases/{name}/unconfirm", dependencies=guarded, status_code=204)
    def unconfirm(name: str, body: Question) -> None:
        source(name)
        store.unconfirm(name, body.question.strip())

    @app.get("/api/databases/{name}/history", dependencies=guarded)
    def history(name: str) -> list[dict]:
        source(name)
        return store.history(name)

    if config.frontend.is_dir():
        app.mount("/", StaticFiles(directory=config.frontend, html=True))
    return app


async def events(work) -> AsyncIterator[str]:
    """Run `work(send)` and stream what it sends. If the reader leaves, the work is cancelled."""
    queue: asyncio.Queue[dict | None] = asyncio.Queue()

    async def runner() -> None:
        try:
            await work(queue.put)
        except Exception as e:  # a bug must reach the screen, not leave it waiting forever
            await queue.put({"type": "error", "message": f"Something went wrong ({type(e).__name__})."})
            raise
        finally:
            queue.put_nowait(None)

    task = asyncio.create_task(runner())
    try:
        while (item := await queue.get()) is not None:
            yield f"data: {json.dumps(item)}\n\n"
    finally:
        task.cancel()


def app() -> FastAPI:
    """For uvicorn: `uvicorn nexus.api:app --factory`."""
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        pass
    return create_app(load())
