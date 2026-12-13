---
title: OMPA demo
emoji: 🗂️
colorFrom: green
colorTo: blue
sdk: gradio
sdk_version: 6.33.0
python_version: "3.12"
app_file: app.py
pinned: false
license: mit
short_description: Agent memory you can cite, check and erase
tags:
  - agent-memory
  - mcp
  - knowledge-graph
  - audit
---

# OMPA demo

A browser demo of [OMPA](https://github.com/jmiaie/ompa): a memory an AI agent can write to and cite, made of plain Markdown notes, a graph of dated facts and an audit log. No model is called.

Four things to try: remember something and find it again with the file and line it is on, keep a fact that changes over time, see what the audit log says when a note is edited behind the agent's back, and forget a person on request.

- Every visitor gets a private sandbox with five sample memories. Visitors cannot see each other's sandboxes.
- A sandbox is deleted about 30 minutes after you last use it, or at once when you press Reset. Closing the tab does not delete it sooner. Nothing is kept after that.
- Each sandbox takes 20 changes (notes, facts and erasures) and 600 characters per note or question. When every sandbox is in use, the page asks new visitors to try again in a few minutes. One visitor holds at most 5 sandboxes; starting another replaces their oldest. Requests are rate-limited, and some sandbox slots are kept for people using the page when agents are busy.
- This is a public demo server. Please do not type anything private.
- Agents can use it too: the Space is an MCP server at `https://jmiaie-ompa-demo.hf.space/gradio_api/mcp/`. An agent calls `start_sandbox` and passes the id it gets to the other tools, so each agent has its own sandbox with the same limits. For Claude Code: `claude mcp add --transport http ompa-demo https://jmiaie-ompa-demo.hf.space/gradio_api/mcp/`.
- The sample memories are invented and were written for this demo (MIT license).

Run the same examples in a terminal: `uvx ompa@latest demo`.

Source: [`space/` in the OMPA repository](https://github.com/jmiaie/ompa/tree/main/space).
