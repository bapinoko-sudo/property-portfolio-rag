"""HTTP API: demo page, health, search, and the token-protected agent endpoint."""
import hmac
import os
import time
from collections import defaultdict, deque
from pathlib import Path

import anthropic
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app import store

app = FastAPI(title="Property Portfolio RAG", docs_url=None, redoc_url=None)

# /ask spends money on every call, so it fails closed: no token configured means no agent endpoint.
ASK_TOKEN = os.environ.get("ASK_TOKEN", "")


class RateLimiter:
    """Sliding-window limiter held in process memory.

    shortcut: state is per process, so this only holds with a single uvicorn worker;
    move the counters to Redis before running more than one worker or replica.
    """

    def __init__(self, limit: int, window_seconds: float):
        self.limit, self.window = limit, window_seconds
        self.hits: dict[str, deque] = defaultdict(deque)

    def check(self, key: str) -> None:
        now = time.monotonic()
        hits = self.hits[key]
        while hits and now - hits[0] > self.window:
            hits.popleft()
        if len(hits) >= self.limit:
            raise HTTPException(429, "Rate limit reached. Try again later.")
        hits.append(now)


search_per_ip = RateLimiter(int(os.environ.get("SEARCH_PER_MINUTE", 30)), 60)
ask_per_ip = RateLimiter(int(os.environ.get("ASK_PER_MINUTE", 5)), 60)
ask_per_day = RateLimiter(int(os.environ.get("ASK_PER_DAY", 100)), 86400)  # hard ceiling on daily model spend


def db():
    with store.connect() as conn:
        yield conn


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def guard_search(request: Request) -> None:
    search_per_ip.check(client_ip(request))


def guard_ask(request: Request, authorization: str = Header(default="")) -> None:
    ask_per_ip.check(client_ip(request))  # counted before the token check, so guessing is throttled too
    if not ASK_TOKEN:
        raise HTTPException(503, "The agent endpoint is disabled: ASK_TOKEN is not set on the server.")
    if not hmac.compare_digest(authorization.encode(), f"Bearer {ASK_TOKEN}".encode()):
        raise HTTPException(401, "Missing or wrong access token.", headers={"WWW-Authenticate": "Bearer"})
    ask_per_day.check("all")


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    k: int = Field(default=4, ge=1, le=10)


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1000)


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(Path(__file__).parent / "static" / "index.html")


@app.get("/health")
def health(conn=Depends(db)):
    return {"status": "ok", "chunks": conn.execute("SELECT count(*) AS n FROM chunks").fetchone()["n"]}


@app.post("/search", dependencies=[Depends(guard_search)])
def search(body: SearchRequest, conn=Depends(db)):
    return {"results": store.search(conn, body.query, body.k)}


@app.post("/ask", dependencies=[Depends(guard_ask)])
def ask(body: AskRequest, conn=Depends(db)):
    from app import agent

    try:
        return agent.answer(conn, body.question)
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
