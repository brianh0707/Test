"""The agent loop: runs any agent on the Claude API, executes its tools, and gates writes
behind attorney approval.

We host the loop ourselves (Messages API, manual loop) so that every save and every docket
entry stops for a human "yes", and so client data only goes to the Messages API.
"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

import anthropic

from . import config, matters
from .agents import MANAGING_PARTNER, SPECIALISTS, Agent

Approver = Callable[[str], bool]
Reporter = Callable[[str], None]


def _schema(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props,
            "required": required if required is not None else list(props),
            "additionalProperties": False}


_STR = {"type": "string"}

CLIENT_TOOLS: dict[str, dict] = {
    "delegate": {
        "name": "delegate",
        "description": (
            "Assign a task to a specialist associate and get their work back. The specialist sees "
            "the matter file but NOT this conversation, so include every fact and instruction they "
            "need. Call several in one turn to run them in parallel."
        ),
        "input_schema": _schema({
            "specialist": {"type": "string", "enum": list(SPECIALISTS)},
            "task": {"type": "string", "description": "Complete, self-contained assignment."},
        }),
    },
    "check_conflicts": {
        "name": "check_conflicts",
        "description": "Search the firm's client and adverse-party database for each name. "
                       "Returns possible matches with a similarity score; empty list means no match.",
        "input_schema": _schema({"names": {"type": "array", "items": _STR}}),
    },
    "save_document": {
        "name": "save_document",
        "description": "Save a finished work product to the matter file (attorney approval required). "
                       "Write the content in Markdown and use a descriptive filename ending in .md, e.g. "
                       "research-memo-lease-termination.md. A Word (.docx) copy is created automatically.",
        "input_schema": _schema({"filename": _STR, "content": _STR}),
    },
    "add_deadline": {
        "name": "add_deadline",
        "description": "Put a deadline on the firm docket for this matter (attorney approval required).",
        "input_schema": _schema({
            "description": _STR,
            "due_date": {"type": "string", "description": "YYYY-MM-DD"},
            "basis": {"type": "string", "description": "Rule/contract clause and how the date was computed."},
        }),
    },
    "list_documents": {
        "name": "list_documents",
        "description": "List the documents in the matter file.",
        "input_schema": _schema({}),
    },
    "read_document": {
        "name": "read_document",
        "description": "Read a document from the matter file by filename. Word and PDF files return their text.",
        "input_schema": _schema({"filename": _STR}),
    },
    "list_deadlines": {
        "name": "list_deadlines",
        "description": "List the docketed deadlines for this matter.",
        "input_schema": _schema({}),
    },
}

SERVER_TOOLS: dict[str, dict] = {
    "web_search": {"type": "web_search_20260318", "name": "web_search", "max_uses": 8},
    "web_fetch": {"type": "web_fetch_20260318", "name": "web_fetch", "max_uses": 8},
}


def tool_defs(agent: Agent) -> list[dict]:
    defs = []
    for name in agent.tools:
        if name in CLIENT_TOOLS:
            defs.append({**CLIENT_TOOLS[name], "strict": True})
        else:
            defs.append(SERVER_TOOLS[name])
    return defs


def matter_briefing(matter_id: str) -> str:
    info = matters.matter_info(matter_id)
    docs = matters.list_documents(matter_id)
    return (
        f"<matter>\n{json.dumps(info, indent=2)}\n</matter>\n"
        f"<documents>{', '.join(docs) or 'none'}</documents>\n"
        f"<deadlines>{json.dumps(matters.list_deadlines(matter_id))}</deadlines>\n"
        f"<recent_activity>\n{matters.read_log(matter_id, 15)}\n</recent_activity>"
    )


class Firm:
    def __init__(self, matter_id: str, approve: Approver, report: Reporter = print,
                 client: anthropic.Anthropic | None = None):
        self.matter_id = matter_id
        self.approve = approve
        self.report = report
        self.client = client or (anthropic.Anthropic(api_key=config.API_KEY) if config.API_KEY
                                 else anthropic.Anthropic())

    # ---------- public ----------

    def instruct(self, instruction: str) -> str:
        """Hand an instruction from the attorney to the Managing Partner."""
        matters.log(self.matter_id, f"Attorney instruction: {instruction[:200]}")
        result = self.run(MANAGING_PARTNER, instruction)
        matters.log(self.matter_id, "Managing Partner reported back.")
        return result

    def run(self, agent: Agent, task: str) -> str:
        messages: list = [{"role": "user", "content": f"{matter_briefing(self.matter_id)}\n\n<task>\n{task}\n</task>"}]
        tools = tool_defs(agent)
        for _ in range(config.MAX_AGENT_TURNS):
            response = self._call(agent, tools, messages)
            messages.append({"role": "assistant", "content": response.content})

            if response.stop_reason == "refusal":
                category = response.stop_details.category if response.stop_details else None
                return f"[{agent.title} declined this task (category: {category}).]"
            if response.stop_reason == "pause_turn":  # server tool (search) mid-flight
                continue
            uses = [b for b in response.content if b.type == "tool_use"]
            if response.stop_reason != "tool_use" or not uses:
                text = "\n".join(b.text for b in response.content if b.type == "text").strip()
                if response.stop_reason == "max_tokens":
                    text += "\n\n[Output was cut off at the length limit - ask for the rest.]"
                return text
            messages.append({"role": "user", "content": self._run_tools(agent, uses)})
        return f"[{agent.title} stopped after {config.MAX_AGENT_TURNS} turns without finishing.]"

    # ---------- internals ----------

    def _call(self, agent: Agent, tools: list[dict], messages: list):
        try:
            return self.client.beta.messages.create(
                model=config.MODEL,
                max_tokens=config.MAX_TOKENS,
                system=agent.system,
                tools=tools,
                messages=messages,
                thinking={"type": "adaptive"},
                output_config={"effort": config.EFFORT or agent.effort},
                cache_control={"type": "ephemeral"},
                # If a safety classifier declines, retry on a fallback model automatically.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except anthropic.AuthenticationError as e:
            raise RuntimeError("Claude API key missing or invalid. Add your key in Settings "
                               "(or run `ant auth login` / set ANTHROPIC_API_KEY).") from e

    def _run_tools(self, agent: Agent, uses: list) -> list[dict]:
        # Delegations run in parallel; everything else (incl. approval prompts) runs in order.
        results: dict[str, dict] = {}
        delegations = [u for u in uses if u.name == "delegate"]
        if delegations:
            with ThreadPoolExecutor(max_workers=len(delegations)) as pool:
                for u, out in zip(delegations, pool.map(self._delegate, delegations)):
                    results[u.id] = out
        for u in uses:
            if u.id not in results:
                results[u.id] = self._execute(agent, u)
        return [results[u.id] for u in uses]  # one user message, original order

    def _delegate(self, use) -> dict:
        key, task = use.input.get("specialist"), use.input.get("task", "")
        specialist = SPECIALISTS.get(key)
        if specialist is None:
            return _result(use, f"Unknown specialist {key!r}.", error=True)
        self.report(f"  -> {specialist.title}: {task[:90]}{'...' if len(task) > 90 else ''}")
        work = self.run(specialist, task)
        matters.log(self.matter_id, f"{specialist.title} completed: {task[:120]}")
        self.report(f"  <- {specialist.title} done")
        return _result(use, work)

    def _execute(self, agent: Agent, use) -> dict:
        if use.name not in agent.tools:
            return _result(use, f"{agent.title} may not use {use.name}.", error=True)
        args, mid = use.input, self.matter_id
        try:
            if use.name == "check_conflicts":
                hits = matters.check_conflicts(args["names"])
                matters.log(mid, f"Conflicts check on {len(args['names'])} names: {len(hits)} hit(s)")
                return _result(use, json.dumps(hits) if hits else "No matches found.")
            if use.name == "save_document":
                preview = args["content"][:600]
                if not self.approve(f"Save document '{args['filename']}' to matter {mid}?\n---\n{preview}\n---"):
                    return _result(use, "Attorney declined to save this document. Ask what to change.")
                return _result(use, f"Saved as {' and '.join(matters.save_document(mid, args['filename'], args['content']))}.")
            if use.name == "add_deadline":
                if not self.approve(f"Add deadline {args['due_date']}: {args['description']}\n"
                                    f"Basis: {args['basis']}"):
                    return _result(use, "Attorney declined this deadline. Do not docket it.")
                return _result(use, json.dumps(matters.add_deadline(mid, args["description"], args["due_date"], args["basis"])))
            if use.name == "list_documents":
                return _result(use, json.dumps(matters.list_documents(mid)))
            if use.name == "read_document":
                return _result(use, matters.read_document(mid, args["filename"]))
            if use.name == "list_deadlines":
                return _result(use, json.dumps(matters.list_deadlines(mid)))
        except Exception as e:  # report any file problem back to the agent instead of crashing
            return _result(use, f"Error: {e}", error=True)
        return _result(use, f"Unknown tool {use.name}.", error=True)


def _result(use, content: str, error: bool = False) -> dict:
    out = {"type": "tool_result", "tool_use_id": use.id, "content": content}
    if error:
        out["is_error"] = True
    return out
