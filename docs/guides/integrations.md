# Framework integrations

OMPA ships adapters for LangChain, LlamaIndex and the OpenAI Agents SDK in `ompa.adapters`. Each framework is an optional extra; `pip install ompa` installs none of them, and importing `ompa` imports no framework.

| Framework | Install | Classes |
|:---|:---|:---|
| LangChain | `pip install "ompa[langchain]"` | `OmpaRetriever`, `OmpaMemory` |
| LlamaIndex | `pip install "ompa[llamaindex]"` | `OmpaReader`, `OmpaVaultRetriever` |
| OpenAI Agents SDK | `pip install "ompa[openai-agents]"` | `OmpaAgentHooks` |

Every adapter takes a `vault_path` (default `"."`). The retrievers search with OMPA's keyword index, plus local semantic search when `enable_semantic=True` (the default) and `ompa[semantic]` is installed; pass `enable_semantic=False` for keyword only. No adapter calls a paid API.

Runnable examples, none of which need an API key:

| Example | Shows |
|:---|:---|
| [`examples/langchain_agent/retriever.py`](https://github.com/jmiaie/ompa/blob/main/examples/langchain_agent/retriever.py) | `OmpaRetriever` in an LCEL chain |
| [`examples/langchain_agent/ompa_memory.py`](https://github.com/jmiaie/ompa/blob/main/examples/langchain_agent/ompa_memory.py) | `OmpaMemory` around a chain |
| [`examples/llamaindex/reader_and_retriever.py`](https://github.com/jmiaie/ompa/blob/main/examples/llamaindex/reader_and_retriever.py) | `OmpaReader` and `OmpaVaultRetriever` |
| [`examples/openai_agents/hooks_demo.py`](https://github.com/jmiaie/ompa/blob/main/examples/openai_agents/hooks_demo.py) | `OmpaAgentHooks` on an agent run |

The LangChain and agents examples use a fake model in place of a real one, so they show the wiring end to end. Swap in your own model to use them for real.

## LangChain

### OmpaRetriever

A `langchain_core.retrievers.BaseRetriever`, so it is a Runnable: `invoke`, `ainvoke`, `batch` and LCEL pipes all work.

```python
from ompa.adapters.langchain import OmpaRetriever

retriever = OmpaRetriever(vault_path="./workspace", k=5)
docs = retriever.invoke("What database did we pick?")
docs[0].page_content          # the note text
docs[0].metadata["source"]    # path of the note
docs[0].metadata["score"]     # OMPA's search score
docs[0].metadata["match_type"]  # "keyword", "semantic" or "hybrid"

# In a chain
chain = {"context": retriever | format_docs, "question": RunnablePassthrough()} | prompt | llm
```

`get_relevant_documents(query)` and `aget_relevant_documents(query)` still work on every `langchain-core` version, including 1.x, which removed them from `BaseRetriever`. Without `langchain-core`, the retriever returns plain dicts with `page_content` and `metadata`.

### OmpaMemory

A plain memory object with the classic memory interface: `load_memory_variables(inputs)`, `save_context(inputs, outputs)`, `clear()`. It works without LangChain installed.

- `load_memory_variables({"input": question})` starts an OMPA session on first use and returns `{"history": <vault context>}` plus a routing hint for the message. With `return_messages=True` it returns a `SystemMessage`.
- `save_context(inputs, outputs)` classifies the human message and writes the exchange to the vault, tagged with the message type and `langchain`.
- `clear()` runs the wrap-up hook.

LangChain 1.x removed the legacy `BaseMemory` classes and `ConversationChain` (they moved to `langchain-classic`), so call the memory around your chain:

```python
from ompa.adapters.langchain import OmpaMemory

memory = OmpaMemory(vault_path="./workspace")
question = "Which database did we pick?"
history = memory.load_memory_variables({"input": question})["history"]
answer = chain.invoke({"history": history, "input": question})
memory.save_context({"input": question}, {"output": answer})
```

## LlamaIndex

### OmpaReader

Loads vault notes as LlamaIndex `Document`s for any index or pipeline.

```python
from llama_index.core import VectorStoreIndex
from ompa.adapters.llamaindex import OmpaReader

documents = OmpaReader(vault_path="./workspace").load_data()
index = VectorStoreIndex.from_documents(documents)  # needs an embedding model
```

Each document's id and `metadata["source"]` are the note's path inside the vault; `metadata` also has `title`, `date`, `tags` and `vault_path`. Options:

- `include_brain`, `include_work`, `include_org`, `include_perf` (default `True`): load those top-level folders.
- `include_other` (default `True`): load notes anywhere else in the vault, such as `reference/` or the top level. `thinking/` and `templates/` are never loaded.
- `tags_filter=["decision"]`: only notes with at least one of these tags.

### OmpaVaultRetriever

A `llama_index.core.retrievers.BaseRetriever` that searches the vault directly, so no separate index is needed.

```python
from llama_index.core.query_engine import RetrieverQueryEngine
from ompa.adapters.llamaindex import OmpaVaultRetriever

retriever = OmpaVaultRetriever(vault_path="./workspace", similarity_top_k=5)
nodes = retriever.retrieve("What database did we pick?")
nodes[0].score, nodes[0].node.metadata["source"]

engine = RetrieverQueryEngine.from_args(retriever, llm=my_llm)
```

Node ids are note paths; `metadata` has `source`, `score` and `match_type`.

## OpenAI Agents SDK

### OmpaAgentHooks

An `agents.AgentHooks` subclass that runs OMPA's lifecycle around an agent run.

```python
from agents import Agent, Runner
from ompa.adapters.openai_agents import OmpaAgentHooks

hooks = OmpaAgentHooks(vault_path="./workspace")
agent = Agent(name="kai", instructions="You are a helpful assistant.", hooks=hooks)
result = await Runner.run(agent, "Which database did we pick?")
```

| SDK hook | OMPA call |
|:---|:---|
| `on_start` | `session_start()`; the vault context is added to the agent's instructions after a `---` line |
| `on_tool_end` | `post_tool(tool_name, arguments)`, so file writes reach the palace and knowledge graph. Arguments are passed when the SDK provides them (newer releases); otherwise an empty dict |
| `on_handoff` | `handle_message("Handoff from A to B")` |
| `on_end` | `stop()`, the wrap-up hook |

Running the same agent again replaces the vault context rather than adding a second copy. Callable (dynamic) instructions are left alone; read `hooks.session_context` and add it yourself. Pass `inject_context_in_system=False` to keep the instructions unchanged.

Without the SDK, `OmpaAgentHooks` also works as a context manager:

```python
with OmpaAgentHooks(vault_path="./workspace") as hooks:
    context = hooks.session_context
    hint = hooks.handle_message("We decided to use Postgres")
```

## Versions tested

`tests/test_adapters.py` passes with:

| | Newest tested | Oldest tested |
|:---|:---|:---|
| Python | 3.13 | 3.10 |
| `langchain-core` | 1.9.4 | 0.3.0 |
| `llama-index-core` | 0.14.26 | 0.10.0 |
| `openai-agents` | 0.27.0 | 0.2.0 |

CI installs only `.[dev]`, so the framework tests skip there. Run them locally with the extras installed.

## Not covered yet

- CrewAI: no adapter yet.
- `faiss` and `nim` in `ompa.adapters` are search backends, not framework adapters, and are not covered here.
