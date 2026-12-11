"""
OMPA lifecycle hooks on an OpenAI Agents SDK agent.  No API key needed.

    pip install "ompa[openai-agents]"
    python examples/openai_agents/hooks_demo.py

``OmpaAgentHooks`` adds the vault context to the agent's instructions when a
run starts, passes tool calls to ``Ompa.post_tool`` and runs the wrap-up hook
when the run ends. A scripted fake model stands in for a real one: it calls
one tool, then answers. With a real model, drop ``model=`` and set your key.
"""

import asyncio
import dataclasses
import json
import tempfile

from agents import Agent, RunConfig, Runner, function_tool
from agents.items import ModelResponse
from agents.models.interface import Model
from agents.usage import Usage
from openai.types.responses import (
    ResponseFunctionToolCall,
    ResponseOutputMessage,
    ResponseOutputText,
)

from ompa import Ompa
from ompa.adapters.openai_agents import OmpaAgentHooks


class ScriptedModel(Model):
    """Calls ``save_note`` once, then answers "done"."""

    def __init__(self):
        self.system_prompts = []

    async def get_response(self, system_instructions, input, *args, **kwargs):
        self.system_prompts.append(system_instructions)
        if len(self.system_prompts) == 1:
            args_json = json.dumps({"file_path": "work/active/agent-note.md"})
            output = [
                ResponseFunctionToolCall(
                    type="function_call", call_id="call-1", name="save_note",
                    arguments=args_json, id="fc-1", status="completed",
                )
            ]
        else:
            text = ResponseOutputText(type="output_text", text="done", annotations=[])
            output = [
                ResponseOutputMessage(
                    id="msg-1", type="message", role="assistant", status="completed",
                    content=[text],
                )
            ]
        fields = {f.name for f in dataclasses.fields(ModelResponse)}
        extra = {k: None for k in ("response_id", "referenceable_id") if k in fields}
        return ModelResponse(output=output, usage=Usage(), **extra)

    def stream_response(self, *args, **kwargs):
        raise NotImplementedError


@function_tool
def save_note(file_path: str) -> str:
    """Pretend to save a note at file_path."""
    return f"saved {file_path}"


vault = tempfile.mkdtemp(prefix="ompa-agents-")
Ompa(vault_path=vault, enable_semantic=False).write(
    content="We decided to use Postgres over MySQL for the main database.", tags=["decision"]
)

hooks = OmpaAgentHooks(vault_path=vault)
calls = []
real_post_tool = hooks._ao.post_tool
hooks._ao.post_tool = lambda name, args: calls.append((name, args)) or real_post_tool(name, args)

model = ScriptedModel()
agent = Agent(
    name="kai", instructions="You are a helpful assistant.", hooks=hooks, model=model,
    tools=[save_note],
)
result = asyncio.run(
    Runner.run(agent, "Which database did we pick?", run_config=RunConfig(tracing_disabled=True))
)

prompt = model.system_prompts[0]
print("final output:", result.final_output)
print("system prompt starts with:", repr(prompt[:40]))
print(f"vault context in system prompt: {len(prompt) - len('You are a helpful assistant.')} characters")
print("post_tool calls:", calls)
