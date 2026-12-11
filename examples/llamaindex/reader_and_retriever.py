"""
OMPA with LlamaIndex: load the vault as Documents, or retrieve from it.  No API key needed.

    pip install "ompa[llamaindex]"
    python examples/llamaindex/reader_and_retriever.py

``OmpaReader`` feeds any LlamaIndex index. ``OmpaVaultRetriever`` is a
``BaseRetriever`` that searches the vault directly; hand it to
``RetrieverQueryEngine.from_args(retriever, llm=...)`` with your LLM. This
script stops before any LLM call.
"""

import tempfile

from llama_index.core.schema import MetadataMode

from ompa import Ompa
from ompa.adapters.llamaindex import OmpaReader, OmpaVaultRetriever

vault = tempfile.mkdtemp(prefix="ompa-llamaindex-")
seed = Ompa(vault_path=vault, enable_semantic=False)
seed.write(content="We decided to use Postgres over MySQL for the main database.", tags=["decision"])
seed.write(content="The auth service went down for 15 minutes: JWT memory leak.", tags=["incident"])
seed.write(content="We shipped the bulk export feature ahead of schedule.", tags=["win"])

documents = OmpaReader(vault_path=vault).load_data()
print(f"OmpaReader: {len(documents)} documents")
for doc in sorted(documents, key=lambda d: d.doc_id):
    print(f"  {doc.doc_id}  tags={doc.metadata['tags']}")

retriever = OmpaVaultRetriever(vault_path=vault, similarity_top_k=2, enable_semantic=False)
nodes = retriever.retrieve("Postgres database")
print(f"OmpaVaultRetriever: {len(nodes)} node(s) for 'Postgres database'")
top = nodes[0]
print(f"  score={top.score:.3f}  match={top.node.metadata['match_type']}")
print("  text:", top.node.get_content(metadata_mode=MetadataMode.NONE).splitlines()[-1])
