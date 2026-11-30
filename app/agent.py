"""Claude agent that answers portfolio questions with tool use.

The model chooses between vector search over the documents (RAG) and structured SQL-backed tools,
then answers with the sources it used. Run: python -m app.agent "your question"
"""
import json
import os
import sys

import anthropic
from anthropic import beta_tool

from app import store

MODEL = os.environ.get("CLAUDE_MODEL", "claude-opus-5-5")

SYSTEM = f"""You are the assistant for a small residential lettings portfolio. Today's date is {store.AS_OF}.

Answer only from what the tools return. Use search_documents for tenancy terms, policies and guidance;
use compliance_due and rent_arrears for dates and money, because those come from the database of record.
If the tools do not contain the answer, say so plainly instead of guessing.
Keep answers short and name the document or table each fact came from."""


def answer(conn, question: str) -> dict:
    """Run the tool loop for one question. Returns the answer text and the sources consulted."""
    sources: set[str] = set()

    @beta_tool
    def search_documents(query: str) -> str:
        """Semantic search over tenancy summaries, policies and compliance guidance.

        Args:
            query: A natural-language description of the information needed.
        """
        hits = store.search(conn, query)
        sources.update(hit["source"] for hit in hits)
        return json.dumps(hits, default=str)

    @beta_tool
    def compliance_due(days: int = 60) -> str:
        """List safety certificates (gas_safety, eicr, epc) that are expired or expire soon.

        Args:
            days: Look-ahead window in days from today.
        """
        sources.add("table:certificates")
        return json.dumps(store.compliance_due(conn, days), default=str)

    @beta_tool
    def rent_arrears() -> str:
        """List properties with unpaid rent and the amount owed on each."""
        sources.add("table:rent_ledger")
        return json.dumps(store.rent_arrears(conn), default=str)

    runner = anthropic.Anthropic().beta.messages.tool_runner(
        model=MODEL,
        max_tokens=16000,
        # If a safety classifier declines the request, the API retries on a fallback model.
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        system=SYSTEM,
        tools=[search_documents, compliance_due, rent_arrears],
        messages=[{"role": "user", "content": question}],
    )
    final = runner.until_done()
    if final.stop_reason == "refusal":
        return {"answer": "The model declined to answer this question.", "sources": []}
    text = "".join(block.text for block in final.content if block.type == "text")
    return {"answer": text, "sources": sorted(sources)}


if __name__ == "__main__":
    with store.connect() as connection:
        result = answer(connection, " ".join(sys.argv[1:]) or "Which certificates need renewing soon?")
    print(result["answer"], "\n\nSources:", ", ".join(result["sources"]))
