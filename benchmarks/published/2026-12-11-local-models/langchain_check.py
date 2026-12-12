"""Shipped LangChain retrievers in an LCEL chain, answered by a local model on llama-server.

    pip install "locus-rag[langchain]" "ompa[langchain]" langchain-openai
    llama-server -m MODEL.gguf --jinja -c 8192 --port 8090 &
    python langchain_check.py
"""
import os, sys, tempfile, shutil
from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.runnables import RunnablePassthrough
from langchain_openai import ChatOpenAI

llm = ChatOpenAI(base_url="http://127.0.0.1:8090/v1", api_key="none", model="local", temperature=0)
prompt = ChatPromptTemplate.from_messages([("system", "Answer from the notes only.\n\nNotes:\n{context}"), ("human", "{question}")])
fmt = lambda docs: "\n\n".join(d.page_content for d in docs)

# Locus
from locus import LocusEngine
from locus.integrations.langchain import LocusRetriever
store = tempfile.mkdtemp(prefix="lc-locus-")
engine = LocusEngine(store_path=store)
engine.index(os.path.join(os.path.dirname(os.path.abspath(__file__)), "notes"))
chain = {"context": LocusRetriever(engine=engine, limit=3) | fmt, "question": RunnablePassthrough()} | prompt | llm | StrOutputParser()
print("LOCUS:", chain.invoke("How often are API keys rotated?"))

# OMPA
from ompa import Ompa
from ompa.adapters.langchain import OmpaRetriever
vault = tempfile.mkdtemp(prefix="lc-ompa-")
ao = Ompa(vault_path=vault, enable_semantic=False)
ao.write(content="The VPN client we use is Tailgate. New hires install it on day one.", tags=["onboarding"])
ao.write(content="API keys are rotated every 45 days by the platform team.", tags=["security"])
chain = {"context": OmpaRetriever(vault_path=vault, k=2, enable_semantic=False) | fmt, "question": RunnablePassthrough()} | prompt | llm | StrOutputParser()
print("OMPA:", chain.invoke("Which VPN client do we use?"))
shutil.rmtree(store, ignore_errors=True); shutil.rmtree(vault, ignore_errors=True)
