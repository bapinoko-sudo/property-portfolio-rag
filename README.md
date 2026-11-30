# Property Portfolio RAG

An AI assistant for a small residential lettings portfolio. It answers questions such as
"which safety certificates are due?", "who owes rent?" and "can the tenant at 14 Sample Street keep a dog?"
by combining **vector search over documents** with **SQL-backed tools**, orchestrated by a Claude agent.

I manage a property portfolio alongside my engineering work, and the questions that eat time are always the
same two kinds: facts buried in tenancy documents, and dates and money sitting in a ledger. This project
shows one clean way to serve both from a single assistant.

> All data in this repository is synthetic. The properties, addresses, tenants and figures are invented.
> The compliance notes are illustrative summaries, not legal advice.

## How it works

```
question
   │
   ▼
Claude agent (tool use) ──► search_documents ──► pgvector cosine search over embedded document chunks
   │                   ├──► compliance_due   ──► SQL over the certificates table
   │                   └──► rent_arrears     ──► SQL over the rent ledger
   ▼
answer + the sources it used
```

- **Retrieval-augmented generation (RAG).** Tenancy summaries and policies are split into chunks, embedded
  locally with `BAAI/bge-small-en-v1.5` (384 dimensions, via fastembed, no API key needed) and stored in
  PostgreSQL with the **pgvector** extension and an HNSW index.
- **Agentic tool use.** The model decides which tool fits. Dates and money come from SQL, because a
  ledger is the system of record and should not be answered from prose. Everything else comes from retrieval.
- **Grounding.** The system prompt restricts answers to tool results, and every answer returns its sources.
- **Evaluation.** A retrieval eval (hit@k and mean reciprocal rank) runs in CI and fails the build if
  retrieval quality drops. A separate answer eval checks the agent's final answers.

## Run it

Requirements: Docker. For the `/ask` endpoint you also need an Anthropic API key.

```bash
docker compose up --build
```

Then:

```bash
curl http://127.0.0.1:8000/health

curl -X POST http://127.0.0.1:8000/search -H "content-type: application/json" \
     -d '{"query": "who pays the bills in the shared house", "k": 2}'

# needs ANTHROPIC_API_KEY set in your shell before `docker compose up`
curl -X POST http://127.0.0.1:8000/ask -H "content-type: application/json" \
     -d '{"question": "Which safety certificates are overdue or due in the next 60 days?"}'
```

`/health` and `/search` work without any API key. Without a key, `/ask` returns HTTP 503.

## Develop and test

```bash
docker compose up -d db                 # pgvector on 127.0.0.1:5433
python -m venv .venv && . .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m app.store                     # build the index from data/
pytest -q                               # ingest, vector search, SQL tools, API
python -m evals.run_retrieval           # retrieval eval, no API key needed
python -m evals.run_answers             # answer eval, calls the Claude API
```

## Results

Retrieval eval over 15 questions (`evals/retrieval_cases.jsonl`), measured on the synthetic corpus:

| Metric | Score |
|---|---|
| hit@1 | 0.93 |
| hit@3 | 1.00 |
| Mean reciprocal rank | 0.97 |

The one miss at rank 1 is instructive: "How often is the HMO inspected?" ranks the HMO licensing note above
the tenancy summary that holds the answer, because both are about the same house. The right chunk is still
rank 2, so the agent sees it.

Answer eval (`evals/run_answers.py`, five questions through the full agent on `claude-opus-5-5`): 5 of 5
passed, including one question the corpus cannot answer, where the agent has to say it does not know.

The first full agent run found two bugs that the no-API-key tests had missed: the eval assumed the database
was already loaded, and a single failed SQL tool call left the connection in an aborted transaction, which
broke every later tool call in the same run. Both are fixed (evals ingest first; connections are autocommit
and ingestion is one transaction) and the second has a regression test.

The corpus is tiny (ten documents), so these numbers show the pipeline and the eval harness working. They
are not a claim about retrieval quality at scale.

## Layout

| Path | Purpose |
|---|---|
| `app/embed.py` | Local embedding model |
| `app/store.py` | Schema, ingestion, chunking, vector search, SQL queries |
| `app/agent.py` | Claude agent with three tools |
| `app/api.py` | FastAPI service: `/health`, `/search`, `/ask` |
| `evals/` | Retrieval eval (CI) and answer eval (needs API key) |
| `tests/` | Integration tests against a real pgvector database |
| `data/` | Synthetic portfolio: CSV tables and markdown documents |
| `.github/workflows/ci.yml` | Tests and retrieval eval against a pgvector service, plus a Docker build |

## Design choices and limits

- **One database.** Vectors and relational data live in the same PostgreSQL instance, so there is no
  separate vector service to run or keep in sync.
- **Pinned date.** The demo data is fixed, so "today" is pinned (`AS_OF`, default 2026-12-01) to keep
  answers and tests reproducible.
- **Rebuild on start.** Ingestion truncates and reloads. That is right for a ten-document demo and wrong
  for a live corpus, which would need incremental upserts keyed on a content hash.
- **No authentication** on the API. It binds to 127.0.0.1 in Docker Compose and is not meant to be exposed.
- **No reranking or hybrid search.** At this corpus size plain cosine search is enough; a larger corpus
  would add keyword search and a reranker, and the eval harness is where that change would be measured.

## Licence

MIT
