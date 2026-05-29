from __future__ import annotations

import hashlib
import math
import re
from collections import Counter

from pipeline.models import ConversationRecord

TOKEN_RE = re.compile(r"[a-z0-9#-]+")
STOPWORDS = {
    "a",
    "an",
    "and",
    "are",
    "can",
    "for",
    "have",
    "i",
    "is",
    "it",
    "me",
    "my",
    "of",
    "on",
    "or",
    "the",
    "to",
    "you",
}


class Embedder:
    """Local deterministic text vectorizer.

    We deliberately avoid OpenAI here because the enterprise LLM/API key is only
    available inside n8n. These vectors are used only as a fast pre-filter; n8n
    still owns the final LLM verification for borderline cases.
    """

    def __init__(self, dimensions: int = 384) -> None:
        self.dimensions = dimensions

    async def embed_records(self, records: list[ConversationRecord]) -> dict[str, list[float]]:
        return {
            record.conversation_id: self.embed_text(record.normalized_text or record.body)
            for record in records
        }

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        return [self.embed_text(text) for text in texts]

    def embed_text(self, text: str) -> list[float]:
        vector = [0.0] * self.dimensions
        tokens = _tokens(text)
        counts = Counter(tokens + _bigrams(tokens))
        for token, count in counts.items():
            digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
            bucket = int.from_bytes(digest, "big") % self.dimensions
            vector[bucket] += 1.0 + math.log(count)
        norm = math.sqrt(sum(value * value for value in vector))
        if not norm:
            return vector
        return [value / norm for value in vector]


def _tokens(text: str) -> list[str]:
    return [token for token in TOKEN_RE.findall(text.lower()) if token not in STOPWORDS]


def _bigrams(tokens: list[str]) -> list[str]:
    return [f"{left}_{right}" for left, right in zip(tokens, tokens[1:])]
