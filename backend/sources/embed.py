"""Local embeddings: no text leaves the server."""

from functools import lru_cache

from fastembed import TextEmbedding

from backend.settings import ROOT

MODEL_NAME = "BAAI/bge-small-en-v1.5"
CACHE_DIR = ROOT / ".models"


@lru_cache
def _model() -> TextEmbedding:
    return TextEmbedding(model_name=MODEL_NAME, cache_dir=str(CACHE_DIR))


def embed(texts: list[str]) -> list[list[float]]:
    if not texts:
        return []
    return [vector.tolist() for vector in _model().embed(list(texts))]


def cosine(a, b) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm = (sum(x * x for x in a) * sum(y * y for y in b)) ** 0.5
    return dot / norm if norm else 0.0
