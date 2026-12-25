"""Does table picking keep the tables a question needs? Uses no AI model.

All benchmark databases are put into one large schema, and each question must find its own tables
among all of them. A question counts only if every table in the benchmark's query was kept.

    python -m bench.tables --questions dev.json --databases dev_databases
"""

from __future__ import annotations

import argparse
from dataclasses import replace
from pathlib import Path

import sqlglot
from sqlglot import exp

from nexus.databases import connect
from nexus.schema import ForeignKey, Schema, pick_tables

from .generate import load


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--questions", required=True)
    p.add_argument("--databases", required=True)
    a = p.parse_args()
    questions = load(a.questions)

    # Table names repeat between databases, so each gets a prefix. It is a made-up word, because the
    # database's own name ("superhero") would give the answer away. The hints are left out as well.
    prefix = {name: f"zz{chr(97 + i)}" for i, name in enumerate(sorted({q["db_id"] for q in questions}))}
    tables = []
    for db_id in sorted({q["db_id"] for q in questions}):
        for t in connect(str(Path(a.databases) / db_id / f"{db_id}.sqlite")).read_schema().tables:
            keys = [ForeignKey(f.column, f"{prefix[db_id]}.{f.ref_table}", f.ref_column) for f in t.foreign_keys]
            tables.append(replace(t, name=f"{prefix[db_id]}.{t.name}", foreign_keys=keys))
    everything = Schema("sqlite", tables)

    print(f"{len(tables)} tables, {len(questions)} questions")
    for limit in (6, 8, 12, 16, 20):
        kept = 0
        for q in questions:
            tree = sqlglot.parse_one(q["SQL"], dialect="sqlite")
            ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
            names = {t.name.lower() for t in tree.find_all(exp.Table)} - ctes
            need = {f"{prefix[q['db_id']]}.{name}" for name in names}
            have = {t.name.lower() for t in pick_tables(everything, q["question"], limit)}
            kept += need <= have
        print(f"  keep {limit:>2}: every needed table kept for {kept}/{len(questions)} = {100 * kept / len(questions):.1f}%")


if __name__ == "__main__":
    main()
