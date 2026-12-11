"""
OMPA as a LangChain retriever in an LCEL chain.  No API key needed.

    pip install "ompa[langchain]"
    python examples/langchain_agent/retriever.py

``OmpaRetriever`` is a ``langchain_core`` ``BaseRetriever``, so it pipes into
other runnables. A fake chat model stands in for a real one.
"""

import tempfile
from pathlib import Path

from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.runnables import RunnablePassthrough

from ompa import Ompa
from ompa.adapters.langchain import OmpaRetriever

vault = tempfile.mkdtemp(prefix="ompa-retriever-")
seed = Ompa(vault_path=vault, enable_semantic=False)
seed.write(content="We decided to use Postgres over MySQL for the main database.", tags=["decision"])
seed.write(content="The auth service went down for 15 minutes: JWT memory leak.", tags=["incident"])

retriever = OmpaRetriever(vault_path=vault, k=2, enable_semantic=False)

for doc in retriever.invoke("Postgres database"):
    meta = doc.metadata
    print(f"{Path(meta['source']).relative_to(vault)}  match={meta['match_type']}")


def format_docs(docs):
    return "\n\n".join(d.page_content for d in docs)


prompt = ChatPromptTemplate.from_messages(
    [("system", "Answer from these notes:\n{context}"), ("human", "{question}")]
)
llm = FakeListChatModel(responses=["Postgres, chosen over MySQL."])
chain = (
    {"context": retriever | format_docs, "question": RunnablePassthrough()}
    | prompt
    | llm
    | StrOutputParser()
)
print("answer:", chain.invoke("Which database did we pick?"))
