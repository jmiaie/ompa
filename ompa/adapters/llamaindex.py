"""
LlamaIndex adapters for OMPA.

Provides:
    OmpaReader          — BaseReader that loads vault notes as LlamaIndex Documents
    OmpaVaultRetriever  — BaseRetriever wrapping ao.search()

Usage:
    pip install "ompa[llamaindex]"

    from ompa.adapters.llamaindex import OmpaReader, OmpaVaultRetriever

    # Load all vault notes as documents
    reader = OmpaReader(vault_path="./workspace")
    documents = reader.load_data()

    # Use as a retriever in a query engine
    retriever = OmpaVaultRetriever(vault_path="./workspace", similarity_top_k=5)
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

try:
    from llama_index.core.retrievers import BaseRetriever as _BaseRetriever
    from llama_index.core.schema import NodeWithScore, TextNode

    _HAS_LLAMAINDEX = True
except ImportError:
    _BaseRetriever = object
    _HAS_LLAMAINDEX = False


_NAMED_FOLDERS = {"brain", "work", "org", "perf"}


class OmpaReader:
    """
    LlamaIndex SimpleDirectoryReader-compatible reader for OMPA vaults.

    Loads vault notes as LlamaIndex Document objects, preserving frontmatter
    as metadata. Integrates with any LlamaIndex pipeline that accepts documents.

    Works standalone (returns dicts) if llama-index-core is not installed.

    Folders: ``include_brain`` / ``include_work`` / ``include_org`` /
    ``include_perf`` select those top-level folders, and ``include_other``
    (default True) selects notes elsewhere in the vault, such as
    ``reference/`` and ``thinking/``, where OMPA also files notes.
    ``templates/`` is never loaded. ``metadata["source"]`` is the path inside
    the vault and is also the document id.

    Example:
        from ompa.adapters.llamaindex import OmpaReader
        from llama_index.core import VectorStoreIndex

        reader = OmpaReader(vault_path="./workspace")
        documents = reader.load_data()
        index = VectorStoreIndex.from_documents(documents)
        engine = index.as_query_engine()
        response = engine.query("What database decisions have we made?")
    """

    def __init__(
        self,
        vault_path: str | Path = ".",
        include_brain: bool = True,
        include_work: bool = True,
        include_org: bool = True,
        include_perf: bool = True,
        tags_filter: list[str] | None = None,
        include_other: bool = True,
    ):
        from ompa import Vault

        self.vault_path = Path(vault_path)
        self._vault = Vault(vault_path)
        self._root = self.vault_path.resolve()
        self._include_other = include_other
        self._include_folders = set()
        if include_brain:
            self._include_folders.add("brain")
        if include_work:
            self._include_folders.add("work")
        if include_org:
            self._include_folders.add("org")
        if include_perf:
            self._include_folders.add("perf")
        self._tags_filter = set(tags_filter) if tags_filter else None

    def _wanted(self, rel_path: Path) -> bool:
        """Whether a note at *rel_path* (inside the vault) passes the folder flags."""
        if not self._include_folders and not self._include_other:
            return True  # no folder flag set: no folder filter (as before)
        top = rel_path.parts[0] if len(rel_path.parts) > 1 else ""
        if top in _NAMED_FOLDERS:
            return top in self._include_folders
        if top == "templates":
            return False
        return self._include_other

    def load_data(self, **kwargs) -> list:
        """
        Load vault notes as LlamaIndex Documents.

        Returns LlamaIndex Document objects if llama-index-core is installed,
        otherwise returns dicts with the same structure.
        """
        notes = self._vault.list_notes()
        documents = []

        for note in notes:
            try:
                rel_path = note.path.resolve().relative_to(self._root)
            except ValueError:
                rel_path = note.path

            # Folder filter, on the path inside the vault
            if not self._wanted(rel_path):
                continue

            # Tags filter
            if self._tags_filter:
                raw_tags = note.frontmatter.get("tags", [])
                note_tags: set[str] = set(raw_tags) if isinstance(raw_tags, list) else set()
                if not (note_tags & self._tags_filter):
                    continue

            metadata = {
                "source": str(rel_path),
                "title": note.path.stem,
                "date": note.frontmatter.get("date", ""),
                "tags": note.frontmatter.get("tags", []),
                "vault_path": str(self.vault_path),
            }

            try:
                from llama_index.core import Document

                documents.append(
                    Document(
                        text=note.content,
                        metadata=metadata,
                        id_=str(rel_path),
                    )
                )
            except ImportError:
                documents.append({"text": note.content, "metadata": metadata})

        logger.info("OmpaReader loaded %d documents from %s", len(documents), self.vault_path)
        return documents


class OmpaVaultRetriever(_BaseRetriever):  # type: ignore[misc,valid-type]
    """
    LlamaIndex retriever backed by OMPA's search (keyword, plus semantic when enabled).

    With ``llama-index-core`` installed this is a real ``BaseRetriever``, so it
    works with ``RetrieverQueryEngine``, callbacks and anything that checks the
    type. ``retrieve`` and ``aretrieve`` accept a string or a ``QueryBundle``.
    Without LlamaIndex it returns plain dicts.

    Each node's id is the note path; ``metadata`` has ``source``, ``score``
    and ``match_type``.

    Example:
        from ompa.adapters.llamaindex import OmpaVaultRetriever
        from llama_index.core.query_engine import RetrieverQueryEngine

        retriever = OmpaVaultRetriever(vault_path="./workspace", similarity_top_k=5)
        engine = RetrieverQueryEngine.from_args(retriever=retriever, llm=my_llm)
        response = engine.query("What authentication decisions have we made?")
    """

    def __init__(
        self,
        vault_path: str | Path = ".",
        similarity_top_k: int = 5,
        agent_name: str = "llamaindex-retriever",
        enable_semantic: bool = True,
        **kwargs: Any,
    ):
        from ompa import Ompa

        if _HAS_LLAMAINDEX:
            super().__init__(**kwargs)
        self._ao = Ompa(
            vault_path=vault_path, agent_name=agent_name, enable_semantic=enable_semantic
        )
        self.similarity_top_k = similarity_top_k

    def _search(self, query: Any) -> list:
        query_str = getattr(query, "query_str", query)
        return self._ao.search(str(query_str), limit=self.similarity_top_k)

    def _retrieve(self, query_bundle: Any) -> list:
        """Return NodeWithScore objects (or dicts if llama_index is not installed)."""
        results = self._search(query_bundle)
        if _HAS_LLAMAINDEX:
            return [
                NodeWithScore(
                    node=TextNode(
                        text=r.content_excerpt,
                        id_=str(r.path),
                        metadata={"source": r.path, "score": r.score, "match_type": r.match_type},
                    ),
                    score=r.score,
                )
                for r in results
            ]
        return [
            {
                "text": r.content_excerpt,
                "score": r.score,
                "metadata": {"source": r.path, "score": r.score, "match_type": r.match_type},
            }
            for r in results
        ]

    if not _HAS_LLAMAINDEX:

        def retrieve(self, query: Any) -> list:
            """Search the vault; *query* is a string."""
            return self._retrieve(query)

        async def aretrieve(self, query: Any) -> list:
            return self.retrieve(query)
