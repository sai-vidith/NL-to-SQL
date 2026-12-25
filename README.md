# Nexus

Ask a database a question in plain English. Nexus writes the SQL, runs it safely, and **tells you when it is not sure** instead of handing you a confident wrong number.

![One question, three readings side by side](docs/unsure.png)

It works with any SQLite or PostgreSQL database, and with CSV files you drop in. The schema is read from the live database, so there is nothing to describe by hand.

## Why

An AI that writes SQL is easy to build and hard to trust. A wrong query does not crash. It returns a tidy table with the wrong number in it, and the person who asked usually cannot read the SQL to notice. So most of the work here went into three questions: can a bad query do harm, does the app know when it might be wrong, and how often is it actually right?

In the picture, an open model was asked about revenue in the sample shop. One reading counts completed payments. Another adds up everything ordered, including orders that were later cancelled or refunded. Both queries are valid SQL, and they differ by lakhs of rupees.

## How it works

```mermaid
flowchart LR
    Q[Question] --> T[Pick the tables]
    T --> W[Write the query<br/>3 times]
    W --> G[Guard: parse and check]
    G -->|refused| F[Send the reason back once]
    F --> G
    G --> R[(Run, read-only)]
    R --> C{Same answer?}
    C -->|not all| M[Write 2 more]
    M --> G
    C --> V[Review against<br/>the question]
    V -->|most agree and<br/>review accepts| A[Answer]
    V -->|otherwise| U[Not sure:<br/>show the readings]
    U -->|you pick one| K[Remember it]
```

1. **Read the schema.** Tables, keys, comments, the values that short text columns hold, and which columns are mostly empty. The last two matter because models guess how a value is spelled and pick columns that look right but hold nothing.
2. **Pick tables.** For large databases, a word search (BM25) finds the tables a question is about, then follows foreign keys to add the join tables nobody names.
3. **Write it more than once.** Three versions, and two more if those disagree. Versions count as the same when they return the same answer, not when the SQL looks alike.
4. **Check and run.** See Safety below. A failed query goes back to the model once, with the reason.
5. **Review.** The model compares the finished queries with the question. An answer is shown as settled only when at least 60% of versions agree and the review picks the same one.
6. **When unsure, ask.** The readings appear side by side with their differences highlighted. Those lines are read from the SQL itself, not written by the model. The one you pick is remembered for next time.

Charts are chosen by a rule from the shape of the result. The model sees the question, the schema, a few sample values from text columns, and any earlier queries. It never sees result rows.

## How often is it right?

Measured on 83 questions from [BIRD Mini-Dev](https://huggingface.co/datasets/birdsql/bird_mini_dev), a public benchmark over 11 real databases, with a small open model (gpt-oss-20b, low reasoning) running on a 4-core CPU:

| | Right |
| --- | --- |
| The model's first query, used as is | 46 of 83 (55%) |
| Always show the answer most versions agree on | 51 of 83 (61%) |
| **When Nexus gives an answer** | **41 of 57 (72%)** |

For the other 26 questions Nexus said it was not sure. The right answer was among the readings it showed in 16 of them. Forcing an answer there would have been right only 10 times.

So it is wrong less often, but not never: 16 of the 57 answers it stood behind did not match the benchmark. The sample is small, so treat each percentage as give or take about 10 points. A larger model should score higher, but that has not been measured here. Method, saved queries and what changed between runs: [backend/bench](backend/bench/README.md).

Table picking alone, with all 11 databases merged into one of 75 tables: 12 tables sent, and every table the query needs is among them for 468 of 500 questions (94%).

## Safety

Each layer is meant to stop a harmful query on its own:

| Layer | What it does |
| --- | --- |
| Parser ([guard.py](backend/nexus/guard.py)) | One `SELECT` only, checked on the syntax tree. Blocks writes hidden inside `WITH`, system tables, and functions that read files, sleep or open connections. A query that does not parse is refused. |
| Connection ([databases.py](backend/nexus/databases.py)) | SQLite opens read-only behind an allow-list of actions. PostgreSQL runs in a read-only transaction. Both stop after 10 seconds and 1,000 rows. |
| You | Give Nexus a database user that only has `SELECT` rights. |

SQL you edit by hand goes through the same checks.

## Run it

With Docker:

```bash
cp backend/.env.example backend/.env   # add a Groq key (free tier) or point it at Ollama
docker compose up --build              # http://localhost:8000
```

Without Docker, with Python 3.12+ and Node 22+:

```bash
cd frontend && npm install && npm run build
cd ../backend && pip install -r requirements.txt
uvicorn nexus.api:app --factory        # http://localhost:8000
```

A sample shop database is built on first start, and its three starter questions work without any AI key. To add your own databases, set `NEXUS_DATABASES` in `backend/.env`. Before putting it on the internet, set `NEXUS_PASSWORD`.

Tests: `cd backend && pip install -r requirements-dev.txt && python -m pytest`. Set `TEST_POSTGRES_URL` to include PostgreSQL, as the GitHub checks do.

## Limits

- Agreement is a useful signal, not proof. A model can make the same mistake every time.
- Five versions and a review cost more than one call: about four to six model calls per question.
- Uploaded files can be opened by everyone who can open the app. There are no user accounts.
- PostgreSQL support covers the `public` schema. MySQL is not supported.
- Every question is treated as answerable. If the data is not in the database, Nexus may still try.
