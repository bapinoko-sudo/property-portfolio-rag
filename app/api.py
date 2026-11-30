"""HTTP API: health, raw vector search, and the agent endpoint."""
import anthropic
from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field

from app import store

app = FastAPI(title="Property Portfolio RAG")


def db():
    with store.connect() as conn:
        yield conn


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    k: int = Field(default=4, ge=1, le=10)


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1000)


@app.get("/health")
def health(conn=Depends(db)):
    return {"status": "ok", "chunks": conn.execute("SELECT count(*) AS n FROM chunks").fetchone()["n"]}


@app.post("/search")
def search(body: SearchRequest, conn=Depends(db)):
    return {"results": store.search(conn, body.query, body.k)}


@app.post("/ask")
def ask(body: AskRequest, conn=Depends(db)):
    from app.agent import answer

    try:
        return answer(conn, body.question)
    except anthropic.AuthenticationError:
        raise HTTPException(503, "No valid Anthropic credentials are configured on the server.")
    except anthropic.RateLimitError:
        raise HTTPException(429, "The model is rate limited. Try again shortly.")
    except anthropic.APIStatusError as exc:
        raise HTTPException(502, f"Model API error ({exc.status_code}).")
    except anthropic.APIConnectionError:
        raise HTTPException(502, "Could not reach the model API.")
    except TypeError as exc:  # the SDK raises TypeError when no credentials can be resolved at all
        raise HTTPException(503, f"Anthropic client is not configured: {exc}")
