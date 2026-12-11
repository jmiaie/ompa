"""
OpenAI Agents SDK adapter for OMPA.

Provides:
    OmpaAgentHooks — AgentHooks subclass that wires OMPA into an agent's lifecycle

Usage:
    pip install "ompa[openai-agents]"

    from ompa.adapters.openai_agents import OmpaAgentHooks
    from agents import Agent, Runner

    hooks = OmpaAgentHooks(vault_path="./workspace")
    agent = Agent(name="my-agent", instructions="...", hooks=hooks)
    result = await Runner.run(agent, "We decided to use Postgres")
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

try:  # The SDK rejects hooks that are not AgentHooks instances (openai-agents >= 0.2).
    from agents import AgentHooks as _AgentHooksBase

    _HAS_AGENTS = True
except ImportError:  # Standalone use without the SDK.
    _AgentHooksBase = object
    _HAS_AGENTS = False

_CONTEXT_SEPARATOR = "\n\n---\n"


def _tool_input(context: Any, tool: Any) -> dict[str, Any]:
    """Best-effort tool arguments for ``Ompa.post_tool``.

    Newer SDKs pass a ``ToolContext`` with the raw JSON ``tool_arguments``;
    older ones pass a plain run context, in which case nothing is known.
    """
    raw = getattr(context, "tool_arguments", None)
    if isinstance(raw, str) and raw:
        try:
            parsed = json.loads(raw)
        except ValueError:
            return {"input": raw}
        return parsed if isinstance(parsed, dict) else {"input": parsed}
    tool_in = getattr(tool, "input", None)
    if tool_in is not None:
        return tool_in if isinstance(tool_in, dict) else {"input": str(tool_in)}
    return {}


class OmpaAgentHooks(_AgentHooksBase):  # type: ignore[misc,valid-type]
    """
    OpenAI Agents SDK AgentHooks that wire OMPA into an agent's lifecycle.

    Hooks:
        on_start    → ao.session_start()  (adds vault context to the agent's instructions)
        on_end      → ao.stop()           (persists session summary)
        on_tool_end → ao.post_tool()      (syncs file writes to palace + KG)
        on_handoff  → ao.handle_message() (classifies the handoff)

    When the SDK is installed this is an ``agents.AgentHooks`` subclass, so
    ``Agent(hooks=...)`` accepts it and the hooks the SDK adds later default to
    no-ops. Without the SDK it still works as a context manager.

    The vault context replaces the previous run's context instead of piling
    up, so one ``Agent`` can be run many times. Dynamic (callable)
    instructions are left alone.

    Example:
        from ompa.adapters.openai_agents import OmpaAgentHooks
        from agents import Agent, Runner

        hooks = OmpaAgentHooks(vault_path="./workspace")
        agent = Agent(
            name="Kai",
            instructions="You are a helpful assistant with persistent memory.",
            hooks=hooks,
        )
        result = await Runner.run(agent, "What database decisions have we made?")
    """

    def __init__(
        self,
        vault_path: str | Path = ".",
        agent_name: str = "openai-agent",
        enable_semantic: bool = False,
        inject_context_in_system: bool = True,
    ):
        from ompa import Ompa

        self.vault_path = Path(vault_path)
        self.inject_context_in_system = inject_context_in_system
        self._ao = Ompa(
            vault_path=vault_path, agent_name=agent_name, enable_semantic=enable_semantic
        )
        self._session_context: str | None = None
        # Instructions each agent had before OMPA added context, keyed by id().
        self._base_instructions: dict[int, str] = {}

    # ------------------------------------------------------------------
    # OpenAI Agents SDK AgentHooks interface
    # ------------------------------------------------------------------

    async def on_start(self, context: Any, agent: Any) -> None:
        """Called when the agent starts. Injects vault context."""
        result = self._ao.session_start()
        self._session_context = result.output

        if self.inject_context_in_system and self._session_context:
            try:
                current = getattr(agent, "instructions", "") or ""
                if not isinstance(current, str):
                    return  # dynamic instructions: leave them to the caller
                base = self._base_instructions.get(id(agent))
                if base is None or not current.startswith(base + _CONTEXT_SEPARATOR):
                    base = current  # first run, or the caller changed the instructions
                self._base_instructions[id(agent)] = base
                agent.instructions = base + _CONTEXT_SEPARATOR + self._session_context
            except Exception as e:
                logger.debug("Could not inject context into agent instructions: %s", e)

    async def on_end(self, context: Any, agent: Any, output: Any) -> None:
        """Called when the agent finishes. Persists session summary."""
        self._ao.stop()
        self._session_context = None

    async def on_tool_end(self, context: Any, agent: Any, tool: Any, result: Any) -> None:
        """Called after each tool call. Syncs file writes to palace and KG."""
        try:
            tool_name = getattr(tool, "name", str(tool))
            self._ao.post_tool(tool_name, _tool_input(context, tool))
        except Exception as e:
            logger.debug("OmpaAgentHooks.on_tool_end failed: %s", e)

    async def on_tool_call_result(self, context: Any, agent: Any, tool: Any, result: Any) -> None:
        """Deprecated alias of :meth:`on_tool_end` (the SDK never called this name)."""
        await self.on_tool_end(context, agent, tool, result)

    async def on_handoff(self, context: Any, agent: Any, source: Any) -> None:
        """Called on agent handoff. Classifies the handoff event."""
        try:
            msg = (
                f"Handoff from {getattr(source, 'name', 'unknown')} "
                f"to {getattr(agent, 'name', 'unknown')}"
            )
            self._ao.handle_message(msg)
        except Exception as e:
            logger.debug("OmpaAgentHooks.on_handoff failed: %s", e)

    # ------------------------------------------------------------------
    # Convenience: use as a context manager
    # ------------------------------------------------------------------

    def __enter__(self):
        result = self._ao.session_start()
        self._session_context = result.output
        return self

    def __exit__(self, *_):
        self._ao.stop()
        self._session_context = None

    @property
    def session_context(self) -> str:
        """The vault context string injected at session start."""
        return self._session_context or ""

    def handle_message(self, message: str) -> str:
        """Classify and route a user message. Returns routing hint."""
        result = self._ao.handle_message(message)
        return result.output
