"""
OMPA framework adapters.

Provides drop-in memory components for popular agent frameworks:

    from ompa.adapters.langchain import OmpaMemory, OmpaRetriever      # ompa[langchain]
    from ompa.adapters.llamaindex import OmpaReader, OmpaVaultRetriever  # ompa[llamaindex]
    from ompa.adapters.openai_agents import OmpaAgentHooks             # ompa[openai-agents]
    from ompa.adapters.nim import NIMEmbeddingBackend                  # ompa[nim]

Importing ``ompa.adapters`` imports no framework. Guide:
https://jmiaie.github.io/ompa/guides/integrations/
"""
