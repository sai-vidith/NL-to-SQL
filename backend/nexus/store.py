"""Nexus's own small database: past questions, and the queries a person has confirmed.

Only questions and SQL are kept, never result rows. Opening an old question runs it again.
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

from .schema import words


class Store:
    def __init__(self, path: Path | str) -> None:
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._con = sqlite3.connect(path, check_same_thread=False)
        self._con.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock, self._con:
            self._con.executescript(
                """
                CREATE TABLE IF NOT EXISTS questions (
                    id INTEGER PRIMARY KEY, database TEXT NOT NULL, question TEXT NOT NULL, status TEXT NOT NULL,
                    sql TEXT, votes INTEGER, attempts INTEGER, asked_at TEXT NOT NULL DEFAULT (datetime('now')));
                CREATE TABLE IF NOT EXISTS confirmed (
                    database TEXT NOT NULL, question TEXT NOT NULL, asked TEXT NOT NULL, sql TEXT NOT NULL,
                    PRIMARY KEY (database, question));
                """
            )

    @staticmethod
    def _key(question: str) -> str:
        return " ".join(question.lower().replace("?", " ").split()).rstrip(".")

    def _write(self, sql: str, args: tuple) -> int:
        with self._lock, self._con:
            return self._con.execute(sql, args).lastrowid or 0

    def _read(self, sql: str, args: tuple) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._con.execute(sql, args)]

    def add_question(self, database: str, question: str, status: str, sql: str | None, votes: int, attempts: int) -> int:
        return self._write(
            "INSERT INTO questions (database, question, status, sql, votes, attempts) VALUES (?,?,?,?,?,?)",
            (database, question, status, sql, votes, attempts),
        )

    def history(self, database: str, limit: int = 50) -> list[dict]:
        return self._read("SELECT * FROM questions WHERE database = ? ORDER BY id DESC LIMIT ?", (database, limit))

    def confirm(self, database: str, question: str, sql: str) -> None:
        self._write("INSERT OR REPLACE INTO confirmed VALUES (?,?,?,?)", (database, self._key(question), question, sql))

    def unconfirm(self, database: str, question: str) -> None:
        self._write("DELETE FROM confirmed WHERE database = ? AND question = ?", (database, self._key(question)))

    def confirmed(self, database: str, question: str) -> str | None:
        rows = self._read(
            "SELECT sql FROM confirmed WHERE database = ? AND question = ?", (database, self._key(question))
        )
        return rows[0]["sql"] if rows else None

    def similar(self, database: str, question: str, limit: int = 3) -> list[tuple[str, str]]:
        """Confirmed questions that share the most words with this one."""
        want = set(words(question))
        scored = []
        for r in self._read("SELECT asked, sql FROM confirmed WHERE database = ?", (database,)):
            have = set(words(r["asked"]))
            score = len(want & have) / len(want | have) if want | have else 0
            if score >= 0.2:
                scored.append((score, r["asked"], r["sql"]))
        return [(q, s) for _, q, s in sorted(scored, reverse=True)[:limit]]
