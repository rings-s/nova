"""Text embeddings: the vectors the knowledge base searches (ADR-0020).

vLLM serves the model (`embed` in compose) behind the OpenAI-compatible
`/v1/embeddings`. The adapter only turns text into vectors; what is indexed,
and who may read it, is the `knowledge` module's.

multilingual-e5 wants a role prefix on every input: `query: ` for what someone
asks, `passage: ` for what is indexed. Without it, scores drift together and
an unrelated passage ranks as well as the right one.
"""

import logging
from typing import Protocol

import httpx

from app.core.exceptions import DomainError
from app.integrations.base import IntegrationNotConfiguredError

logger = logging.getLogger(__name__)

#: The `knowledge_chunks.embedding` column's width: multilingual-e5-small.
EMBEDDING_DIMENSIONS = 384


class EmbeddingUnavailableError(DomainError):
    """The embedding server did not answer usefully. Retryable."""

    status_code = 503
    code = "embedding_unavailable"
    retryable = True

    def __init__(self) -> None:
        super().__init__("The knowledge search is not answering right now. Try again shortly.")


class Embedder(Protocol):
    async def embed_queries(self, texts: list[str]) -> list[list[float]]: ...

    async def embed_passages(self, texts: list[str]) -> list[list[float]]: ...


class NotConfiguredEmbedder:
    async def embed_queries(self, texts: list[str]) -> list[list[float]]:
        raise IntegrationNotConfiguredError("Knowledge search")

    async def embed_passages(self, texts: list[str]) -> list[list[float]]:
        raise IntegrationNotConfiguredError("Knowledge search")


class OpenAICompatibleEmbedder:
    """`POST {base_url}/embeddings`, as vLLM serves it."""

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str | None = None,
        timeout_seconds: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout_seconds = timeout_seconds
        self.transport = transport

    async def embed_queries(self, texts: list[str]) -> list[list[float]]:
        return await self._embed([f"query: {text}" for text in texts])

    async def embed_passages(self, texts: list[str]) -> list[list[float]]:
        return await self._embed([f"passage: {text}" for text in texts])

    async def _embed(self, inputs: list[str]) -> list[list[float]]:
        if not inputs:
            return []
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout_seconds, transport=self.transport
            ) as client:
                response = await client.post(
                    f"{self.base_url}/embeddings",
                    json={"model": self.model, "input": inputs},
                    headers=headers,
                )
                response.raise_for_status()
                data = response.json()["data"]
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            logger.warning("embedding_failed", extra={"error": type(exc).__name__})
            raise EmbeddingUnavailableError() from exc
        vectors = [row["embedding"] for row in sorted(data, key=lambda row: row["index"])]
        if len(vectors) != len(inputs) or any(len(v) != EMBEDDING_DIMENSIONS for v in vectors):
            logger.warning("embedding_shape_unexpected", extra={"model": self.model})
            raise EmbeddingUnavailableError()
        return vectors


def build_embedder() -> Embedder:
    """The configured embedder, or one that says the knowledge base is off."""
    from app.core.config import get_settings

    settings = get_settings()
    if not settings.embedding_base_url:
        return NotConfiguredEmbedder()
    return OpenAICompatibleEmbedder(
        base_url=settings.embedding_base_url,
        model=settings.embedding_model,
        api_key=settings.embedding_api_key,
        timeout_seconds=settings.embedding_timeout_seconds,
    )
