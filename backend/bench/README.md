# Benchmark

Measures how often Nexus is right on [BIRD Mini-Dev](https://huggingface.co/datasets/birdsql/bird_mini_dev), 500 questions over 11 real SQLite databases (CC BY-SA 4.0, not copied here).

## Results

Model: gpt-oss-20b (MXFP4) on llama.cpp, low reasoning, 4 CPU cores. Questions: every sixth question of each database starting from the fourth, 83 in all. Release: BIRD Mini-Dev of 4 July 2025. BIRD published a harder set in 2026, so do not compare these numbers with that one.

A query is right when it returns the same set of rows as the benchmark's own query (BIRD's execution accuracy).

| Policy | Answers given | Right when it answers |
| --- | --- | --- |
| First draft, no checks | 83 | 46 (55.4%) |
| One try, with one fix after an error | 83 | 47 (56.6%) |
| Vote over 3 to 5 versions, always answer | 83 | 51 (61.4%) |
| Vote, answer only when 60% agree | 67 | 44 (65.7%) |
| Vote and review (the app) | 57 | 41 (71.9%) |

By difficulty, always answering with the vote: simple 17 of 22, moderate 27 of 43, challenging 7 of 18.

## How the test was kept fair

- Design choices were made on 22 other questions. Those showed that several versions often agreed on the same wrong query, which led to the "mostly empty" notes in the schema and to the review step.
- The 83 questions were first used after that. The first run gave 41 of 59 (69.5%).
- **One change came later.** In the sample shop, the review rejected a good answer for having a helpful extra column. Its wording was changed and only the review was run again on the same saved queries, giving 41 of 57. The two figures are within noise of each other. Both sets are in [results](results).
- The 60% threshold was picked before any scoring and never tuned.

## What still goes wrong

Reading the confident misses, common causes were counting distinct people where the benchmark counts rows (or the reverse), searching a similar column in the wrong table, and answering with only one of the columns wanted. A few look like quirks in the benchmark's own query, but all were counted as wrong.

## Related work

Checking agreement between several queries is a known idea, not something new here. [What Predicts Correctness in Text-to-SQL?](https://arxiv.org/abs/2607.06799) finds that agreement alone is a modest signal and that a model used as a judge does better, which matches the step from 65.7% to 71.9% above. [Reliable Text-to-SQL with Adaptive Abstention](https://arxiv.org/abs/2501.10858) studies when to hold back an answer.

## Run it again

1. Get the questions, `archive/bird_mini_dev_2025-07-04/data/mini_dev_sqlite-00000-of-00001.json`, from the link above, and the databases from [the mirror](https://huggingface.co/datasets/egtimer/bird-minidev-databases).
2. Start any model server that speaks the OpenAI chat format. These results used llama.cpp with `gpt-oss-20b-MXFP4.gguf`.
3. From `backend/`:

```bash
python -m bench.generate --questions dev.json --databases dev_databases \
    --url http://localhost:8080/v1 --model gpt-oss-20b --batch \
    --extra '{"reasoning_effort":"low","max_tokens":2500}' \
    --every 6 --offset 3 --out runs/gpt-oss-20b.jsonl
python -m bench.score --questions dev.json --databases dev_databases runs/gpt-oss-20b.jsonl
python -m bench.tables --questions dev.json --databases dev_databases
```

`generate` saves every query that was written. `score` replays the app's own voting code on them, so rules can be compared without calling the model again.
