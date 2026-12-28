import hashlib
import os
import re

import numpy as np

EMBEDDING_MODEL = "text-embedding-3-small"
EMBEDDING_SIZE = 1536

_client = None


def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    norm = np.linalg.norm(a) * np.linalg.norm(b)
    return float(np.dot(a, b) / norm) if norm else 0.0


def local_embedding(text: str) -> np.ndarray:
    """Word-overlap embedding, for running without an OpenAI key.

    It matches shared words, not meaning."""
    vector = np.zeros(EMBEDDING_SIZE)
    for word in re.findall(r"\w+", text.lower()):
        digest = hashlib.sha256(word.encode()).digest()
        vector[int.from_bytes(digest[:4], "big") % EMBEDDING_SIZE] += 1
    return vector


async def get_embedding(text: str) -> np.ndarray:
    global _client
    if not os.getenv("OPENAI_API_KEY"):
        return local_embedding(text)

    if _client is None:
        from openai import AsyncOpenAI

        _client = AsyncOpenAI()

    response = await _client.embeddings.create(
        input=[text.replace("\n", " ")], model=EMBEDDING_MODEL
    )
    return np.array(response.data[0].embedding)
