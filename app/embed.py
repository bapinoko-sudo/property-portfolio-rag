"""Local text embeddings (no API key needed)."""
from functools import lru_cache

MODEL_NAME = "BAAI/bge-small-en-v1.5"
DIM = 384


@lru_cache(maxsize=1)
def _model():
    from fastembed import TextEmbedding  # imported lazily: loading the model takes a few seconds

    return TextEmbedding(MODEL_NAME)


def embed(texts: list[str]) -> list[list[float]]:
    return [vector.tolist() for vector in _model().embed(texts)]
