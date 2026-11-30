"""PostgreSQL + pgvector store: schema, ingestion, vector search and structured portfolio queries.

Run `python -m app.store` to (re)build the database from the files in data/.
"""
import csv
import os
from datetime import date, timedelta
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from app.embed import DIM, embed

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:5433/portfolio")
DATA_DIR = Path(os.environ.get("DATA_DIR", Path(__file__).resolve().parent.parent / "data"))
# The demo data is fixed, so "today" is pinned to keep answers and tests reproducible.
AS_OF = date.fromisoformat(os.environ.get("AS_OF", "2026-12-01"))
MAX_CHUNK_CHARS = 900

SCHEMA = f"""
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS properties (
    id text PRIMARY KEY, address text NOT NULL, type text NOT NULL,
    bedrooms int NOT NULL, monthly_rent numeric NOT NULL, tenancy_start date NOT NULL);
CREATE TABLE IF NOT EXISTS certificates (
    property_id text REFERENCES properties, kind text, issued date NOT NULL, expires date NOT NULL,
    PRIMARY KEY (property_id, kind));
CREATE TABLE IF NOT EXISTS rent_ledger (
    property_id text REFERENCES properties, month date, due numeric NOT NULL, paid numeric NOT NULL,
    PRIMARY KEY (property_id, month));
CREATE TABLE IF NOT EXISTS chunks (
    id serial PRIMARY KEY, source text NOT NULL, seq int NOT NULL, content text NOT NULL,
    embedding vector({DIM}) NOT NULL, UNIQUE (source, seq));
CREATE INDEX IF NOT EXISTS chunks_embedding_idx ON chunks USING hnsw (embedding vector_cosine_ops);
"""


def connect() -> psycopg.Connection:
    # connect_timeout: fail fast with a clear error instead of hanging when the database is down
    # autocommit: each query stands alone, so one failed tool call cannot leave the connection in an
    # aborted transaction that poisons every later call in the same agent run.
    return psycopg.connect(DATABASE_URL, row_factory=dict_row, connect_timeout=10, autocommit=True)


def chunk(text: str, title: str = "") -> list[str]:
    """Split markdown on blank lines, packing paragraphs up to MAX_CHUNK_CHARS.

    Each chunk is prefixed with the document title so a chunk still says which property it is about.
    """
    chunks, current = [], ""
    for paragraph in (p.strip() for p in text.split("\n\n")):
        if not paragraph or paragraph.startswith("# "):
            continue
        if current and len(current) + len(paragraph) > MAX_CHUNK_CHARS:
            chunks.append(current)
            current = ""
        current = f"{current}\n\n{paragraph}" if current else paragraph
    if current:
        chunks.append(current)
    return [f"{title}\n\n{c}" if title else c for c in chunks]


def _vector(values: list[float]) -> str:
    return "[" + ",".join(f"{v:.7f}" for v in values) + "]"


def ingest(conn: psycopg.Connection, data_dir: Path = DATA_DIR) -> int:
    """Rebuild every table from data_dir. Returns the number of chunks stored."""
    pieces = []
    for path in sorted((data_dir / "docs").glob("*.md")):
        text = path.read_text(encoding="utf-8")
        title = text.splitlines()[0].lstrip("# ").strip()
        pieces += [(path.name, seq, content) for seq, content in enumerate(chunk(text, title))]
    vectors = embed([content for _, _, content in pieces])

    # One transaction: readers see either the old data or the new, never a half-loaded database.
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(SCHEMA)
        cur.execute("TRUNCATE chunks, rent_ledger, certificates, properties")
        for table in ("properties", "certificates", "rent_ledger"):
            with open(data_dir / f"{table}.csv", newline="", encoding="utf-8") as handle:
                rows = list(csv.DictReader(handle))
            columns = list(rows[0])
            sql = f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join(['%s'] * len(columns))})"
            cur.executemany(sql, [[row[c] for c in columns] for row in rows])
        cur.executemany(
            "INSERT INTO chunks (source, seq, content, embedding) VALUES (%s, %s, %s, %s::vector)",
            [(source, seq, content, _vector(v)) for (source, seq, content), v in zip(pieces, vectors)],
        )
    return len(pieces)


def search(conn: psycopg.Connection, query: str, k: int = 4) -> list[dict]:
    """Return the k chunks nearest to the query by cosine distance."""
    k = max(1, min(int(k), 10))
    return conn.execute(
        "SELECT source, content, round((1 - (embedding <=> %(q)s::vector))::numeric, 3) AS score "
        "FROM chunks ORDER BY embedding <=> %(q)s::vector LIMIT %(k)s",
        {"q": _vector(embed([query])[0]), "k": k},
    ).fetchall()


def compliance_due(conn: psycopg.Connection, days: int = 60) -> list[dict]:
    """Certificates already expired or expiring within `days` of AS_OF."""
    return conn.execute(
        "SELECT c.property_id, p.address, c.kind, c.expires, (c.expires - %(as_of)s) AS days_left "
        "FROM certificates c JOIN properties p ON p.id = c.property_id "
        "WHERE c.expires <= %(limit)s ORDER BY c.expires",
        {"as_of": AS_OF, "limit": AS_OF + timedelta(days=int(days))},
    ).fetchall()


def rent_arrears(conn: psycopg.Connection) -> list[dict]:
    """Outstanding rent per property, largest first."""
    return conn.execute(
        "SELECT l.property_id, p.address, sum(l.due - l.paid) AS owed "
        "FROM rent_ledger l JOIN properties p ON p.id = l.property_id "
        "GROUP BY l.property_id, p.address HAVING sum(l.due - l.paid) > 0 ORDER BY owed DESC"
    ).fetchall()


if __name__ == "__main__":
    with connect() as connection:
        print(f"ingested {ingest(connection)} chunks into {DATABASE_URL.rsplit('@', 1)[-1]}")
