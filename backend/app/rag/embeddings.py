from functools import lru_cache
from typing import Any


@lru_cache(maxsize=1)
def _get_model() -> Any:
    # Imported lazily: fastembed (and its ONNX runtime) is heavy and
    # only needed when actually embedding — importing the RAG router
    # or seed module must not require it.
    from fastembed import TextEmbedding

    # 384-dimensional fast local embedding model
    return TextEmbedding(model_name="BAAI/bge-small-en-v1.5")


def embed_texts(texts: list[str]) -> list[list[float]]:
    model = _get_model()
    return [vec.tolist() for vec in model.embed(texts)]


def embed_query(text: str) -> list[float]:
    return embed_texts([text])[0]
