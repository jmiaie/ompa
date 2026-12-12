"""
Torch-free embedding backend for OMPA (``pip install "ompa[semantic-lite]"``).

Runs the same ``all-MiniLM-L6-v2`` model as the ``semantic`` extra, exported
to ONNX and served by `fastembed <https://github.com/qdrant/fastembed>`_ on
ONNX Runtime (CPU).  No PyTorch, no CUDA wheels.  Selected explicitly with:

    Ompa(vault_path=".", semantic_backend="lite")
    # or, for the CLI and MCP server:
    OMPA_SEMANTIC_BACKEND=lite

Without a selection ("auto") OMPA uses sentence-transformers if it is
installed, else this backend if fastembed is installed, else keyword-only
search.  In 1.3.0 "auto" never chose this backend, so installing the
``semantic-lite`` extra alone changed nothing and search stayed keyword-only
without saying so (2026-12-11 MCP smoke test).  Which packages are installed
is checked without importing them, so a keyword-only install pays nothing.

The index records which model built it (``index_meta.json`` ``"model"``), and
an index built by another model is not loaded: it is rebuilt with this one, so
vectors from different models are never mixed.  Model weights (about 90 MB)
download from the Hugging Face Hub on first use into ``$FASTEMBED_CACHE_PATH``
(default ``~/.cache/fastembed``); after that, ``HF_HUB_OFFLINE=1`` works.
"""

from __future__ import annotations

import importlib.util
import logging
import os
import sys
import threading
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_LITE_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
#: Accepted values of ``Ompa(semantic_backend=...)`` / ``$OMPA_SEMANTIC_BACKEND``.
BACKENDS = ("auto", "lite")
ENV_BACKEND = "OMPA_SEMANTIC_BACKEND"
INSTALL_HINT = (
    'The lite semantic backend needs the optional extra: pip install "ompa[semantic-lite]"'
)

_BACKENDS: dict[tuple[str, int | None], LiteEmbeddingBackend] = {}
_BACKENDS_LOCK = threading.Lock()


def installed(name: str) -> bool:
    """True if ``import name`` would find the package, checked without importing it."""
    if name in sys.modules:
        return sys.modules[name] is not None  # None: an import was blocked (tests)
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def _cache_dir() -> str:
    return os.environ.get("FASTEMBED_CACHE_PATH") or str(Path.home() / ".cache" / "fastembed")


class LiteEmbeddingBackend:
    """An :class:`~ompa.semantic.EmbeddingBackend` on fastembed (ONNX Runtime, no torch).

    The model loads on first use, so constructing one is cheap: fastembed
    itself (about 0.4 s to import) is not imported until then either.
    ``index_model`` is the name the semantic index stores, so an index built
    by this backend is never read with vectors from another model (and vice
    versa).  If the model cannot be loaded (for example no network for the
    first download), ``usable`` turns False and later calls fail at once
    instead of trying again on every search.
    """

    def __init__(self, model_name: str = DEFAULT_LITE_MODEL, threads: int | None = None):
        if not installed("fastembed"):
            raise ImportError(INSTALL_HINT)
        self.model_name = model_name
        self.threads = threads
        self.index_model = f"fastembed:{model_name}"
        self._model: Any = None
        self._failed: Exception | None = None
        self._lock = threading.Lock()

    @property
    def usable(self) -> bool:
        """False once loading the model has failed in this process."""
        return self._failed is None

    def _load(self):
        if self._model is None:
            with self._lock:
                if self._failed is not None:
                    raise RuntimeError(f"fastembed model unavailable: {self._failed}")
                if self._model is None:
                    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
                    try:
                        from fastembed import TextEmbedding

                        self._model = TextEmbedding(
                            self.model_name, cache_dir=_cache_dir(), threads=self.threads
                        )
                    except Exception as e:
                        self._failed = e
                        logger.warning(
                            "Could not load the lite embedding model %s; search is "
                            "keyword-only in this process: %s",
                            self.model_name,
                            e,
                        )
                        raise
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
    ``None`` (sentence-transformers, loaded lazily by the index) when
    sentence-transformers is installed or fastembed is not, and the shared
    fastembed backend when only fastembed is installed.  ``"lite"`` returns
    the fastembed backend and raises :class:`ImportError` with an install hint
    if the extra is missing.  Anything else raises :class:`ValueError`.
    """
    if choice is None:
        choice = os.environ.get(ENV_BACKEND, "")
    choice = (choice or "auto").strip().lower()
    if choice not in BACKENDS:
        raise ValueError(f"semantic_backend must be one of {BACKENDS}, got {choice!r}")
    if choice == "auto":
        if installed("sentence_transformers") or not installed("fastembed"):
            return None
        logger.debug("sentence-transformers not installed; using the lite (fastembed) backend")
    return get_lite_backend()
