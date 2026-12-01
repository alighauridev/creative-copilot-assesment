"""Local embeddings (BAAI/bge-small-en-v1.5 via fastembed, ONNX on CPU).

Why local: uploads cost no API quota, embedding is fast enough for documents of
a few dozen pages, and the model is downloaded once into the Docker image.
"""
from __future__ import annotations

from functools import lru_cache

import numpy as np

from ..config import settings


@lru_cache
def _model():
    from fastembed import TextEmbedding

    return TextEmbedding(settings.embed_model)


def embed_passages(texts: list[str]) -> list[np.ndarray]:
    return list(_model().passage_embed(texts, batch_size=32))


def embed_query(text: str) -> np.ndarray:
    return next(iter(_model().query_embed([text])))
