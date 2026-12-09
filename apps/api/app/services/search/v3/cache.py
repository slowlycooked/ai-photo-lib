"""Caches shared by V3 searches. The planner's plan cache lives in ``planner.py``."""
from __future__ import annotations

import threading
import time
from collections import OrderedDict
from typing import Any, Callable, Dict, List, Sequence, Tuple


class EmbeddingCache:
    """Process-wide cache of query embeddings.

    Key: ``(model, dimension, text)``. The same retrieval text is embedded
    once and reused while it stays in the cache; identical texts inside one
    batch are collapsed before the embedding call.
    """

    def __init__(
        self,
        embed_fn: Callable[..., List[List[float]]],
        *,
        ttl_seconds: float = 3600.0,
        max_size: int = 8192,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._embed_fn = embed_fn
        self._ttl = max(0.0, float(ttl_seconds))
        self._max_size = max(1, int(max_size))
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._items: "OrderedDict[Tuple[str, int, str], Tuple[float, List[float]]]" = OrderedDict()
        self.hits = 0
        self.misses = 0

    def set_ttl(self, ttl_seconds: float) -> None:
        self._ttl = max(0.0, float(ttl_seconds))

    def __call__(self, texts: Sequence[str], **kwargs: Any) -> List[List[float]]:
        items = [str(text) for text in texts]
        model = str(kwargs.get("model") or "")
        dimension = int(kwargs.get("expected_dim") or 0)
        now = self._monotonic()
        found: Dict[str, List[float]] = {}
        with self._lock:
            for text in dict.fromkeys(items):
                entry = self._items.get((model, dimension, text))
                if entry is None:
                    continue
                expires_at, vector = entry
                if now >= expires_at:
                    del self._items[(model, dimension, text)]
                    continue
                self._items.move_to_end((model, dimension, text))
                found[text] = vector
        missing = [text for text in dict.fromkeys(items) if text not in found]
        with self._lock:
            self.hits += len(items) - len(missing)
            self.misses += len(missing)
        if missing:
            vectors = self._embed_fn(missing, **kwargs)
            if len(vectors) != len(missing):
                raise RuntimeError(
                    f"Embedding result mismatch: expected {len(missing)} vectors, got {len(vectors)}"
                )
            expires_at = now + self._ttl
            with self._lock:
                for text, vector in zip(missing, vectors):
                    self._items[(model, dimension, text)] = (expires_at, [float(value) for value in vector])
                    self._items.move_to_end((model, dimension, text))
                while len(self._items) > self._max_size:
                    self._items.popitem(last=False)
            found.update({text: [float(value) for value in vector] for text, vector in zip(missing, vectors)})
        return [list(found[text]) for text in items]

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self.hits = 0
            self.misses = 0

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            return {"entries": len(self._items), "hits": self.hits, "misses": self.misses}


# No ``__len__`` on purpose: callers pass this object as ``embed_fn`` and the
# photo side selects it with ``embed_fn or embed_texts``. An empty cache that
# evaluated as false would be silently replaced by the real HTTP client.

__all__ = ["EmbeddingCache"]
