"""Integration tests. They need the pgvector database from docker-compose (or the CI service)."""
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app import store
from app.api import app


@pytest.fixture(scope="session")
def conn():
    with store.connect() as connection:
        store.ingest(connection)
        yield connection


def test_chunk_packs_paragraphs_and_keeps_title():
    text = "# Title\n\n" + "\n\n".join(["word " * 100] * 4)
    chunks = store.chunk(text, "Title")
    assert len(chunks) > 1
    assert all(c.startswith("Title\n\n") for c in chunks)
    assert all(len(c) <= store.MAX_CHUNK_CHARS + 600 for c in chunks)


def test_search_finds_the_right_document(conn):
    hits = store.search(conn, "Can the tenant keep a dog at 14 Sample Street?", k=3)
    assert hits[0]["source"] == "tenancy_P001.md"
    assert "dog" in hits[0]["content"]


@pytest.mark.parametrize("mode", store.MODES)
def test_every_search_mode_returns_k_scored_chunks(conn, mode):
    hits = store.search(conn, "how long to protect a tenancy deposit", k=3, mode=mode)
    assert len(hits) == 3
    assert all(set(hit) == {"source", "content", "score"} for hit in hits)
    assert [hit["score"] for hit in hits] == sorted((hit["score"] for hit in hits), reverse=True)


def test_keyword_side_of_hybrid_finds_an_exact_term(conn):
    # "eVisa" is a rare exact token: the kind of query keyword search exists for.
    hits = store.search(conn, "eVisa", k=3, mode="hybrid")
    assert any("eVisa" in hit["content"] for hit in hits)


def test_unknown_search_mode_is_rejected(conn):
    with pytest.raises(ValueError):
        store.search(conn, "anything", mode="nonsense")


def test_compliance_due_lists_expired_and_upcoming(conn):
    due = {(row["property_id"], row["kind"]): row["days_left"] for row in store.compliance_due(conn, 60)}
    assert due == {("P003", "gas_safety"): -21, ("P001", "gas_safety"): 19, ("P004", "eicr"): 45}


def test_rent_arrears_totals(conn):
    owed = {row["property_id"]: row["owed"] for row in store.rent_arrears(conn)}
    assert owed == {"P006": Decimal(1300), "P002": Decimal(900), "P004": Decimal(580)}


def test_failed_query_does_not_poison_the_connection(conn):
    # Regression: a tool call that raised used to abort the transaction and break every later call.
    with pytest.raises(Exception):
        conn.execute("SELECT * FROM table_that_does_not_exist")
    assert store.rent_arrears(conn)


def test_api_health_and_search(conn):
    client = TestClient(app)
    assert client.get("/health").json()["chunks"] > 0
    response = client.post("/search", json={"query": "who pays the utility bills at Mock Lane", "k": 2})
    assert response.status_code == 200
    assert response.json()["results"][0]["source"] == "tenancy_P004.md"
    assert client.post("/search", json={"query": "", "k": 2}).status_code == 422
