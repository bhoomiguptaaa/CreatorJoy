"""Embedder interface + BGE-small-en-v1.5 implementation via fastembed.

fastembed uses ONNX Runtime instead of PyTorch, producing identical 384-dim
BGE vectors at ~80 MB RAM vs ~450 MB for the torch/sentence-transformers stack.
Capping threads=1 and batch_size=8 keeps peak RSS well under Render's 512 MB cap.
"""

from __future__ import annotations

import gc
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Protocol

from fastapi import FastAPI

from app.config import settings


class Embedder(Protocol):
    dim: int

    def embed(self, texts: list[str]) -> list[list[float]]: ...

    def embed_one(self, text: str) -> list[float]: ...


class BGEEmbedder:
    """fastembed BGE-small-en-v1.5 embedder — ONNX Runtime, low-RAM config."""

    dim: int = 384

    def __init__(
        self,
        model_name: str = settings.embedding_model,
        *,
        threads: int = 1,
        batch_size: int = 8,
    ) -> None:
        from fastembed import TextEmbedding

        self._batch_size = batch_size
        self._model = TextEmbedding(model_name=model_name, threads=threads)

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        vectors = [
            v.tolist()
            for v in self._model.embed(texts, batch_size=self._batch_size)
        ]
        if len(texts) > 1:
            gc.collect()
        return vectors

    def embed_one(self, text: str) -> list[float]:
        return self.embed([text])[0]


@asynccontextmanager
async def embedder_lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Load the embedding model once at startup, attach to app.state."""
    app.state.embedder = BGEEmbedder()
    try:
        yield
    finally:
        pass


def get_embedder(app: FastAPI) -> Embedder:
    return app.state.embedder
