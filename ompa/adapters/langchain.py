"""
LangChain adapters for OMPA.

Provides:
    OmpaMemory     — BaseChatMemory-compatible memory backed by an OMPA vault
    OmpaRetriever  — BaseRetriever wrapping ao.search() for use in RAG chains

Usage:
    pip install "ompa[langchain]"

    from ompa.adapters.langchain import OmpaMemory, OmpaRetriever

    memory = OmpaMemory(vault_path="./workspace")
    retriever = OmpaRetriever(vault_path="./workspace")
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

try:
    from langchain_core.callbacks import CallbackManagerForRetrieverRun
    from langchain_core.documents import Document as _Document
    from langchain_core.retrievers import BaseRetriever as _BaseRetriever
    from pydantic import ConfigDict, PrivateAttr

    _HAS_LANGCHAIN = True
except ImportError:
    _HAS_LANGCHAIN = False


def _require_langchain():
    try:
        import langchain_core  # noqa: F401

        return True
    except ImportError:
        raise ImportError(
            "LangChain is not installed. Install with: pip install ompa[langchain]"
        ) from None


class OmpaMemory:
    """
    LangChain-compatible memory component backed by an OMPA vault.

    Implements the BaseChatMemory interface:
        load_memory_variables(inputs) → dict
        save_context(inputs, outputs) → None
        clear() → None

    It is a plain class (not a ``BaseMemory`` subclass) and works without
    LangChain installed. LangChain 1.x removed the legacy memory classes and
    ``ConversationChain`` (they moved to ``langchain-classic``), so with
    current LangChain call it around your own chain or prompt:

    Example:
        from ompa.adapters.langchain import OmpaMemory

        memory = OmpaMemory(vault_path="./workspace")
        question = "Which database did we pick?"
        context = memory.load_memory_variables({"input": question})["history"]
        answer = my_chain.invoke({"history": context, "input": question})
        memory.save_context({"input": question}, {"output": answer})
    """

    memory_key: str = "history"
    human_prefix: str = "Human"
    ai_prefix: str = "AI"
    return_messages: bool = False
    input_key: str = "input"
    output_key: str = "output"

    def __init__(
        self,
        vault_path: str | Path = ".",
        agent_name: str = "langchain-agent",
        enable_semantic: bool = False,
        memory_key: str = "history",
        return_messages: bool = False,
    ):
        from ompa import Ompa

        self.vault_path = Path(vault_path)
        self.memory_key = memory_key
        self.return_messages = return_messages
        self._ao = Ompa(
            vault_path=vault_path, agent_name=agent_name, enable_semantic=enable_semantic
        )
        self._session_context: str = ""
        self._started = False

    def _ensure_started(self) -> None:
        if not self._started:
            result = self._ao.session_start()
            self._session_context = result.output
            self._started = True

    @property
    def memory_variables(self) -> list[str]:
        return [self.memory_key]

    def load_memory_variables(self, inputs: dict[str, Any]) -> dict[str, Any]:
        """Return vault context as the memory variable injected into the chain."""
        self._ensure_started()

        human_input = inputs.get(self.input_key, "")
        if human_input:
            hint = self._ao.handle_message(human_input)
            context = self._session_context
            if hint.output:
                context += f"\n\n[Memory hint: {hint.output}]"
        else:
            context = self._session_context

        if self.return_messages:
            try:
                from langchain_core.messages import SystemMessage

                return {self.memory_key: [SystemMessage(content=context)]}
            except ImportError:
                pass

        return {self.memory_key: context}

    def save_context(self, inputs: dict[str, Any], outputs: dict[str, Any]) -> None:
        """Classify and persist each exchange to the vault."""
        human_input = inputs.get(self.input_key, "")
        ai_output = outputs.get(self.output_key, outputs.get("response", ""))

        if not human_input:
            return

        c = self._ao.classify(human_input)
        self._ao.write(
            content=f"{self.human_prefix}: {human_input}\n\n{self.ai_prefix}: {ai_output}",
            tags=[c.message_type.value.lower(), "langchain"],
        )

    def clear(self) -> None:
        """Run session stop hook and reset state."""
        if self._started:
            self._ao.stop()
        self._started = False
        self._session_context = ""

    # LangChain duck-typing compatibility
    def dict(self, **kwargs) -> dict:
        return {"memory_key": self.memory_key, "vault_path": str(self.vault_path)}


def _to_documents(results: list) -> list:
    """LangChain Documents (or dicts without LangChain) for OMPA search results."""
    if _HAS_LANGCHAIN:
        return [
            _Document(
                page_content=r.content_excerpt,
                metadata={"source": r.path, "score": r.score, "match_type": r.match_type},
            )
            for r in results
        ]
    return [
        {
            "page_content": r.content_excerpt,
            "metadata": {"source": r.path, "score": r.score, "match_type": r.match_type},
        }
        for r in results
    ]


_RETRIEVER_DOC = """
    LangChain retriever backed by OMPA's search (keyword, plus semantic when enabled).

    With ``langchain-core`` installed this is a real ``BaseRetriever`` (a
    Runnable), so ``invoke``, ``ainvoke``, ``batch`` and LCEL pipes such as
    ``retriever | format_docs`` work. ``get_relevant_documents`` and
    ``aget_relevant_documents`` still work on every LangChain version.
    Without LangChain it returns plain dicts.

    Each Document's ``metadata`` has ``source`` (the note path), ``score`` and
    ``match_type``.

    Example:
        from ompa.adapters.langchain import OmpaRetriever

        retriever = OmpaRetriever(vault_path="./workspace", k=5)
        docs = retriever.invoke("What authentication decisions have we made?")
"""


if _HAS_LANGCHAIN:

    class OmpaRetriever(_BaseRetriever):
        __doc__ = _RETRIEVER_DOC

        model_config = ConfigDict(arbitrary_types_allowed=True)

        vault_path: str = "."
        k: int = 5
        agent_name: str = "langchain-retriever"
        enable_semantic: bool = True
        _ao: Any = PrivateAttr(default=None)

        def __init__(
            self,
            vault_path: str | Path = ".",
            k: int = 5,
            agent_name: str = "langchain-retriever",
            enable_semantic: bool = True,
            **kwargs: Any,
        ):
            super().__init__(
                vault_path=str(vault_path),
                k=k,
                agent_name=agent_name,
                enable_semantic=enable_semantic,
                **kwargs,
            )
            from ompa import Ompa

            self._ao = Ompa(
                vault_path=vault_path, agent_name=agent_name, enable_semantic=enable_semantic
            )

        def _get_relevant_documents(
            self, query: str, *, run_manager: CallbackManagerForRetrieverRun
        ) -> list:
            return _to_documents(self._ao.search(query, limit=self.k))

    # langchain-core 1.x removed the old entry points; keep them for existing callers.
    # Added after the class is built so BaseRetriever.__init_subclass__ on older
    # langchain-core never sees them as an override of _get_relevant_documents.
    if not hasattr(_BaseRetriever, "get_relevant_documents"):

        def _get_relevant_documents_compat(self, query: str, **kwargs: Any) -> list:
            return self.invoke(query, **kwargs)

        async def _aget_relevant_documents_compat(self, query: str, **kwargs: Any) -> list:
            return await self.ainvoke(query, **kwargs)

        OmpaRetriever.get_relevant_documents = _get_relevant_documents_compat  # type: ignore[attr-defined]
        OmpaRetriever.aget_relevant_documents = _aget_relevant_documents_compat  # type: ignore[attr-defined]

else:

    class OmpaRetriever:  # type: ignore[no-redef]
        __doc__ = _RETRIEVER_DOC

        def __init__(
            self,
            vault_path: str | Path = ".",
            k: int = 5,
            agent_name: str = "langchain-retriever",
            enable_semantic: bool = True,
        ):
            from ompa import Ompa

            self.vault_path = str(vault_path)
            self.k = k
            self._ao = Ompa(
                vault_path=vault_path, agent_name=agent_name, enable_semantic=enable_semantic
            )

        def get_relevant_documents(self, query: str) -> list:
            """Return result dicts for the top-k results."""
            return _to_documents(self._ao.search(query, limit=self.k))

        async def aget_relevant_documents(self, query: str) -> list:
            """Async variant; OMPA search is synchronous."""
            return self.get_relevant_documents(query)

        def invoke(self, input: str, config: Any = None, **kwargs: Any) -> list:
            return self.get_relevant_documents(input)
