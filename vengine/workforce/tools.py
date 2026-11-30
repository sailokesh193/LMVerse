"""Tool catalog. Every tool declares its risk so policy can reason about it:

  read            looks at data, no side effects
  write           changes internal state (tickets, the worker's own memory)
  external_write  acts on the outside world (email). Never automatic after untrusted input.

`untrusted_output` marks tools whose results come from outside the organization (web pages):
reading them taints the run, which tightens approval rules for the rest of it.

The ticket / email / knowledge backends here are a self-contained system of record so the
platform runs end to end. Real deployments swap these functions for connectors (Zendesk, Jira,
Gmail, Slack, a CRM) without touching the runtime or the policy layer.
"""

from __future__ import annotations

import ast
import math
import operator
import re
import time
from dataclasses import dataclass, field
from typing import Callable
from urllib.parse import urlparse

from .store import Store, new_id


@dataclass
class ToolContext:
    store: Store
    worker: dict
    run: dict
    grant: dict
    extra: dict = field(default_factory=dict)  # services (workspaces), and `tainted` a tool may set


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    risk: str  # read | write | external_write
    fn: Callable[[ToolContext, dict], str]
    untrusted_output: bool = False
    constraints: dict = field(default_factory=dict)  # constraint name -> description
    # (store, args) -> {"amount": float, "hard": [reasons], "summary": str}: facts read from the system of record so
    # policy can apply amount limits and hard rules without trusting the model's arguments
    assess: Callable | None = None

    def schema(self) -> dict:
        return {"type": "function", "function": {"name": self.name, "description": self.description,
                                                 "parameters": self.parameters}}

    def public(self) -> dict:
        return {"name": self.name, "description": self.description, "risk": self.risk,
                "untrusted_output": self.untrusted_output, "parameters": self.parameters,
                "constraints": self.constraints}


def _obj(props: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


# ---- knowledge ---------------------------------------------------------------------------------

def _tokens(s: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", s.lower())


def knowledge_search(ctx: ToolContext, args: dict) -> str:
    docs = ctx.store.list("knowledge", parent=ctx.worker["id"])
    if not docs:
        return "No knowledge documents are attached to this worker."
    q = set(_tokens(args["query"]))
    n = len(docs)
    df = {t: sum(1 for d in docs if t in set(_tokens(d["title"] + " " + d["text"]))) for t in q}
    scored = []
    for d in docs:
        words = _tokens(d["title"] + " " + d["text"])
        tf = {t: words.count(t) for t in q}
        s = sum((tf[t] / (tf[t] + 1.2)) * math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5)) for t in q if tf[t])
        if s > 0:
            scored.append((s, d))
    scored.sort(key=lambda x: -x[0])
    if not scored:
        return "No matching documents."
    return "\n\n".join(f"[{d['title']}]\n{d['text'][:1200]}" for _, d in scored[:3])


# ---- calculator ---------------------------------------------------------------------------------

_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.Pow: operator.pow, ast.Mod: operator.mod, ast.USub: operator.neg, ast.FloorDiv: operator.floordiv}


def _eval(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        a, b = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and abs(b) > 100:
            raise ValueError("exponent too large")
        return _OPS[type(node.op)](a, b)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval(node.operand))
    raise ValueError("only numbers and + - * / // % ** are allowed")


def calculator(ctx: ToolContext, args: dict) -> str:
    expr = args["expression"]
    if len(expr) > 200:
        raise ValueError("expression too long")
    return str(_eval(ast.parse(expr, mode="eval").body))


# ---- tickets (system of record) -----------------------------------------------------------------

def tickets_list(ctx: ToolContext, args: dict) -> str:
    status = args.get("status")
    ts = ctx.store.list("ticket", status=status, limit=20)
    if not ts:
        return "No tickets."
    return "\n".join(f"{t['id']} [{t['status']}/{t['priority']}] {t['title']}" for t in ts)


def tickets_create(ctx: ToolContext, args: dict) -> str:
    t = ctx.store.put("ticket", {"id": new_id("T"), "status": "open", "title": args["title"][:200],
                                 "body": args.get("body", "")[:4000], "priority": args.get("priority", "normal"),
                                 "created_by": ctx.worker["id"], "run": ctx.run["id"], "comments": []})
    return f"Created ticket {t['id']} ({t['priority']}): {t['title']}"


def tickets_update(ctx: ToolContext, args: dict) -> str:
    t = ctx.store.get("ticket", args["ticket_id"])
    if t is None:
        raise ValueError(f"no ticket {args['ticket_id']}")
    if args.get("status"):
        t["status"] = args["status"]
    if args.get("comment"):
        t["comments"].append({"by": ctx.worker["id"], "at": time.time(), "text": args["comment"][:2000]})
    ctx.store.put("ticket", t)
    return f"Updated {t['id']}: status={t['status']}, {len(t['comments'])} comments"


# ---- email (outbox) ------------------------------------------------------------------------------

def email_send(ctx: ToolContext, args: dict) -> str:
    to = args["to"].strip().lower()
    allowed = ctx.grant.get("constraints", {}).get("allowed_domains")
    if allowed and to.split("@")[-1] not in allowed:
        raise PermissionError(f"recipient domain not allowed by grant (allowed: {allowed})")
    m = ctx.store.put("email", {"id": new_id("M"), "status": "sent", "to": to, "subject": args["subject"][:200],
                                "body": args["body"][:8000], "from_worker": ctx.worker["id"], "run": ctx.run["id"]})
    return f"Email {m['id']} queued to {to}."


# ---- web ----------------------------------------------------------------------------------------

def web_fetch(ctx: ToolContext, args: dict) -> str:
    import httpx

    url = args["url"]
    host = (urlparse(url).hostname or "").lower()
    allowed = ctx.grant.get("constraints", {}).get("allowed_domains") or []
    if urlparse(url).scheme not in ("http", "https"):
        raise PermissionError("only http(s) URLs")
    if not any(host == d or host.endswith("." + d) for d in allowed):
        raise PermissionError(f"domain {host!r} not in this worker's allowlist {allowed}")
    r = httpx.get(url, timeout=15, follow_redirects=False, headers={"User-Agent": "coworker-studio/0.1"})
    text = re.sub(r"<script.*?</script>|<style.*?</style>", " ", r.text, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return f"HTTP {r.status_code}\n{text[:4000]}"


# ---- memory ------------------------------------------------------------------------------------

def memory_write(ctx: ToolContext, args: dict) -> str:
    m = ctx.store.put("memory", {"id": new_id("mem"), "parent": ctx.worker["id"], "text": args["note"][:2000],
                                 "run": ctx.run["id"]})
    return f"Saved note {m['id']}."


def memory_search(ctx: ToolContext, args: dict) -> str:
    q = set(_tokens(args["query"]))
    notes = ctx.store.list("memory", parent=ctx.worker["id"], limit=500)
    hits = [n for n in notes if q & set(_tokens(n["text"]))][:5]
    return "\n".join(f"- {n['text']}" for n in hits) or "No matching notes."


def get_time(ctx: ToolContext, args: dict) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S %Z")


CATALOG: dict[str, Tool] = {t.name: t for t in [
    Tool("knowledge_search", "Search the worker's knowledge base (policies, FAQs, procedures).",
         _obj({"query": {"type": "string"}}, ["query"]), "read", knowledge_search),
    Tool("calculator", "Evaluate an arithmetic expression exactly.",
         _obj({"expression": {"type": "string"}}, ["expression"]), "read", calculator),
    Tool("get_time", "Current date and time.", _obj({}, []), "read", get_time),
    Tool("tickets_list", "List recent tickets, optionally by status.",
         _obj({"status": {"type": "string", "enum": ["open", "pending", "resolved"]}}, []), "read", tickets_list),
    Tool("tickets_create", "Create a ticket in the ticketing system.",
         _obj({"title": {"type": "string"}, "body": {"type": "string"},
               "priority": {"type": "string", "enum": ["low", "normal", "high", "urgent"]}}, ["title"]),
         "write", tickets_create),
    Tool("tickets_update", "Change a ticket's status and/or add a comment.",
         _obj({"ticket_id": {"type": "string"}, "status": {"type": "string", "enum": ["open", "pending", "resolved"]},
               "comment": {"type": "string"}}, ["ticket_id"]), "write", tickets_update),
    Tool("email_send", "Send an email to a customer or colleague.",
         _obj({"to": {"type": "string"}, "subject": {"type": "string"}, "body": {"type": "string"}},
              ["to", "subject", "body"]), "external_write", email_send,
         constraints={"allowed_domains": "recipient domains this worker may email"}),
    Tool("web_fetch", "Fetch a web page (text only) from an allowlisted domain.",
         _obj({"url": {"type": "string"}}, ["url"]), "read", web_fetch, untrusted_output=True,
         constraints={"allowed_domains": "domains this worker may fetch (required)"}),
    Tool("memory_write", "Save a note to the worker's long-term memory.",
         _obj({"note": {"type": "string"}}, ["note"]), "write", memory_write),
    Tool("memory_search", "Search the worker's long-term memory.",
         _obj({"query": {"type": "string"}}, ["query"]), "read", memory_search),
]}
