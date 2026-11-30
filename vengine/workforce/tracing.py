"""Turn runs into traces: a tree of timed spans (agent runs, model calls, tool calls, waits, hand-offs)
and an agent graph (who called whom, how often).

Every trace step carries `t` (when it was logged, i.e. when it ended) and, for model and tool steps, a duration,
so spans are reconstructed without extra instrumentation. Delegated runs nest under the hand-off span that started them.
"""

from __future__ import annotations

import time

TOOL_GROUPS = {"board": "Board", "ws": "Workspace", "mail": "Inbox", "knowledge": "Knowledge", "memory": "Memory",
               "tickets": "Tickets", "email": "Email", "web": "Web", "calculator": "Utilities", "get": "Utilities"}


def tool_group(tool: str) -> str:
    if "__" in tool:
        return tool.split("__", 1)[0]
    return TOOL_GROUPS.get(tool.split("_", 1)[0], "Tools")


def root_of(store, run_id: str) -> dict:
    r = store.get("run", run_id)
    if r is None:
        raise KeyError("no such run")
    seen = set()
    while r.get("parent_run") and r["parent_run"] not in seen:
        seen.add(r["id"])
        p = store.get("run", r["parent_run"])
        if p is None:
            break
        r = p
    return r


def build(store, run_id: str) -> dict:
    root = root_of(store, run_id)
    workers = {w["id"]: w["name"] for w in store.list("worker")}
    spans: list[dict] = []
    now = time.time()

    def add(**s):
        s.setdefault("attrs", {})
        spans.append(s)
        return s

    def walk(run: dict, parent: str | None, depth: int):
        end = run.get("finished") or now
        rs = add(id=run["id"], parent=parent, depth=depth, kind="agent", name=workers.get(run["parent"], run["parent"]),
                 label=(run.get("task") or "").split("\n")[0][:140], start=run["started"], end=end,
                 status=run["status"], run=run["id"], worker=workers.get(run["parent"], run["parent"]),
                 attrs={"actor": run.get("actor"), "kind": run.get("kind"), "task_ref": run.get("task_ref"),
                        "final": (run.get("final") or run.get("error") or "")[:2000], "tainted": run.get("tainted")})
        steps = store.list("step", parent=run["id"], newest_first=False)
        open_wait: dict[str, dict] = {}
        queued = None
        for s in steps:
            t, typ, sid = s["t"], s["type"], s["id"]
            if typ == "route":
                if queued:
                    queued["end"] = t
                    queued = None
            elif typ == "queued":
                queued = add(id=sid, parent=rs["id"], depth=depth + 1, kind="wait", name="Queued", label=s.get("reason", ""),
                             start=t, end=t, status="ok", run=run["id"], worker=rs["worker"])
            elif typ == "model":
                dur = (s.get("latency_ms") or 0) / 1000
                calls = [c.get("name") for c in (s.get("tool_calls") or [])]
                add(id=sid, parent=rs["id"], depth=depth + 1, kind="model", name=s.get("model", "model"),
                    label=("→ " + ", ".join(calls)) if calls else "answer", start=t - dur, end=t, status="ok",
                    run=run["id"], worker=rs["worker"],
                    attrs={"prompt_tokens": s.get("prompt_tokens"), "completion_tokens": s.get("completion_tokens"),
                           "text": (s.get("text") or "")[:1500], "tool_calls": calls})
            elif typ == "model_error":
                add(id=sid, parent=rs["id"], depth=depth + 1, kind="error", name=s.get("model", "model"),
                    label=(s.get("error") or "")[:200], start=t, end=t, status="error", run=run["id"], worker=rs["worker"])
            elif typ == "tool":
                dur = (s.get("ms") or 0) / 1000
                add(id=sid, parent=rs["id"], depth=depth + 1, kind="tool", name=s["tool"], group=tool_group(s["tool"]),
                    label=_arg_label(s.get("arguments") or {}), start=t - dur, end=t,
                    status="ok" if s.get("status") == "ok" else "error", run=run["id"], worker=rs["worker"],
                    attrs={"arguments": s.get("arguments"), "output": (s.get("output") or "")[:3000],
                           "untrusted": bool(s.get("tainted"))})
            elif typ == "policy" and s.get("decision") == "deny":
                add(id=sid, parent=rs["id"], depth=depth + 1, kind="blocked", name=s["tool"], label="; ".join(s.get("reasons") or []),
                    start=t, end=t, status="error", run=run["id"], worker=rs["worker"])
            elif typ in ("question", "approval_requested"):
                open_wait[s["approval"]] = add(
                    id=sid, parent=rs["id"], depth=depth + 1, kind="human",
                    name="Question" if typ == "question" else f"Approval: {s.get('tool')}",
                    label=(s.get("question") or "; ".join(s.get("reasons") or []))[:300], start=t, end=now,
                    status="waiting", run=run["id"], worker=rs["worker"],
                    attrs={"question": s.get("question"), "options": s.get("options"), "arguments": s.get("arguments")})
            elif typ in ("answer", "approval_decided"):
                w = open_wait.pop(s.get("approval"), None)
                if w:
                    w["end"] = t
                    w["status"] = "ok" if s.get("decision", "answered") in ("answered", "approved") else "error"
                    w["attrs"].update(by=s.get("by"), answer=s.get("answer"), decision=s.get("decision", "answered"),
                                      note=s.get("note"))
            elif typ == "delegated":
                child = store.get("run", s["child_run"])
                h = add(id=sid, parent=rs["id"], depth=depth + 1, kind="handoff", name=f"Hand-off → {s['worker_name']}",
                        label=(s.get("task") or "")[:200], start=t, end=(child or {}).get("finished") or now,
                        status="ok", run=run["id"], worker=rs["worker"], to=s["worker_name"],
                        attrs={"task": s.get("task"), "child_run": s["child_run"]})
                if child:
                    h["start"] = min(h["start"], child["started"])
                    walk(child, h["id"], depth + 2)
            elif typ == "delegation_result":
                h = next((x for x in spans if x["kind"] == "handoff" and x["attrs"].get("child_run") == s["child_run"]), None)
                if h:
                    h["end"] = t
                    h["status"] = "ok" if s.get("status") == "completed" else "error"
                    h["attrs"]["result"] = s.get("result")
            elif typ == "delegation_refused":
                add(id=sid, parent=rs["id"], depth=depth + 1, kind="blocked", name=f"Hand-off refused: {s.get('worker')}",
                    label=s.get("reason", ""), start=t, end=t, status="error", run=run["id"], worker=rs["worker"])
            elif typ == "guardrail":
                add(id=sid, parent=rs["id"], depth=depth + 1, kind="guardrail", name=s.get("rule", "guardrail"),
                    label=s.get("action", ""), start=t, end=t, status="warn", run=run["id"], worker=rs["worker"])
            elif typ == "error":
                add(id=sid, parent=rs["id"], depth=depth + 1, kind="error", name="error", label=(s.get("error") or "")[:300],
                    start=t, end=t, status="error", run=run["id"], worker=rs["worker"])

    walk(root, None, 0)
    return {"root": root["id"], "selected": run_id, "start": root["started"],
            "end": max(s["end"] for s in spans), "live": any(s["kind"] == "agent" and s["status"] in ("running", "waiting_approval") for s in spans),
            "spans": spans, "graph": graph(spans, root)}


def _arg_label(a: dict) -> str:
    for k in ("path", "command", "task_id", "mail_id", "query", "message", "project"):
        if a.get(k):
            return str(a[k])[:120]
    return ", ".join(f"{k}={str(v)[:40]}" for k, v in list(a.items())[:2])


def graph(spans: list[dict], root: dict) -> dict:
    """Agent graph: human, co-workers, models and tool groups as nodes; calls as weighted edges."""
    nodes: dict[str, dict] = {}
    edges: dict[tuple, dict] = {}

    def node(nid, kind, label, **kw):
        n = nodes.setdefault(nid, {"id": nid, "kind": kind, "label": label, "calls": 0, "ms": 0.0, "errors": 0, **kw})
        return n

    def edge(a, b, kind, ms=0.0, err=False, tokens=0):
        e = edges.setdefault((a, b, kind), {"from": a, "to": b, "kind": kind, "count": 0, "ms": 0.0, "errors": 0, "tokens": 0})
        e["count"] += 1
        e["ms"] += ms
        e["errors"] += int(err)
        e["tokens"] += tokens

    human = "human:" + str(root.get("actor") or "you").replace(" (delegated)", "")
    node(human, "human", str(root.get("actor") or "You"))
    for s in spans:
        if s["kind"] == "agent":
            a = node("agent:" + s["worker"], "agent", s["worker"])
            a["calls"] += 1
            a["depth"] = min(a.get("depth", 99), s["depth"])
            if s["parent"] is None:
                edge(human, a["id"], "assigned")
            continue
        src = "agent:" + s["worker"]
        ms = (s["end"] - s["start"]) * 1000
        if s["kind"] == "model":
            n = node("model:" + s["name"], "model", s["name"])
            n["calls"] += 1
            n["ms"] += ms
            edge(src, n["id"], "model", ms, tokens=(s["attrs"].get("prompt_tokens") or 0) + (s["attrs"].get("completion_tokens") or 0))
        elif s["kind"] == "tool":
            g = s.get("group") or "Tools"
            n = node("tools:" + g, "tool", g, mcp="__" in s["name"])
            n["calls"] += 1
            n["ms"] += ms
            n["errors"] += int(s["status"] == "error")
            n.setdefault("tools", {})
            n["tools"][s["name"]] = n["tools"].get(s["name"], 0) + 1
            edge(src, n["id"], "tool", ms, s["status"] == "error")
        elif s["kind"] == "handoff":
            edge(src, "agent:" + s["to"], "handoff", ms, s["status"] == "error")
        elif s["kind"] == "human":
            edge(src, human, "asks", ms, s["status"] == "error")
        elif s["kind"] == "blocked":
            n = node("policy", "policy", "Policy")
            n["calls"] += 1
            n["errors"] += 1
            edge(src, "policy", "blocked", err=True)
    for n in nodes.values():
        n["ms"] = round(n["ms"])
    return {"nodes": list(nodes.values()), "edges": [{**e, "ms": round(e["ms"])} for e in edges.values()]}
