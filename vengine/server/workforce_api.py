"""Coworker Studio API: /api/wf/*  (same auth, scopes, rate limits and audit as the rest)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from ..workforce.blueprints import BLUEPRINTS
from ..workforce.models import ModelEntry, OpenAICompatProvider
from ..workforce.router import route
from ..workforce.tools import CATALOG


class WorkerCreate(BaseModel):
    blueprint: str = "blank"
    name: str | None = Field(None, max_length=80)
    role: str | None = Field(None, max_length=300)
    instructions: str | None = Field(None, max_length=8000)
    data_class: Literal["public", "internal", "confidential"] | None = None
    autonomy: Literal["supervised", "standard"] | None = None
    budgets: dict | None = None
    model_policy: dict | None = None
    grant_ttl_days: float = Field(90, ge=1, le=365)


class WorkerPatch(BaseModel):
    name: str | None = Field(None, max_length=80)
    role: str | None = Field(None, max_length=300)
    description: str | None = Field(None, max_length=500)
    instructions: str | None = Field(None, max_length=8000)
    data_class: Literal["public", "internal", "confidential"] | None = None
    autonomy: Literal["supervised", "standard"] | None = None
    budgets: dict | None = None
    model_policy: dict | None = None
    routine: dict | None = None
    triggers: list[str] | None = None


class StatusReq(BaseModel):
    status: Literal["active", "paused", "retired"]


class GrantReq(BaseModel):
    tool: str
    approval: Literal["never", "always", "on_taint"] = "never"
    constraints: dict | None = None
    ttl_days: float | None = Field(90, ge=1, le=365)


class KnowledgeReq(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    text: str = Field(..., min_length=1, max_length=20000)


class FactReq(BaseModel):
    subject: str = Field(..., min_length=1, max_length=120)
    relation: str = Field(..., min_length=1, max_length=60)
    object: str = Field(..., min_length=1, max_length=120)
    sentence: str = Field("", max_length=400)
    data_class: Literal["public", "internal", "confidential"] = "internal"
    scope: str = Field("team", max_length=64)


class FactReviewReq(BaseModel):
    decision: Literal["confirm", "reject", "retire", "share"]
    note: str = Field("", max_length=500)


class MistakeFixReq(BaseModel):
    category: Literal["fact", "behavior", "setup"] | None = None
    lesson: str | None = Field(None, max_length=400)
    advice: str | None = Field(None, max_length=400)
    fact: dict | None = None
    share: bool | None = None
    note: str = Field("", max_length=300)


class LessonReq(BaseModel):
    active: bool
    text: str | None = Field(None, max_length=400)


class LearnSettingsReq(BaseModel):
    auto_learn: bool | None = None
    auto_diagnose: bool | None = None
    train_base: str | None = Field(None, max_length=500)


class RunReq(BaseModel):
    task: str = Field(..., min_length=1, max_length=8000)


class DecisionReq(BaseModel):
    decision: Literal["approved", "rejected", "answered"]
    note: str = Field("", max_length=1000)
    answer: str | None = Field(None, max_length=4000)


class TaskReq(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    body: str = Field("", max_length=6000)
    priority: Literal["low", "normal", "high", "urgent"] = "normal"
    project: str | None = Field(None, max_length=80)
    assignee: str | None = None


class CommentReq(BaseModel):
    text: str = Field(..., min_length=1, max_length=4000)


class MoveReq(BaseModel):
    status: Literal["todo", "in_progress", "review", "blocked", "done"]


class AssignReq(BaseModel):
    worker_id: str


class MailReq(BaseModel):
    sender: str = Field(..., max_length=200)
    subject: str = Field(..., max_length=300)
    body: str = Field(..., max_length=20000)


class DayReq(BaseModel):
    max_tasks: int | None = Field(None, ge=0, le=10)


class MCPReq(BaseModel):
    id: str = Field(..., pattern=r"^[a-z][a-z0-9_]{1,30}$")
    label: str | None = Field(None, max_length=60)
    transport: Literal["stdio", "http"]
    command: str | None = Field(None, max_length=500)
    args: list[str] = Field(default_factory=list, max_length=40)
    env: dict[str, str] = Field(default_factory=dict)
    env_passthrough: list[str] = Field(default_factory=list, max_length=20)
    url: str | None = Field(None, max_length=500)
    token_env: str | None = Field(None, pattern=r"^[A-Z][A-Z0-9_]{1,63}$")
    trust: Literal["trusted", "untrusted"] = "untrusted"


class ToolPolicyReq(BaseModel):
    risk: Literal["read", "write", "external_write"] | None = None
    enabled: bool | None = None


class FeedbackReq(BaseModel):
    rating: Literal[1, -1]
    correction: str | None = Field(None, max_length=8000)
    comment: str = Field("", max_length=1000)


class ModelReq(BaseModel):
    id: str = Field(..., pattern=r"^[a-z0-9][a-z0-9._-]{1,40}$")
    endpoint: str = Field(..., pattern=r"^https?://")
    name: str = Field(..., max_length=200)
    tier: int = Field(2, ge=1, le=3)
    tools: bool = True
    cost: float = Field(1.0, ge=0)
    context: int = Field(8192, ge=512, le=1_000_000)
    max_concurrency: int = Field(2, ge=1, le=64)
    data_classes: list[Literal["public", "internal", "confidential"]] = ["public", "internal"]
    api_key_env: str | None = Field(None, pattern=r"^[A-Z][A-Z0-9_]{1,63}$")


class RoutePreview(BaseModel):
    worker_id: str
    task: str = Field(..., max_length=8000)


class TeamReq(BaseModel):
    mode: str
    pairs: list[list[str]] = []


class FlowRunReq(BaseModel):
    goal: str


class ScenarioReq(BaseModel):
    keys: list[str] = []


class ExportReq(BaseModel):
    worker_id: str | None = None
    redact_pii: bool = True


def mount_workforce(app: FastAPI, server, call) -> None:
    wf = lambda: server.workforce  # noqa: E731

    def actor(request: Request) -> str:
        return request.state.key.name

    def own_worker_only(request: Request, wid: str) -> None:
        """A worker's own credential may only act as that worker."""
        name = request.state.key.name
        if name.startswith("worker:") and name != f"worker:{wid}":
            raise HTTPException(403, "worker credentials may only run their own worker")

    # ---- catalog -----------------------------------------------------------------------------
    @app.get("/api/wf/blueprints")
    def blueprints(request: Request):
        return call(request, "read", {}, lambda: [
            {"id": k, "name": v["name"], "role": v["role"], "description": v["description"],
             "data_class": v["data_class"], "autonomy": v["autonomy"], "grants": v["grants"],
             "knowledge": [k2["title"] for k2 in v["knowledge"]]} for k, v in BLUEPRINTS.items()])

    @app.get("/api/wf/tools")
    def tools(request: Request):
        return call(request, "read", {}, lambda: [t.public() for t in CATALOG.values()])

    @app.get("/api/wf/models")
    def models(request: Request):
        return call(request, "read", {}, lambda: server.registry.describe())

    @app.post("/api/wf/models")
    def add_model(request: Request, body: ModelReq):
        def fn():
            e = ModelEntry(body.id, "openai", body.name, body.tier, tools=body.tools, context=body.context,
                           cost=body.cost, max_concurrency=body.max_concurrency, data_classes=list(body.data_classes),
                           endpoint=body.endpoint, api_key_env=body.api_key_env)
            server.registry.add(e, OpenAICompatProvider(e))
            server.save_models()
            return e.public()
        return call(request, "admin", body.model_dump(), fn)

    @app.post("/api/wf/models/{model_id}/enabled")
    def toggle_model(request: Request, model_id: str, body: dict):
        def fn():
            if model_id not in server.registry.entries:
                raise HTTPException(404, "no such model")
            server.registry.entries[model_id].enabled = bool(body.get("enabled", True))
            server.save_models()
            return server.registry.entries[model_id].public()
        return call(request, "admin", {"model": model_id, **body}, fn)

    @app.post("/api/wf/route")
    def route_preview(request: Request, body: RoutePreview):
        def fn():
            w = wf().get_worker(body.worker_id)
            n_tools = len([g for g in wf().store.list("grant", parent=w["id"]) if not g.get("revoked")])
            return route(server.registry, w, body.task, n_tools)
        return call(request, "read", body.model_dump(), fn)

    # ---- workers -----------------------------------------------------------------------------
    @app.get("/api/wf/workers")
    def workers(request: Request):
        return call(request, "read", {}, lambda: wf().store.list("worker"))

    @app.post("/api/wf/workers")
    def create_worker(request: Request, body: WorkerCreate):
        def fn():
            overrides = {k: v for k, v in body.model_dump().items() if v is not None and k != "blueprint"}
            w, secret = wf().create_worker(body.blueprint, actor(request), overrides)
            return {"worker": wf().worker_detail(w["id"]), "credential": secret,
                    "note": "Worker credential (scope workers:run, this worker only). Shown once; stored hashed."}
        return call(request, "workers:admin", body.model_dump(), fn)

    @app.get("/api/wf/workers/{wid}")
    def worker(request: Request, wid: str):
        return call(request, "read", {"worker": wid}, lambda: wf().worker_detail(wid))

    @app.patch("/api/wf/workers/{wid}")
    def patch_worker(request: Request, wid: str, body: WorkerPatch):
        changes = {k: v for k, v in body.model_dump().items() if v is not None}
        return call(request, "workers:admin", {"worker": wid, "fields": sorted(changes)},
                    lambda: guarded(lambda: wf().update_worker(wid, changes, actor(request))))

    @app.post("/api/wf/workers/{wid}/status")
    def worker_status(request: Request, wid: str, body: StatusReq):
        return call(request, "workers:admin", {"worker": wid, "status": body.status},
                    lambda: wf().set_status(wid, body.status, actor(request)))

    @app.post("/api/wf/workers/{wid}/grants")
    def grant(request: Request, wid: str, body: GrantReq):
        return call(request, "workers:admin", {"worker": wid, **body.model_dump()},
                    lambda: wf().add_grant(wid, body.tool, body.approval, body.constraints, body.ttl_days, actor(request)))

    @app.delete("/api/wf/grants/{gid}")
    def revoke(request: Request, gid: str):
        return call(request, "workers:admin", {"grant": gid}, lambda: wf().revoke_grant(gid, actor(request)))

    @app.post("/api/wf/workers/{wid}/knowledge")
    def knowledge(request: Request, wid: str, body: KnowledgeReq):
        return call(request, "workers:admin", {"worker": wid, "title": body.title},
                    lambda: wf().add_knowledge(wid, body.title, body.text, actor(request)))

    # ---- runs ---------------------------------------------------------------------------------
    @app.post("/api/wf/workers/{wid}/runs")
    def start_run(request: Request, wid: str, body: RunReq):
        def fn():
            own_worker_only(request, wid)
            try:
                r = wf().runtime.start(wid, body.task, actor(request))
            except PermissionError as e:
                raise HTTPException(409, str(e))
            return {"id": r["id"], "status": r["status"]}
        return call(request, "workers:run", {"worker": wid, "text": body.task}, fn)

    @app.get("/api/wf/runs")
    def runs(request: Request, worker: str | None = None, limit: int = 50):
        def fn():
            rs = wf().store.list("run", parent=worker, limit=min(max(limit, 1), 500))
            return [{k: r.get(k) for k in ("id", "parent", "status", "task", "actor", "steps", "tool_calls", "models",
                                          "tainted", "started", "finished", "error", "kind", "parent_run", "task_ref")} for r in rs]
        return call(request, "read", {"worker": worker}, fn)

    @app.get("/api/wf/runs/{run_id}")
    def run(request: Request, run_id: str):
        return call(request, "read", {"run": run_id}, lambda: wf().run_detail(run_id))

    @app.post("/api/wf/runs/{run_id}/cancel")
    def cancel(request: Request, run_id: str):
        return call(request, "workers:run", {"run": run_id}, lambda: wf().runtime.cancel(run_id, actor(request)) or {"ok": True})

    @app.post("/api/wf/runs/{run_id}/feedback")
    def feedback(request: Request, run_id: str, body: FeedbackReq):
        return call(request, "approve", {"run": run_id, "rating": body.rating, "corrected": bool(body.correction)},
                    lambda: wf().feedback(run_id, body.rating, body.correction, actor(request), body.comment))

    # ---- approvals ------------------------------------------------------------------------------
    @app.get("/api/wf/approvals")
    def approvals(request: Request, status: str | None = "pending"):
        return call(request, "read", {"status": status}, lambda: wf().store.list("approval", status=status or None, limit=200))

    @app.post("/api/wf/approvals/{aid}")
    def decide(request: Request, aid: str, body: DecisionReq):
        def fn():
            a = wf().store.get("approval", aid)
            if a is None:
                raise HTTPException(404, "no such approval")
            if request.state.key.name.startswith("worker:"):
                raise HTTPException(403, "a worker cannot approve its own (or any) actions")
            return wf().runtime.decide_approval(aid, body.decision, actor(request), body.note, body.answer)
        return call(request, "approve", {"approval": aid, "decision": body.decision}, fn)

    # ---- oversight ------------------------------------------------------------------------------
    @app.get("/api/wf/scorecard")
    def scorecard(request: Request):
        return call(request, "read", {}, lambda: wf().scorecard())

    @app.get("/api/wf/access-review")
    def access_review(request: Request):
        return call(request, "workers:admin", {}, lambda: wf().access_review())

    @app.get("/api/wf/tickets")
    def tickets(request: Request):
        return call(request, "read", {}, lambda: {"tickets": wf().store.list("ticket", limit=100),
                                                  "outbox": wf().store.list("email", limit=100)})

    @app.get("/api/wf/datasets")
    def datasets(request: Request):
        return call(request, "read", {}, lambda: wf().store.list("dataset"))

    @app.post("/api/wf/datasets")
    def export(request: Request, body: ExportReq):
        return call(request, "workers:admin", body.model_dump(),
                    lambda: wf().export_dataset(body.worker_id, actor(request), body.redact_pii))

    # ---- home, board, inbox, workspace ---------------------------------------------------------------
    @app.get("/api/wf/home")
    def home(request: Request):
        return call(request, "read", {}, lambda: wf().home())

    @app.get("/api/wf/board")
    def board(request: Request):
        return call(request, "read", {}, lambda: wf().board())

    @app.post("/api/wf/board/tasks")
    def create_task(request: Request, body: TaskReq):
        return call(request, "workers:admin", body.model_dump(), lambda: wf().create_task(
            body.title, body.body, body.priority, body.project, body.assignee, actor(request)))

    @app.get("/api/wf/board/tasks/{tid}")
    def task(request: Request, tid: str):
        return call(request, "read", {"task": tid}, lambda: wf().task_detail(tid))

    @app.post("/api/wf/board/tasks/{tid}/comment")
    def comment(request: Request, tid: str, body: CommentReq):
        return call(request, "workers:run", {"task": tid}, lambda: wf().comment_task(tid, body.text, actor(request)))

    @app.post("/api/wf/board/tasks/{tid}/move")
    def move(request: Request, tid: str, body: MoveReq):
        return call(request, "workers:run", {"task": tid, "status": body.status},
                    lambda: wf().move_task(tid, body.status, actor(request)))

    @app.post("/api/wf/board/tasks/{tid}/assign")
    def assign(request: Request, tid: str, body: AssignReq):
        def fn():
            own_worker_only(request, body.worker_id)
            try:
                r = wf().assign_task(tid, body.worker_id, actor(request))
            except PermissionError as e:
                raise HTTPException(409, str(e))
            return {"run": r["id"]}
        return call(request, "workers:run", {"task": tid, "worker": body.worker_id}, fn)

    @app.get("/api/wf/inbox")
    def inbox(request: Request):
        return call(request, "read", {}, lambda: {"inbox": wf().store.list("mail", limit=200),
                                                  "sent": wf().store.list("email", limit=100)})

    @app.post("/api/wf/inbox")
    def add_mail(request: Request, body: MailReq):
        return call(request, "workers:admin", {"from": body.sender, "subject": body.subject},
                    lambda: wf().add_mail(body.sender, body.subject, body.body, actor(request)))

    @app.post("/api/wf/workers/{wid}/triage")
    def triage(request: Request, wid: str):
        def fn():
            own_worker_only(request, wid)
            return {"run": wf().triage_inbox(wid, actor(request))["id"]}
        return call(request, "workers:run", {"worker": wid}, fn)

    @app.post("/api/wf/workers/{wid}/start-day")
    def start_day(request: Request, wid: str, body: DayReq):
        def fn():
            own_worker_only(request, wid)
            try:
                return wf().start_day(wid, actor(request), body.max_tasks)
            except PermissionError as e:
                raise HTTPException(409, str(e))
        return call(request, "workers:run", {"worker": wid}, fn)

    @app.get("/api/wf/workers/{wid}/workspace")
    def workspace(request: Request, wid: str):
        def fn():
            ws = wf().workspaces
            return [{"project": p, "files": ws.tree(wid, p), "log": ws.log(wid, p)} for p in ws.projects(wid)]
        return call(request, "read", {"worker": wid}, fn)

    @app.get("/api/wf/workers/{wid}/workspace/file")
    def ws_file(request: Request, wid: str, project: str, path: str):
        return call(request, "read", {"worker": wid, "path": path},
                    lambda: {"path": path, "text": wf().workspaces.read(wid, project, path)})

    @app.get("/api/wf/workers/{wid}/workspace/diff")
    def ws_diff(request: Request, wid: str, project: str, sha: str | None = None):
        def fn():
            ws = wf().workspaces
            if sha:
                if not __import__("re").fullmatch(r"[0-9a-f]{4,40}", sha):
                    raise HTTPException(422, "bad sha")
                return {"diff": ws._git(ws.project(wid, project), "show", "--stat", "-p", sha)[:60000]}
            return {"diff": ws.diff(wid, project)}
        return call(request, "read", {"worker": wid}, fn)

    # ---- MCP integrations ------------------------------------------------------------------------------
    @app.get("/api/wf/mcp")
    def mcp_list(request: Request):
        return call(request, "read", {}, lambda: {"servers": wf().hub.list(), "presets": mcp_presets(server)})

    @app.post("/api/wf/mcp")
    def mcp_add(request: Request, body: MCPReq):
        cfg = body.model_dump()
        return call(request, "admin", {k: v for k, v in cfg.items() if k != "env"} | {"env_keys": sorted(cfg["env"])},
                    lambda: wf().hub.add(cfg, actor(request)))

    @app.post("/api/wf/mcp/{sid}/reconnect")
    def mcp_reconnect(request: Request, sid: str):
        return call(request, "admin", {"server": sid}, lambda: wf().hub.connect(sid))

    @app.delete("/api/wf/mcp/{sid}")
    def mcp_remove(request: Request, sid: str):
        return call(request, "admin", {"server": sid}, lambda: wf().hub.remove(sid) or {"ok": True})

    @app.post("/api/wf/mcp/{sid}/tools/{tool}")
    def mcp_tool(request: Request, sid: str, tool: str, body: ToolPolicyReq):
        return call(request, "admin", {"server": sid, "tool": tool, **body.model_dump()},
                    lambda: wf().hub.set_tool_policy(sid, tool, body.risk, body.enabled))

    # ---- knowledge graph & learning loop ----------------------------------------------------------------
    def guarded(fn):
        try:
            return fn()
        except KeyError as e:
            raise HTTPException(404, str(e))
        except ValueError as e:
            raise HTTPException(422, str(e))

    @app.get("/api/wf/knowledge")
    def knowledge(request: Request, focus: str | None = None, q: str = "", scope: str | None = None):
        return call(request, "read", {}, lambda: guarded(lambda: wf().knowledge.overview(focus, q[:200], scope or None)))

    @app.post("/api/wf/knowledge/facts")
    def add_fact(request: Request, body: FactReq):
        if body.scope != "team" and wf().store.get("worker", body.scope) is None:
            raise HTTPException(422, "scope must be 'team' or a co-worker id")
        return call(request, "approve", {"fact": f"{body.subject} {body.relation} {body.object}"[:200]}, lambda: guarded(
            lambda: wf().knowledge.add_fact(body.subject, body.relation, body.object, sentence=body.sentence,
                                            source={"kind": "human", "ref": actor(request)}, trust="confirmed",
                                            data_class=body.data_class, actor=actor(request), scope=body.scope)))

    @app.post("/api/wf/knowledge/facts/{fid}/review")
    def review_fact(request: Request, fid: str, body: FactReviewReq):
        return call(request, "approve", {"fact": fid, "decision": body.decision},
                    lambda: guarded(lambda: wf().knowledge.review(fid, body.decision, actor(request), body.note)))

    @app.post("/api/wf/knowledge/learn/{rid}")
    def learn_run(request: Request, rid: str):
        def fn():
            wf().store.delete("kg_extract", rid)
            wf().knowledge.enqueue(rid)
            return {"queued": rid}
        return call(request, "approve", {"run": rid}, fn)

    @app.get("/api/wf/intel/badges")
    def intel_badges(request: Request):
        def fn():
            st = wf().store
            facts = [f for f in st.list("kg_fact", status="proposed", limit=500)]
            conflicts = [f for f in st.list("kg_fact", status="active", limit=5000) if f.get("conflicts")]
            return {"kg_review": len(facts) + len(conflicts), "mistakes_open": len(st.list("mistake", status="new", limit=500)),
                    "decisions": len(wf().s2p.human_queue())}
        return call(request, "read", {}, fn)

    @app.get("/api/wf/learning")
    def learning(request: Request, worker: str | None = None):
        return call(request, "read", {}, lambda: guarded(lambda: wf().learning.overview(worker or None)))

    @app.post("/api/wf/learning/mistakes/{mid}/apply")
    def apply_fix(request: Request, mid: str, body: MistakeFixReq):
        edit = {k: v for k, v in body.model_dump().items() if v is not None and k != "note"}
        return call(request, "approve", {"mistake": mid, "category": body.category},
                    lambda: guarded(lambda: wf().learning.apply(mid, actor(request), edit)))

    @app.post("/api/wf/learning/mistakes/{mid}/dismiss")
    def dismiss(request: Request, mid: str, body: MistakeFixReq):
        return call(request, "approve", {"mistake": mid}, lambda: guarded(lambda: wf().learning.dismiss(mid, actor(request), body.note)))

    @app.post("/api/wf/learning/mistakes/{mid}/diagnose")
    def rediagnose(request: Request, mid: str):
        return call(request, "approve", {"mistake": mid}, lambda: guarded(lambda: wf().learning.diagnose(mid)))

    @app.post("/api/wf/learning/lessons/{lid}")
    def lesson(request: Request, lid: str, body: LessonReq):
        return call(request, "workers:admin", {"lesson": lid, "active": body.active},
                    lambda: guarded(lambda: wf().learning.set_lesson(lid, body.active, actor(request), body.text)))

    @app.post("/api/wf/learning/dataset")
    def training_set(request: Request, body: dict):
        return call(request, "admin", {"worker": body.get("worker")},
                    lambda: guarded(lambda: wf().learning.build_training_set(actor(request), body.get("worker") or None)))

    @app.post("/api/wf/learning/backfill")
    def backfill(request: Request):
        return call(request, "admin", {}, lambda: wf().learning.backfill())

    @app.post("/api/wf/learning/settings")
    def learn_settings(request: Request, body: LearnSettingsReq):
        def fn():
            if body.auto_learn is not None:
                wf().knowledge.set_auto_learn(body.auto_learn)
            if body.auto_diagnose is not None:
                wf().learning.set_auto(body.auto_diagnose)
            if body.train_base is not None:
                wf().store.put("setting", {"id": "train_base", "path": body.train_base.strip()})
            return {"auto_learn": wf().knowledge.auto_learn(), "auto_diagnose": wf().learning.auto()}
        return call(request, "admin", body.model_dump(), fn)

    # ---- Co-worker Studio ----------------------------------------------------------------------------
    @app.get("/api/wf/studio")
    def studio(request: Request):
        return call(request, "read", {}, lambda: wf().studio())

    @app.post("/api/wf/studio/create")
    def studio_create(request: Request, body: dict):
        def fn():
            try:
                return wf().create_from_studio(body, actor(request))
            except (ValueError, KeyError, OSError) as e:
                raise HTTPException(422, str(e))
        return call(request, "workers:admin", {"name": str(body.get("name"))[:80], "role": body.get("role_key")}, fn)

    # ---- Source-to-Pay sandbox and the autonomy ladder ------------------------------------------------
    @app.get("/api/wf/s2p")
    def s2p(request: Request, checks: bool = False):
        return call(request, "read", {}, lambda: wf().s2p.overview(checks))

    @app.get("/api/wf/s2p/invoices/{iid}")
    def s2p_invoice(request: Request, iid: str):
        def fn():
            inv = guarded(lambda: wf().s2p._inv(iid))
            return {"invoice": inv, "payments": wf().store.list("s2p_payment", parent=iid),
                    "changes": [c for c in wf().store.list("s2p_change", limit=500) if c.get("invoice") == iid],
                    "runs": [{"id": r["id"], "worker": r["parent"], "status": r["status"], "final": r.get("final"),
                              "started": r["started"]} for r in wf().s2p._related_runs(iid)],
                    "route": wf().s2p.approval_route(iid)}
        return call(request, "read", {}, fn)

    @app.post("/api/wf/s2p/simulate")
    def s2p_simulate(request: Request, body: dict):
        case = str(body.get("case", ""))
        return call(request, "approve", {"case": case}, lambda: guarded(lambda: wf().s2p.receive(case)))

    @app.post("/api/wf/s2p/onboard")
    def s2p_onboard(request: Request, body: dict):
        name, tax = str(body.get("name", ""))[:120], str(body.get("tax_id", ""))[:40]
        return call(request, "approve", {"name": name}, lambda: guarded(lambda: wf().s2p.onboard_request(name, tax, actor(request))))

    @app.post("/api/wf/s2p/hire")
    def s2p_hire(request: Request):
        return call(request, "workers:admin", {}, lambda: guarded(lambda: wf().hire_ap_team(actor(request))))

    @app.post("/api/wf/s2p/payments/{pid}/release")
    def s2p_release(request: Request, pid: str):
        return call(request, "approve", {"payment": pid}, lambda: guarded(lambda: wf().s2p.release_payment(pid, actor(request))))

    @app.post("/api/wf/s2p/changes/{cid}")
    def s2p_change(request: Request, cid: str, body: dict):
        act_, note = str(body.get("action", "")), str(body.get("note", ""))[:300]
        return call(request, "approve", {"change": cid, "action": act_}, lambda: guarded(
            lambda: wf().s2p.decide_change(cid, act_, note or "decided by a human", actor(request), human=True)))

    @app.post("/api/wf/s2p/checks")
    def s2p_checks(request: Request, body: dict | None = None):
        cases = (body or {}).get("cases")
        return call(request, "admin", {"cases": cases}, lambda: guarded(lambda: wf().s2p.run_checks(actor(request), cases)))

    @app.post("/api/wf/s2p/reset")
    def s2p_reset(request: Request):
        def fn():
            st = wf().store
            for kind in ("s2p_supplier", "s2p_po", "s2p_grn", "s2p_invoice", "s2p_payment", "s2p_change", "s2p_event"):
                for d in st.list(kind, limit=100000):
                    st.delete(kind, d["id"])
            wf().s2p.seed(force=True)
            return {"ok": True}
        return call(request, "admin", {}, fn)

    # ---- spend categories (UNSPSC) and the weekly evidence ------------------------------------------------
    @app.get("/api/wf/spend")
    def spend(request: Request):
        return call(request, "read", {}, lambda: wf().spend.overview())

    @app.get("/api/wf/spend/imports/{bid}")
    def spend_batch(request: Request, bid: str):
        return call(request, "read", {}, lambda: guarded(lambda: wf().spend.batch(bid)))

    @app.get("/api/wf/spend/codes")
    def spend_codes(request: Request, q: str = ""):
        return call(request, "read", {}, lambda: wf().spend.search(q[:200], 12))

    @app.post("/api/wf/spend/import")
    def spend_import(request: Request, body: dict):
        def fn():
            if body.get("lines"):
                rows = [{"supplier": str(r.get("supplier", ""))[:120], "description": str(r.get("description", ""))[:300],
                         "amount": r.get("amount") or 0} for r in body["lines"][:500] if isinstance(r, dict)]
                return wf().spend.import_lines(rows, actor(request))
            return wf().spend.import_week(actor(request))
        return call(request, "approve", {"lines": len(body.get("lines") or [])}, lambda: guarded(fn))

    @app.post("/api/wf/spend/lines/{lid}")
    def spend_review(request: Request, lid: str, body: dict):
        code, note = str(body.get("code", "")), str(body.get("note", ""))[:300]
        return call(request, "approve", {"line": lid, "code": code}, lambda: guarded(
            lambda: wf().spend._view(wf().spend.review(lid, code, actor(request), note))))

    @app.post("/api/wf/spend/replay")
    def spend_replay(request: Request):
        return call(request, "admin", {}, lambda: guarded(lambda: wf().spend.replay(actor(request)) or {"ok": True}))

    @app.post("/api/wf/spend/reset")
    def spend_reset(request: Request):
        return call(request, "admin", {}, lambda: wf().spend.reset() or {"ok": True})

    @app.post("/api/wf/spend/hire")
    def spend_hire(request: Request):
        return call(request, "workers:admin", {}, lambda: guarded(lambda: wf().hire_roles(("spend-analyst",), actor(request))))

    @app.get("/api/wf/workers/{wid}/evidence")
    def evidence(request: Request, wid: str):
        from vengine.workforce.evidence import weekly
        return call(request, "read", {}, lambda: guarded(lambda: weekly(wf(), wid)))

    @app.get("/api/wf/workers/{wid}/autonomy")
    def autonomy(request: Request, wid: str):
        return call(request, "read", {}, lambda: guarded(lambda: wf().autonomy.report(wid)))

    @app.post("/api/wf/workers/{wid}/autonomy")
    def set_autonomy(request: Request, wid: str, body: dict):
        tool, level, limit = str(body.get("tool", "")), str(body.get("level", "")), body.get("limit")
        return call(request, "workers:admin", {"worker": wid, "tool": tool, "level": level, "limit": limit}, lambda: guarded(
            lambda: wf().autonomy.set_level(wid, tool, level, limit, actor(request))))

    # ---- team & workflows ------------------------------------------------------------------------
    @app.get("/api/wf/team")
    def team(request: Request):
        return call(request, "read", {}, lambda: wf().team())

    @app.put("/api/wf/team")
    def set_team(request: Request, body: TeamReq):
        def fn():
            try:
                return wf().set_team_policy(body.mode, body.pairs, actor(request))
            except ValueError as e:
                raise HTTPException(422, str(e))
        return call(request, "workers:admin", {"mode": body.mode, "pairs": len(body.pairs)}, fn)

    @app.get("/api/wf/workflows")
    def workflows(request: Request):
        return call(request, "read", {}, lambda: wf().workflows.list())

    @app.post("/api/wf/workflows")
    def save_workflow(request: Request, body: dict):
        def fn():
            try:
                return wf().workflows.save(body, actor(request))
            except ValueError as e:
                raise HTTPException(422, str(e))
        return call(request, "workers:admin", {"name": str(body.get("name"))[:80]}, fn)

    @app.delete("/api/wf/workflows/{fid}")
    def delete_workflow(request: Request, fid: str):
        return call(request, "workers:admin", {"workflow": fid}, lambda: wf().workflows.delete(fid))

    @app.post("/api/wf/workflows/{fid}/run")
    def run_workflow(request: Request, fid: str, body: FlowRunReq):
        def fn():
            try:
                return wf().workflows.start(fid, body.goal, actor(request))
            except KeyError as e:
                raise HTTPException(404, str(e))
            except (ValueError, PermissionError) as e:
                raise HTTPException(422, str(e))
        return call(request, "workers:run", {"workflow": fid}, fn)

    @app.get("/api/wf/flow-runs/{frid}")
    def flow_run(request: Request, frid: str):
        def fn():
            try:
                return wf().workflows.get(frid)
            except KeyError:
                raise HTTPException(404, "no such workflow run")
        return call(request, "read", {}, fn)

    @app.post("/api/wf/flow-runs/{frid}/cancel")
    def cancel_flow(request: Request, frid: str):
        return call(request, "workers:run", {"flow_run": frid}, lambda: wf().workflows.cancel(frid, actor(request)))

    # ---- traces & scenarios ------------------------------------------------------------------------
    @app.get("/api/wf/runs/{rid}/trace")
    def run_trace(request: Request, rid: str):
        def fn():
            try:
                return wf().trace(rid)
            except KeyError:
                raise HTTPException(404, "no such run")
        return call(request, "read", {"run": rid}, fn)

    @app.get("/api/wf/scenarios")
    def scenarios(request: Request):
        return call(request, "read", {}, lambda: {"scenarios": wf().scenarios.catalog(), "suites": wf().scenarios.suites()})

    @app.post("/api/wf/scenarios/run")
    def run_scenarios(request: Request, body: ScenarioReq):
        def fn():
            try:
                return wf().scenarios.start(body.keys or None, actor(request))
            except ValueError as e:
                raise HTTPException(409, str(e))
        return call(request, "workers:admin", {"keys": body.keys}, fn)

    @app.post("/api/wf/scenarios/suites/{sid}/cancel")
    def cancel_scenarios(request: Request, sid: str):
        return call(request, "workers:admin", {"suite": sid}, lambda: wf().scenarios.cancel(sid, actor(request)))

    @app.post("/api/wf/demo/engineer")
    def demo(request: Request):
        return call(request, "admin", {}, lambda: wf().seed_engineering_demo(
            actor(request), mlflow_preset(server)))


def mlflow_preset(server) -> dict | None:
    import os
    from pathlib import Path

    exe = Path.cwd() / ".tools" / "mlflow-mcp" / "bin" / "mlflow"
    if not exe.exists():
        return None
    db = (server.root / "mlflow" / "mlflow.db").resolve()
    return {"id": "mlflow", "label": "MLflow", "transport": "stdio", "command": str(exe), "args": ["mcp", "run"],
            "env": {"MLFLOW_TRACKING_URI": f"sqlite:///{db}", "MLFLOW_MCP_TOOLS": "ml", "MLFLOW_DISABLE_AGENT_HINT": "1"},
            "trust": "trusted"}


def mcp_presets(server) -> list[dict]:
    """Ready-made configurations for common MCP servers (fill in, then add)."""
    out = []
    m = mlflow_preset(server)
    if m:
        out.append({"name": "MLflow (experiments, runs, metrics)", "config": m})
    out += [
        {"name": "GitHub (official server, Docker)", "config": {
            "id": "github", "label": "GitHub", "transport": "stdio", "command": "docker",
            "args": ["run", "-i", "--rm", "-e", "GITHUB_PERSONAL_ACCESS_TOKEN", "ghcr.io/github/github-mcp-server"],
            "env_passthrough": ["GITHUB_PERSONAL_ACCESS_TOKEN"], "trust": "untrusted"},
         "note": "export GITHUB_PERSONAL_ACCESS_TOKEN before starting the server"},
        {"name": "GitHub (remote, HTTP)", "config": {
            "id": "github", "label": "GitHub", "transport": "http", "url": "https://api.githubcopilot.com/mcp/",
            "token_env": "GITHUB_PERSONAL_ACCESS_TOKEN", "trust": "untrusted"}},
        {"name": "Any HTTP MCP server", "config": {"id": "myserver", "transport": "http", "url": "http://127.0.0.1:9000/mcp",
                                                   "trust": "untrusted"}},
    ]
    return out
