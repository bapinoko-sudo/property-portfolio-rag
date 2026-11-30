FROM python:3.12-slim

WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app app
COPY evals evals
COPY data data
# Bake the embedding and reranking models into the image so the container starts without a download.
RUN python -c "from app.embed import embed, rerank; embed(['warm up']); rerank('warm', ['up'])"

RUN useradd --create-home appuser && chown -R appuser /srv /tmp
USER appuser

EXPOSE 8000
# Rebuild the index from data/ on start, then serve.
CMD ["sh", "-c", "python -m app.store && uvicorn app.api:app --host 0.0.0.0 --port 8000"]
