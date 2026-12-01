# Property Portfolio RAG

An AI assistant for a small residential lettings portfolio. It answers questions such as
"which safety certificates are due?", "who owes rent?" and "can the tenant at 14 Sample Street keep a dog?"
by combining **vector search over documents** with **SQL-backed tools**, orchestrated by a Claude agent.

**Live demo:** https://35-178-108-163.sslip.io (search is open; the agent needs an access token).
It runs on a single AWS EC2 instance created by the Terraform in `infra/`.

I manage a property portfolio alongside my engineering work, and the questions that eat time are always the
same two kinds: facts buried in tenancy documents, and dates and money sitting in a ledger. This project
shows one clean way to serve both from a single assistant.

> The portfolio in this repository is synthetic: the properties, addresses, tenants and figures are
> invented, and the tenancy summaries are simplified fiction, not a model of current tenancy law.
> The `govuk_*.md` documents are a real snapshot of GOV.UK guidance, reused under the Open Government
> Licence v3.0 (see `data/SOURCES.md`). Nothing here is legal advice.

## How it works

```
question
   │
   ▼
Claude agent (tool use) ──► search_documents ──► hybrid search (pgvector + full text), then a reranker
   │                   ├──► compliance_due   ──► SQL over the certificates table
   │                   └──► rent_arrears     ──► SQL over the rent ledger
   ▼
answer + the sources it used
```

- **Retrieval-augmented generation (RAG).** The portfolio's own documents and eight real GOV.UK guidance
  pages are split into chunks, embedded locally with `BAAI/bge-small-en-v1.5` (384 dimensions, via
  fastembed, no API key needed) and stored in PostgreSQL with the **pgvector** extension and an HNSW index.
- **Hybrid search with reranking.** Each query runs as a vector search and a PostgreSQL full-text search;
  the two rankings are merged with reciprocal rank fusion, and a cross-encoder
  (`ms-marco-MiniLM-L-6-v2`) re-scores the top 20 candidates. Three modes (`vector`, `hybrid`, `rerank`)
  stay switchable so the eval can compare them.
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

# needs ANTHROPIC_API_KEY and ASK_TOKEN set in your shell before `docker compose up`
curl -X POST http://127.0.0.1:8000/ask -H "content-type: application/json" \
     -H "authorization: Bearer $ASK_TOKEN" \
     -d '{"question": "Which safety certificates are overdue or due in the next 60 days?"}'
```

There is also a small demo page at http://127.0.0.1:8000/.

`/health` and `/search` work without any API key. `/ask` spends money on every call, so it fails closed:
it returns HTTP 503 until `ASK_TOKEN` is configured, and 401 without the right token.

## Deploying it publicly

`docker-compose.prod.yml` runs the same image behind Caddy, which obtains and renews an HTTPS certificate.
Only Caddy publishes ports; the database and the app are reachable only inside the Compose network.

```bash
cp .env.example .env        # fill in DOMAIN, POSTGRES_PASSWORD, ASK_TOKEN, ANTHROPIC_API_KEY
docker compose -f docker-compose.prod.yml up -d --build
```

The host itself is defined in `infra/main.tf`: one `t3.small` EC2 instance with an Elastic IP, an
encrypted disk, IMDSv2 only, and a security group that opens only ports 80 and 443. There is no SSH port:
shell access goes through AWS Systems Manager Session Manager, so the instance has an IAM role
(`AmazonSSMManagedInstanceCore`) instead of an inbound rule, access is granted by IAM, and every session is
logged. Secrets are kept out of Terraform state on purpose; `.env` is created by hand on the host.

```bash
cd infra && terraform init && terraform apply
aws ssm start-session --target "$(terraform output -raw instance_id)"   # or EC2 console > Connect > Session Manager
```

To deploy a new version, open a session and run
`cd /opt/property-portfolio-rag && sudo -u ubuntu git pull && sudo docker compose -f docker-compose.prod.yml up -d --build`.

Protection on the paid endpoint:

- **Access token** on `/ask`, compared in constant time.
- **Per-IP rate limits**: 5 agent calls and 30 searches a minute. Failed token attempts count, so guessing
  is throttled.
- **Daily cap** (`ASK_PER_DAY`, default 100) across all visitors, as a hard ceiling on model spend. Pair it
  with a monthly spend limit on the API key itself.
- **Security headers and a 16 KB request body limit** at the proxy.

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

Retrieval eval: 36 questions over 165 chunks (`evals/retrieval_cases.jsonl`). The corpus mixes the
synthetic portfolio documents with real GOV.UK guidance, where tenant-facing and landlord-facing pages
cover the same topics in different words. A case passes when a document that holds the answer is returned.

| Mode | hit@1 | hit@3 | Mean reciprocal rank |
|---|---|---|---|
| `vector` (cosine similarity only) | 0.86 | 0.97 | 0.92 |
| `hybrid` (vector + full text, RRF) | 0.78 | 0.92 | 0.85 |
| `rerank` (hybrid, then cross-encoder), the default | **0.97** | **1.00** | **0.98** |

Two things worth noticing:

- **Naive hybrid search made retrieval worse, not better.** My working explanation, not yet tested: the
  questions are long natural-language sentences, so the keyword side matches common words across many
  near-duplicate guidance chunks, and rank fusion gives that noise the same weight as the vector ranking.
  Without the eval this would have shipped as an "improvement".
- **The reranker more than pays for the wider net.** Hybrid search is a good candidate generator even
  though it is a poor final ranking: the cross-encoder reads the question and each chunk together and
  puts the right document first in 35 of 36 cases.

The questions were written before any mode was measured and were not adjusted afterwards.

Answer eval (`evals/run_answers.py`, five questions through the full agent on `claude-opus-5-5`): 5 of 5
passed, including one question the corpus cannot answer, where the agent has to say it does not know.
That run was on the original ten-document corpus with vector-only search, before the GOV.UK documents
and the reranker were added.

The first full agent run found two bugs that the no-API-key tests had missed: the eval assumed the database
was already loaded, and a single failed SQL tool call left the connection in an aborted transaction, which
broke every later tool call in the same run. Both are fixed (evals ingest first; connections are autocommit
and ingestion is one transaction) and the second has a regression test.

The corpus is still small (18 documents), so these numbers show the pipeline and the eval harness working
and the relative effect of each retrieval stage. They are not a claim about retrieval quality at scale.

## Layout

| Path | Purpose |
|---|---|
| `app/embed.py` | Local embedding model |
| `app/store.py` | Schema, ingestion, chunking, vector search, SQL queries |
| `app/agent.py` | Claude agent with three tools |
| `app/api.py` | FastAPI service: demo page, `/health`, `/search`, token-protected `/ask`, rate limits |
| `docker-compose.prod.yml`, `Caddyfile` | Public deployment behind HTTPS |
| `evals/` | Retrieval eval (CI) and answer eval (needs API key) |
| `tests/` | Integration tests against a real pgvector database |
| `data/` | Synthetic portfolio (CSV tables, markdown documents) and the GOV.UK snapshot |
| `scripts/fetch_govuk.py` | Refreshes the GOV.UK snapshot from the public Content API |
| `.github/workflows/ci.yml` | Tests and retrieval eval against a pgvector service, plus a Docker build |

## Design choices and limits

- **One database.** Vectors and relational data live in the same PostgreSQL instance, so there is no
  separate vector service to run or keep in sync.
- **Pinned date.** The demo data is fixed, so "today" is pinned (`AS_OF`, default 2026-12-01) to keep
  answers and tests reproducible.
- **Rebuild on start.** Ingestion truncates and reloads. That is right for a small demo and wrong
  for a live corpus, which would need incremental upserts keyed on a content hash.
- **Search is open, the agent is not.** `/search` is public and rate limited; `/ask` needs a token. The
  rate limiter keeps its counters in process memory, so the app runs as a single worker; more workers or
  replicas would need the counters in Redis.
- **Reranking costs latency.** The cross-encoder scores 20 candidates per query on CPU. That is fine here;
  at higher volume it would move to a GPU or a smaller candidate set, measured with the same eval.
- **Document-level scoring.** The eval checks that the right document is retrieved, not the exact passage.
  Passage-level labels would be a stricter test.

## Licence

MIT
