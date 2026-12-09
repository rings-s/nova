"""A deterministic stand-in for the embedding model, for tests without one.

Words hashed into the 384 dimensions and normalised: texts sharing words are
close, texts sharing none are far, which is all a search test needs. The
`query: `/`passage: ` prefixes are dropped, as the real model reads them as roles.
"""

import hashlib
import math
import re

from app.integrations.embeddings import EMBEDDING_DIMENSIONS

_WORD = re.compile(r"\w+", re.UNICODE)


def _vector(text: str) -> list[float]:
    vector = [0.0] * EMBEDDING_DIMENSIONS
    for word in _WORD.findall(text.casefold()):
        if len(word) < 3:
            continue
        slot = int(hashlib.sha256(word.encode()).hexdigest(), 16) % EMBEDDING_DIMENSIONS
        vector[slot] += 1.0
    norm = math.sqrt(sum(v * v for v in vector)) or 1.0
    return [v / norm for v in vector]


class WordEmbedder:
    def __init__(self) -> None:
        self.calls = 0

    async def embed_queries(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        return [_vector(text) for text in texts]

    async def embed_passages(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        return [_vector(text) for text in texts]
