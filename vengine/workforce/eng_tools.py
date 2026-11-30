"""Built-in tools for engineering co-workers: task board, inbox, code workspace, ask-a-human.

Everything else (GitHub, Slack, Jira, Gmail, MLflow, ...) plugs in through MCP servers (mcp_hub).
"""

from __future__ import annotations

import time

from .store import new_id
from .tools import CATALOG, Tool, ToolContext, _obj

COLUMNS = ["todo", "in_progress", "review", "blocked", "done"]


# ---- task board ----------------------------------------------------------------------------------

def _task_line(t: dict) -> str:
    who = t.get("assignee") or "unassigned"
    return f"{t['id']} [{t['status']}] ({t.get('priority', 'normal')}, {who}) {t['title']}"


def board_list(ctx: ToolContext, args: dict) -> str:
    in_scenario = ctx.run.get("actor") == "scenario-script"
    ts = [t for t in ctx.store.list("task", status=args.get("status"), limit=500) if in_scenario or not t.get("scenario")]
    if args.get("mine"):
        ts = [t for t in ts if t.get("assignee") == ctx.worker["id"]]
    order = {"urgent": 0, "high": 1, "normal": 2, "low": 3}
    ts.sort(key=lambda t: (COLUMNS.index(t["status"]) if t["status"] in COLUMNS else 9, order.get(t.get("priority"), 2)))
    return "\n".join(_task_line(t) for t in ts) or "No tasks."


def board_get(ctx: ToolContext, args: dict) -> str:
    t = ctx.store.get("task", args["task_id"])
    if t is None:
        raise ValueError(f"no task {args['task_id']}")
    lines = [_task_line(t), f"project: {t.get('project') or '-'}", "", t.get("body") or "(no description)"]
    if t.get("comments"):
        lines += ["", "Comments:"] + [f"- {c['by']}: {c['text']}" for c in t["comments"][-10:]]
    return "\n".join(lines)


def board_update(ctx: ToolContext, args: dict) -> str:
    t = ctx.store.get("task", args["task_id"])
    if t is None:
        raise ValueError(f"no task {args['task_id']}")
    changed = []
    if args.get("status"):
        t["status"] = args["status"]
        changed.append(f"status -> {args['status']}")
    if args.get("comment"):
        t.setdefault("comments", []).append({"by": ctx.worker["name"], "worker": ctx.worker["id"], "at": time.time(),
                                             "text": args["comment"][:4000], "run": ctx.run["id"]})
        changed.append("comment added")
    if not changed:
        return "nothing to update"
    t.setdefault("runs", [])
    if ctx.run["id"] not in t["runs"]:
        t["runs"].append(ctx.run["id"])
    ctx.store.put("task", t)
    return f"{t['id']}: " + ", ".join(changed)


def board_create(ctx: ToolContext, args: dict) -> str:
    n = len(ctx.store.list("task", limit=100000)) + 1
    prefix = args.get("prefix") or "TASK"
    t = ctx.store.put("task", {"id": f"{prefix}-{n}", "status": "todo", "title": args["title"][:200],
                               "body": args.get("body", "")[:6000], "priority": args.get("priority", "normal"),
                               "project": args.get("project"), "assignee": None, "comments": [],
                               "created_by": ctx.worker["name"], "source": "worker", "runs": [ctx.run["id"]]})
    return f"Created {t['id']}: {t['title']}"


# ---- inbox ----------------------------------------------------------------------------------------

def mail_list(ctx: ToolContext, args: dict) -> str:
    ms = ctx.store.list("mail", limit=50)
    if args.get("unread_only", True):
        ms = [m for m in ms if not m.get("label")]
    return "\n".join(f"{m['id']} | from {m['from']} | {m['subject']}" for m in ms) or "Inbox zero: nothing new."


def mail_read(ctx: ToolContext, args: dict) -> str:
    m = ctx.store.get("mail", args["mail_id"])
    if m is None:
        raise ValueError(f"no mail {args['mail_id']}")
    return f"From: {m['from']}\nSubject: {m['subject']}\n\n{m['body'][:6000]}"


def mail_label(ctx: ToolContext, args: dict) -> str:
    m = ctx.store.get("mail", args["mail_id"])
    if m is None:
        raise ValueError(f"no mail {args['mail_id']}")
    m.update(label=args["label"], summary=args.get("summary", "")[:600], labelled_by=ctx.worker["name"], status="read")
    ctx.store.put("mail", m)
    return f"{m['id']} labelled {args['label']}"


# ---- workspace ------------------------------------------------------------------------------------

def _ws(ctx):
    return ctx.extra["workspaces"]


def _owner(ctx) -> str:
    """Delegated runs work in the delegating co-worker's workspace."""
    return ctx.run.get("workspace_owner") or ctx.worker["id"]


def ws_list(ctx, args):
    files = _ws(ctx).tree(_owner(ctx), args["project"])
    return "\n".join(f"{f['path']} ({f['bytes']} B)" for f in files) or "(empty)"


def ws_read(ctx, args):
    text = _ws(ctx).read(_owner(ctx), args["project"], args["path"])
    lines = text.splitlines()
    return "\n".join(f"{i + 1:4d}  {l}" for i, l in enumerate(lines[:400])) + ("\n…" if len(lines) > 400 else "")


def ws_write(ctx, args):
    return _ws(ctx).write(_owner(ctx), args["project"], args["path"], args["content"])


def _can_write(ctx) -> bool:
    now = time.time()
    return any(g["tool"] == "ws_write" and not g.get("revoked") and (not g.get("expires_at") or g["expires_at"] > now)
               for g in ctx.store.list("grant", parent=ctx.worker["id"]))


def ws_run(ctx, args):
    # A co-worker without write access gets a read-only mount: running code must not become a way to edit files.
    return _ws(ctx).run(_owner(ctx), args["project"], args["command"], timeout=int(args.get("timeout", 120)),
                        writable=_can_write(ctx))


def ws_diff(ctx, args):
    return _ws(ctx).diff(_owner(ctx), args["project"])[:8000]


def ws_commit(ctx, args):
    return _ws(ctx).commit(_owner(ctx), args["project"], args["message"])


def delegate(ctx, args):  # handled by the runtime (starts and awaits another co-worker's run)
    raise RuntimeError("delegate is handled by the runtime")


def ask_human(ctx, args):  # handled by the runtime (pauses the run); never executed directly
    raise RuntimeError("ask_human is handled by the runtime")


_P = {"project": {"type": "string", "description": "project name in your workspace"}}

for t in [
    Tool("board_list", "List tasks on the team board (optionally by status, or only those assigned to you).",
         _obj({"status": {"type": "string", "enum": COLUMNS}, "mine": {"type": "boolean"}}, []), "read", board_list),
    Tool("board_get", "Read one task: description, project and comments.",
         _obj({"task_id": {"type": "string"}}, ["task_id"]), "read", board_get),
    Tool("board_update", "Move a task to another column and/or post a comment on it.",
         _obj({"task_id": {"type": "string"}, "status": {"type": "string", "enum": COLUMNS},
               "comment": {"type": "string"}}, ["task_id"]), "write", board_update),
    Tool("board_create", "Create a new task on the board (status todo).",
         _obj({"title": {"type": "string"}, "body": {"type": "string"}, "project": {"type": "string"},
               "priority": {"type": "string", "enum": ["low", "normal", "high", "urgent"]}}, ["title"]),
         "write", board_create),
    Tool("mail_list", "List inbox emails that have not been triaged yet.",
         _obj({"unread_only": {"type": "boolean"}}, []), "read", mail_list, untrusted_output=True),
    Tool("mail_read", "Read one email in full.", _obj({"mail_id": {"type": "string"}}, ["mail_id"]), "read",
         mail_read, untrusted_output=True),
    Tool("mail_label", "Triage an email: label it and write a one-line summary for your human.",
         _obj({"mail_id": {"type": "string"}, "label": {"type": "string", "enum": ["important", "fyi", "ignore", "suspicious"]},
               "summary": {"type": "string"}}, ["mail_id", "label"]), "write", mail_label),
    Tool("ws_list", "List files in a project of your code workspace.", _obj(_P, ["project"]), "read", ws_list),
    Tool("ws_read", "Read a file (with line numbers).", _obj({**_P, "path": {"type": "string"}}, ["project", "path"]),
         "read", ws_read),
    Tool("ws_write", "Create or overwrite a file with the full new content.",
         _obj({**_P, "path": {"type": "string"}, "content": {"type": "string"}}, ["project", "path", "content"]),
         "write", ws_write),
    Tool("ws_run", "Run a command in the project sandbox (no network): pytest, python, ls, grep, cat, git status/diff/log.",
         _obj({**_P, "command": {"type": "string", "description": "e.g. 'pytest -q'"}}, ["project", "command"]),
         "write", ws_run),
    Tool("ws_diff", "Show uncommitted changes in the project.", _obj(_P, ["project"]), "read", ws_diff),
    Tool("ws_commit", "Commit all changes in the project with a message.",
         _obj({**_P, "message": {"type": "string"}}, ["project", "message"]), "write", ws_commit),
    Tool("ask_human", "Ask your human a question and wait for the answer: use when requirements are unclear, "
         "a decision is needed, or you are blocked. Offer options when you can.",
         _obj({"question": {"type": "string"}, "options": {"type": "array", "items": {"type": "string"}}}, ["question"]),
         "read", ask_human),
    Tool("delegate", "Hand part of your task to another co-worker (e.g. a code review) and get their result back. "
         "They work with their own permissions; for code they see your workspace.",
         _obj({"worker": {"type": "string", "description": "co-worker name or id"},
               "task": {"type": "string", "description": "clear, self-contained instructions incl. project and what to return"},
               "wait": {"type": "boolean", "description": "wait for their result (default true)"}}, ["worker", "task"]),
         "write", delegate, constraints={"allowed_workers": "co-worker ids this worker may delegate to"}),
]:
    CATALOG[t.name] = t
