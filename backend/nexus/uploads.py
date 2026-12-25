"""Turn an uploaded SQLite or CSV file into a database Nexus can ask about."""

from __future__ import annotations

import csv
import re
import sqlite3
from pathlib import Path

MAX_BYTES = 50 * 1024 * 1024
_NUMBER = re.compile(r"^-?(0|[1-9]\d{0,15})(\.\d+)?$")


class BadFile(Exception):
    """The message is shown to the person who uploaded the file."""


def save(raw: bytes, filename: str, folder: Path) -> Path:
    if len(raw) > MAX_BYTES:
        raise BadFile("The file is larger than 50 MB.")
    stem = re.sub(r"[^a-z0-9]+", "_", Path(filename).stem.lower()).strip("_")[:40] or "data"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{stem}.sqlite"
    n = 2
    while target.exists():
        target, n = folder / f"{stem}_{n}.sqlite", n + 1
    try:
        if raw.startswith(b"SQLite format 3\x00"):
            target.write_bytes(raw)
            con = sqlite3.connect(f"{target.resolve().as_uri()}?mode=ro", uri=True)
            try:
                tables = con.execute("SELECT count(*) FROM sqlite_master WHERE type = 'table'").fetchone()[0]
            finally:
                con.close()
            if not tables:
                raise BadFile("That database has no tables.")
        elif filename.lower().endswith(".csv"):
            _from_csv(raw, stem, target)
        else:
            raise BadFile("Please upload a SQLite database or a CSV file.")
    except sqlite3.Error:
        target.unlink(missing_ok=True)
        raise BadFile("That file could not be opened as a database.") from None
    except BadFile:
        target.unlink(missing_ok=True)
        raise
    return target


def _from_csv(raw: bytes, table: str, target: Path) -> None:
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", "replace")
    try:
        dialect = csv.Sniffer().sniff(text[:10_000], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    try:
        rows = [r for r in csv.reader(text.splitlines(keepends=True), dialect) if any(v.strip() for v in r)]
    except csv.Error as e:
        raise BadFile(f"The CSV file could not be read: {e}") from None
    if len(rows) < 2:
        raise BadFile("The CSV file needs a header row and at least one row of data.")

    names: list[str] = []
    for i, raw_name in enumerate(rows[0]):
        base = re.sub(r"[^a-z0-9]+", "_", raw_name.strip().lower()).strip("_") or f"column_{i + 1}"
        name, n = base, 2
        while name in names:
            name, n = f"{base}_{n}", n + 1
        names.append(name)
    width = len(names)
    body = [[v.strip() or None for v in (r + [""] * width)[:width]] for r in rows[1:]]

    # A column is numeric only if every value is. Codes such as 00123 stay as text.
    kinds = []
    for i in range(width):
        seen = [r[i] for r in body if r[i] is not None]
        numeric = bool(seen) and all(_NUMBER.match(v) for v in seen)
        kinds.append(("REAL" if any("." in v for v in seen) else "INTEGER") if numeric else "TEXT")
    for r in body:
        for i, k in enumerate(kinds):
            if r[i] is not None and k != "TEXT":
                r[i] = float(r[i]) if k == "REAL" else int(r[i])

    con = sqlite3.connect(target)
    try:
        with con:
            con.execute(f'CREATE TABLE "{table}" ({", ".join(f"{chr(34)}{n}{chr(34)} {k}" for n, k in zip(names, kinds))})')
            con.executemany(f'INSERT INTO "{table}" VALUES ({",".join("?" * width)})', body)
    finally:
        con.close()
