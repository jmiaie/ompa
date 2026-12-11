"""
Torch-free embedding backend for OMPA (``pip install "ompa[semantic-lite]"``).

Runs the same ``all-MiniLM-L6-v2`` model as the ``semantic`` extra, exported
to ONNX and served by `fastembed <https://github.com/qdrant/fastembed>`_ on
ONNX Runtime (CPU).  No PyTorch, no CUDA wheels.  Off unless selected:

    Ompa(vault_path=".", semantic_backend="lite")
    # or, for the CLI and MCP server:
    OMPA_SEMANTIC_BACKEND=lite

Without a selection OMPA behaves as before: sentence-transformers if it is
installed, otherwise keyword-only search.

The index records which model built it (``index_meta.json`` ``"model"``), and
an index built by another model is not loaded: it is rebuilt with this one, so
vectors from different models are never mixed.  Model weights (about 90 MB)
download from the Hugging Face Hub on first use into ``$FASTEMBED_CACHE_PATH``
(default ``~/.cache/fastembed``); after that, ``HF_HUB_OFFLINE=1`` works.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any

DEFAULT_LITE_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
#: Accepted values of ``Ompa(semantic_backend=...)`` / ``$OMPA_SEMANTIC_BACKEND``.
BACKENDS = ("auto", "lite")
ENV_BACKEND = "OMPA_SEMANTIC_BACKEND"
INSTALL_HINT = (
    'The lite semantic backend needs the optional extra: pip install "ompa[semantic-lite]"'
)

_BACKENDS: dict[tuple[str, int | None], LiteEmbeddingBackend] = {}
_BACKENDS_LOCK = threading.Lock()


def _cache_dir() -> str:
    return os.environ.get("FASTEMBED_CACHE_PATH") or str(Path.home() / ".cache" / "fastembed")


class LiteEmbeddingBackend:
    """An :class:`~ompa.semantic.EmbeddingBackend` on fastembed (ONNX Runtime, no torch).

    The model loads on first use, so constructing one is cheap.  ``index_model``
    is the name the semantic index stores, so an index built by this backend
    is never read with vectors from another model (and vice versa).
    """

    def __init__(self, model_name: str = DEFAULT_LITE_MODEL, threads: int | None = None):
        try:
            import fastembed  # noqa: F401 - availability check only; loaded lazily below
        except ImportError as e:
            raise ImportError(INSTALL_HINT) from e
        self.model_name = model_name
        self.threads = threads
        self.index_model = f"fastembed:{model_name}"
        self._model: Any = None
        self._lock = threading.Lock()

    def _load(self):
        if self._model is None:
            with self._lock:
                if self._model is None:
                    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
                    from fastembed import TextEmbedding

                    self._model = TextEmbedding(
                        self.model_name, cache_dir=_cache_dir(), threads=self.threads
                    )
        return self._model

    def encode(self, text: str):
        """Embed one query."""
        return next(iter(self._load().query_embed([text])))

    def encode_batch(self, texts: list[str]) -> list:
        """Embed note chunks for indexing."""
        return list(self._load().passage_embed(list(texts), batch_size=64))


def get_lite_backend(
    model_name: str = DEFAULT_LITE_MODEL, threads: int | None = None
) -> LiteEmbeddingBackend:
    """One shared backend per (model, threads) per process.

    Sharing it lets the MCP server reuse a loaded index between tool calls
    (the index cache is keyed on the backend object) and loads the model once.
    """
    key = (model_name, threads)
    with _BACKENDS_LOCK:
        backend = _BACKENDS.get(key)
        if backend is None:
            backend = LiteEmbeddingBackend(model_name, threads=threads)
            _BACKENDS[key] = backend
        return backend


def resolve_backend(choice: str | None):
    """The embedding backend for ``Ompa(semantic_backend=choice)``.

    ``None`` reads ``$OMPA_SEMANTIC_BACKEND``.  ``"auto"`` (or unset) returns
    ``None``, which keeps the default behaviour.  ``"lite"`` returns the shared
    fastembed backend and raises :class:`ImportError` with an install hint if
    the extra is missing.  Anything else raises :class:`ValueError`.
    """
    if choice is None:
        choice = os.environ.get(ENV_BACKEND, "")
    choice = (choice or "auto").strip().lower()
    if choice not in BACKENDS:
        raise ValueError(f"semantic_backend must be one of {BACKENDS}, got {choice!r}")
    if choice == "auto":
        return None
    return get_lite_backend()
