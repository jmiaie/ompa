"""
OMPA + LangChain: vault memory around a chain.  No API key needed.

    pip install "ompa[langchain]"
    python examples/langchain_agent/ompa_memory.py

Uses ``ompa.adapters.langchain.OmpaMemory``. LangChain 1.x removed the legacy
memory classes and ``ConversationChain``, so the memory is called around the
chain: load the vault context before the call, save the exchange after it.
A fake chat model stands in for a real one; swap in any LangChain chat model.
"""

import tempfile

from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import ChatPromptTemplate

from ompa import Ompa
from ompa.adapters.langchain import OmpaMemory

vault = tempfile.mkdtemp(prefix="ompa-langchain-")
seed = Ompa(vault_path=vault, enable_semantic=False)
seed.write(content="We decided to use Postgres over MySQL for the main database.", tags=["decision"])

memory = OmpaMemory(vault_path=vault)
prompt = ChatPromptTemplate.from_messages(
    [("system", "Vault memory:\n{history}"), ("human", "{input}")]
)
llm = FakeListChatModel(responses=["We picked Postgres over MySQL."])
chain = prompt | llm | StrOutputParser()

question = "Which database did we pick?"
history = memory.load_memory_variables({"input": question})["history"]
answer = chain.invoke({"history": history, "input": question})
memory.save_context({"input": question}, {"output": answer})

print(f"vault context passed to the model: {len(history)} characters")
print(f"answer: {answer}")
saved = sorted(p.relative_to(vault).as_posix() for p in memory.vault_path.rglob("*.md"))
print("notes in the vault:", saved)
memory.clear()
