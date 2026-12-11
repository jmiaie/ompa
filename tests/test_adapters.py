"""Framework adapters in ompa.adapters (LangChain, LlamaIndex, OpenAI Agents SDK).

Each framework test uses ``pytest.importorskip``, so CI (which installs only
``.[dev]``) skips them. The standalone tests run everywhere.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import subprocess
import sys
from pathlib import Path

import pytest

from ompa import Ompa

FRAMEWORK_MODULES = ("langchain_core", "llama_index", "agents")


@pytest.fixture()
def vault(tmp_path):
    """A temp vault with three notes, one about Postgres."""
    path = tmp_path / "vault"
    ao = Ompa(vault_path=path, enable_semantic=False)
    ao.session_start()
    ao.write(
        content="We decided to use Postgres over MySQL for the main database.", tags=["decision"]
    )
    ao.write(
        content="The auth service went down for 15 minutes: JWT memory leak.", tags=["incident"]
    )
    ao.write(content="We shipped the bulk export feature ahead of schedule.", tags=["win"])
    return path


def _sources(items) -> list[str]:
    return [Path(str(item)).name for item in items]


# ---------------------------------------------------------------------------
# Without frameworks
# ---------------------------------------------------------------------------


def test_importing_ompa_and_adapters_package_loads_no_framework():
    code = (
        "import sys, ompa, ompa.adapters\n"
        f"bad = [m for m in {FRAMEWORK_MODULES!r} if m in sys.modules]\n"
        "assert not bad, bad\n"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


def test_extras_declared_for_each_adapter():
    try:
        import tomllib
    except ModuleNotFoundError:  # Python 3.10
        pytest.skip("tomllib needs Python 3.11+")
    data = tomllib.loads((Path(__file__).parent.parent / "pyproject.toml").read_text())
    extras = data["project"]["optional-dependencies"]
    assert extras["langchain"][0].startswith("langchain-core")
    assert extras["llamaindex"][0].startswith("llama-index-core")
    assert extras["openai-agents"][0].startswith("openai-agents")


def test_stop_hook_with_relative_vault_path(tmp_path, monkeypatch):
    """The wrap-up hook used to fail on a relative vault path (the adapters' default)."""
    monkeypatch.chdir(tmp_path)
    ao = Ompa(vault_path="rel-vault", enable_semantic=False)
    ao.session_start()
    ao.write(content="The auth service went down for 15 minutes.", tags=["incident"])
    result = ao.stop()
    assert "Brain notes" in result.output


def test_agent_hooks_work_as_context_manager_without_sdk(vault):
    from ompa.adapters.openai_agents import OmpaAgentHooks

    hooks = OmpaAgentHooks(vault_path=vault)
    with hooks as h:
        assert h.session_context
        assert isinstance(h.handle_message("We decided to adopt Redis"), str)
    assert hooks.session_context == ""


# ---------------------------------------------------------------------------
# LangChain
# ---------------------------------------------------------------------------


def test_langchain_retriever_is_a_runnable_retriever(vault):
    pytest.importorskip("langchain_core")
    from langchain_core.documents import Document
    from langchain_core.retrievers import BaseRetriever
    from langchain_core.runnables import RunnableLambda

    from ompa.adapters.langchain import OmpaRetriever

    retriever = OmpaRetriever(vault_path=vault, k=2, enable_semantic=False)
    assert isinstance(retriever, BaseRetriever)
    docs = retriever.invoke("Postgres database")
    assert docs and all(isinstance(d, Document) for d in docs)
    assert "Postgres" in docs[0].page_content
    top = docs[0].metadata
    assert Path(top["source"]).is_file() and Path(top["source"]).is_relative_to(vault)
    assert top["score"] > 0
    assert top["match_type"] == "keyword"

    # LCEL pipe (failed before: the retriever was not a Runnable)
    sources = (retriever | RunnableLambda(lambda ds: [d.metadata["source"] for d in ds])).invoke(
        "Postgres database"
    )
    assert sources[0] == top["source"]

    # Old entry points keep working on every langchain-core version
    assert retriever.get_relevant_documents("Postgres database")[0].metadata == top
    adocs = asyncio.run(retriever.aget_relevant_documents("Postgres database"))
    assert adocs[0].metadata == top
    assert asyncio.run(retriever.ainvoke("Postgres database"))[0].metadata == top


def test_langchain_memory_round_trip(vault):
    pytest.importorskip("langchain_core")
    from langchain_core.messages import SystemMessage

    from ompa.adapters.langchain import OmpaMemory

    memory = OmpaMemory(vault_path=vault)
    assert memory.memory_variables == ["history"]
    loaded = memory.load_memory_variables({"input": "Which database did we pick?"})
    assert isinstance(loaded["history"], str) and loaded["history"]

    before = {p.resolve() for p in vault.rglob("*.md")}
    memory.save_context(
        {"input": "We decided to use Redis for caching"}, {"output": "Noted, Redis it is."}
    )
    new = [p for p in vault.rglob("*.md") if p.resolve() not in before]
    assert len(new) == 1
    text = new[0].read_text()
    assert "Human: We decided to use Redis for caching" in text
    assert "AI: Noted, Redis it is." in text
    assert "langchain" in text

    as_messages = OmpaMemory(vault_path=vault, return_messages=True)
    msgs = as_messages.load_memory_variables({})["history"]
    assert isinstance(msgs[0], SystemMessage)
    memory.clear()
    as_messages.clear()


# ---------------------------------------------------------------------------
# LlamaIndex
# ---------------------------------------------------------------------------


def test_llamaindex_reader_loads_documents(vault):
    pytest.importorskip("llama_index.core")
    from llama_index.core import Document

    from ompa.adapters.llamaindex import OmpaReader

    docs = OmpaReader(vault_path=vault).load_data()
    assert len(docs) >= 3 and all(isinstance(d, Document) for d in docs)
    postgres = [d for d in docs if "Postgres" in d.text]
    assert len(postgres) == 1
    meta = postgres[0].metadata
    assert not Path(meta["source"]).is_absolute()
    assert "decision" in meta["tags"]
    assert postgres[0].doc_id == meta["source"]

    only_wins = OmpaReader(vault_path=vault, tags_filter=["win"]).load_data()
    assert [d for d in only_wins if "bulk export" in d.text]
    assert not [d for d in only_wins if "Postgres" in d.text]

    # Notes OMPA files outside brain/work/org/perf (here reference/) are loaded
    # by default, and can be left out.
    sources = {Path(d.metadata["source"]).parts[0] for d in docs}
    assert sources - {"brain", "work", "org", "perf"}, sources
    named_only = OmpaReader(vault_path=vault, include_other=False).load_data()
    assert {Path(d.metadata["source"]).parts[0] for d in named_only} <= {
        "brain",
        "work",
        "org",
        "perf",
    }
    assert len(named_only) < len(docs)


def test_llamaindex_reader_relative_vault_path(vault, monkeypatch):
    pytest.importorskip("llama_index.core")
    from ompa.adapters.llamaindex import OmpaReader

    monkeypatch.chdir(vault.parent)
    docs = OmpaReader(vault_path=vault.name).load_data()
    assert docs
    assert all(not Path(d.metadata["source"]).is_absolute() for d in docs)


def test_llamaindex_retriever_returns_nodes(vault):
    pytest.importorskip("llama_index.core")
    from llama_index.core.retrievers import BaseRetriever
    from llama_index.core.schema import NodeWithScore, QueryBundle

    from ompa.adapters.llamaindex import OmpaVaultRetriever

    retriever = OmpaVaultRetriever(vault_path=vault, similarity_top_k=2, enable_semantic=False)
    assert isinstance(retriever, BaseRetriever)
    nodes = retriever.retrieve("Postgres database")
    assert nodes and all(isinstance(n, NodeWithScore) for n in nodes)
    top = nodes[0]
    assert "Postgres" in top.node.get_content()
    assert top.node.node_id == str(top.node.metadata["source"])
    assert top.score == top.node.metadata["score"] > 0

    assert retriever.retrieve(QueryBundle("Postgres database"))[0].node.node_id == top.node.node_id
    anodes = asyncio.run(retriever.aretrieve("Postgres database"))
    assert anodes[0].node.node_id == top.node.node_id


def test_llamaindex_retriever_in_query_engine(vault, monkeypatch):
    pytest.importorskip("llama_index.core")
    mock = pytest.importorskip("llama_index.core.llms.mock")
    import llama_index.core as llama_core
    from llama_index.core.query_engine import RetrieverQueryEngine

    # A whitespace tokenizer keeps the test offline (the default downloads a tiktoken file).
    monkeypatch.setattr(llama_core, "global_tokenizer", str.split)

    from ompa.adapters.llamaindex import OmpaVaultRetriever

    retriever = OmpaVaultRetriever(vault_path=vault, similarity_top_k=2, enable_semantic=False)
    engine = RetrieverQueryEngine.from_args(retriever, llm=mock.MockLLM(max_tokens=4))
    response = engine.query("Postgres database")
    assert any("Postgres" in n.node.get_content() for n in response.source_nodes)


# ---------------------------------------------------------------------------
# OpenAI Agents SDK
# ---------------------------------------------------------------------------


def _fake_model_and_tool():
    """A model that calls one tool, then answers. No network, no API key."""
    from agents import function_tool
    from agents.items import ModelResponse
    from agents.models.interface import Model
    from agents.usage import Usage
    from openai.types.responses import (
        ResponseFunctionToolCall,
        ResponseOutputMessage,
        ResponseOutputText,
    )

    class FakeModel(Model):
        def __init__(self):
            self.system_prompts: list[str | None] = []

        async def get_response(self, system_instructions, input, *args, **kwargs):
            self.system_prompts.append(system_instructions)
            if len(self.system_prompts) % 2 == 1:
                output = [
                    ResponseFunctionToolCall(
                        type="function_call",
                        call_id="call-1",
                        name="save_note",
                        arguments=json.dumps({"file_path": "work/active/agent-note.md"}),
                        id="fc-1",
                        status="completed",
                    )
                ]
            else:
                output = [
                    ResponseOutputMessage(
                        id="msg-1",
                        type="message",
                        role="assistant",
                        status="completed",
                        content=[
                            ResponseOutputText(type="output_text", text="done", annotations=[])
                        ],
                    )
                ]
            fields = {f.name for f in dataclasses.fields(ModelResponse)}
            kwargs_out = {"output": output, "usage": Usage()}
            for name in ("response_id", "referenceable_id"):
                if name in fields:
                    kwargs_out[name] = None
            return ModelResponse(**kwargs_out)

        def stream_response(self, *args, **kwargs):  # pragma: no cover - not used
            raise NotImplementedError

    @function_tool
    def save_note(file_path: str) -> str:
        """Pretend to save a note."""
        return "saved"

    return FakeModel(), save_note


def test_openai_agents_hooks_run_with_a_fake_model(vault):
    pytest.importorskip("agents")
    from agents import Agent, RunConfig, Runner
    from agents.lifecycle import AgentHooksBase

    from ompa.adapters.openai_agents import OmpaAgentHooks

    hooks = OmpaAgentHooks(vault_path=vault)
    assert isinstance(hooks, AgentHooksBase)  # the SDK rejects anything else

    tool_calls: list[tuple[str, dict]] = []
    real_post_tool = hooks._ao.post_tool

    def record_post_tool(name, tool_input):
        tool_calls.append((name, tool_input))
        return real_post_tool(name, tool_input)

    hooks._ao.post_tool = record_post_tool
    stops: list[bool] = []
    real_stop = hooks._ao.stop
    hooks._ao.stop = lambda: stops.append(True) or real_stop()

    model, tool = _fake_model_and_tool()
    agent = Agent(name="kai", instructions="BASE", hooks=hooks, model=model, tools=[tool])
    config = RunConfig(tracing_disabled=True)

    result = asyncio.run(Runner.run(agent, "What database did we pick?", run_config=config))
    assert result.final_output == "done"
    first_prompt = model.system_prompts[0]
    assert first_prompt.startswith("BASE\n\n---\n")
    assert len(first_prompt) > len("BASE\n\n---\n")  # vault context is in the system prompt
    assert tool_calls and tool_calls[0][0] == "save_note"
    if tool_calls[0][1]:  # SDKs that expose tool_arguments pass them through
        assert tool_calls[0][1] == {"file_path": "work/active/agent-note.md"}
    assert stops == [True]

    # A second run replaces the context instead of stacking a second copy.
    asyncio.run(Runner.run(agent, "And the cache?", run_config=config))
    assert agent.instructions.count("BASE") == 1
    assert agent.instructions.count("\n\n---\n") == 1
    assert hooks.session_context == ""


def test_openai_agents_hooks_keep_dynamic_instructions(vault):
    pytest.importorskip("agents")
    from ompa.adapters.openai_agents import OmpaAgentHooks

    class FakeAgent:
        name = "dyn"

        @staticmethod
        def instructions(ctx, agent):
            return "dynamic"

    agent = FakeAgent()
    hooks = OmpaAgentHooks(vault_path=vault)
    asyncio.run(hooks.on_start(None, agent))
    assert agent.instructions is FakeAgent.instructions
    assert hooks.session_context
