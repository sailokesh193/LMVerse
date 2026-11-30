"""Workflows: repeatable processes across co-workers, drawn as a graph (built in the visual builder).

A workflow is a directed acyclic graph of steps. A *co-worker step* starts a run for that co-worker with the goal and
the results of every step upstream of it; a *checkpoint* pauses for a human decision (Continue / Stop, plus a note
that downstream steps see). A step starts as soon as all of its inputs are done, so independent branches run in
parallel. All steps share one code workspace (the first co-worker's). Each co-worker acts with its own permissions.

Older workflows saved as a plain list (no ids / `after`) are read as a straight chain.
"""

from __future__ import annotations

import threading
import time

from .store import new_id

STEP_TIMEOUT_S = 3600
ACTIVE = ("running", "waiting")


def normalize(steps: list[dict]) -> list[dict]:
    """Give legacy list-shaped workflows ids, a chain of edges and a left-to-right layout."""
    out = []
    for i, s in enumerate(steps):
        s = dict(s)
        if not s.get("id"):
            s["id"] = f"s{i + 1}"
            s["after"] = [out[-1]["id"]] if out else []
        s.setdefault("after", [])
        s.setdefault("x", 40 + 260 * i)
        s.setdefault("y", 60)
        out.append(s)
    return out


def topo(steps: list[dict]) -> list[dict]:
    """Topological order; raises ValueError on a cycle."""
    by = {s["id"]: s for s in steps}
    indeg = {s["id"]: len(s["after"]) for s in steps}
    ready = sorted([i for i, d in indeg.items() if d == 0], key=lambda i: (by[i]["x"], by[i]["y"]))
    order = []
    while ready:
        i = ready.pop(0)
        order.append(by[i])
        for s in steps:
            if i in s["after"]:
                indeg[s["id"]] -= 1
                if indeg[s["id"]] == 0:
                    ready.append(s["id"])
        ready.sort(key=lambda j: (by[j]["x"], by[j]["y"]))
    if len(order) != len(steps):
        raise ValueError("the connections form a loop; workflows must flow one way")
    return order


def ancestors(steps: list[dict], sid: str) -> set[str]:
    by = {s["id"]: s for s in steps}
    seen, stack = set(), list(by[sid]["after"])
    while stack:
        i = stack.pop()
        if i not in seen and i in by:
            seen.add(i)
            stack += by[i]["after"]
    return seen


class Workflows:
    def __init__(self, svc):
        self.svc = svc
        st = svc.store
        for fr in st.list("flow_run", status="running") + st.list("flow_run", status="waiting"):
            # resume: checkpoints keep waiting; steps whose runs died with the old process are reported as failed
            threading.Thread(target=self._go, args=(fr["id"],), daemon=True, name=fr["id"]).start()

    # ---- definitions --------------------------------------------------------------------------
    def list(self) -> list[dict]:
        out = []
        for wf in self.svc.store.list("workflow", limit=200, newest_first=False):
            wf["steps"] = normalize(wf["steps"])
            wf["runs"] = [self._public(r) for r in self.svc.store.list("flow_run", parent=wf["id"], limit=8)]
            out.append(wf)
        return out

    def save(self, data: dict, actor: str) -> dict:
        name = str(data.get("name", "")).strip()
        if not name:
            raise ValueError("a workflow needs a name")
        steps = normalize(data.get("steps") or [])
        if not steps:
            raise ValueError("a workflow needs at least one step")
        ids = [s["id"] for s in steps]
        if len(set(ids)) != len(ids):
            raise ValueError("step ids must be unique")
        clean = []
        for i, s in enumerate(steps):
            after = [a for a in dict.fromkeys(s.get("after") or []) if a != s["id"]]
            bad = [a for a in after if a not in ids]
            if bad:
                raise ValueError(f"step {i + 1} is connected to a step that doesn't exist")
            base = {"id": str(s["id"])[:40], "after": after, "x": float(s.get("x") or 0), "y": float(s.get("y") or 0)}
            if s.get("kind") == "checkpoint":
                clean.append({**base, "kind": "checkpoint", "name": str(s.get("name") or "Your decision")[:80],
                              "instructions": str(s.get("instructions") or "Continue?")[:2000]})
                continue
            w = self.svc.store.get("worker", s.get("worker") or "")
            if w is None or w["status"] == "retired":
                raise ValueError(f"step {i + 1}: choose an existing co-worker")
            if not str(s.get("instructions", "")).strip():
                raise ValueError(f"step \"{s.get('name') or w['name']}\": say what {w['name']} should do")
            clean.append({**base, "kind": "worker", "worker": w["id"], "name": str(s.get("name") or w["name"])[:80],
                          "instructions": str(s["instructions"])[:4000]})
        if not any(s["kind"] == "worker" for s in clean):
            raise ValueError("a workflow needs at least one co-worker step")
        clean = topo(clean)
        doc = self.svc.store.get("workflow", data["id"]) if data.get("id") else None
        doc = doc or {"id": new_id("flow"), "created_by": actor}
        doc.update(name=name[:120], description=str(data.get("description", ""))[:1000], steps=clean, updated_by=actor)
        return self.svc.store.put("workflow", doc)

    def delete(self, fid: str) -> None:
        self.svc.store.delete("workflow", fid)

    # ---- runs -----------------------------------------------------------------------------------------
    def start(self, fid: str, goal: str, actor: str) -> dict:
        wf = self.svc.store.get("workflow", fid)
        if wf is None:
            raise KeyError("no such workflow")
        if not goal.strip():
            raise ValueError("describe what this workflow run should achieve")
        steps = topo(normalize(wf["steps"]))
        for s in steps:
            if s["kind"] == "worker":
                w = self.svc.store.get("worker", s["worker"])
                if not w or w["status"] != "active":
                    raise PermissionError(f"{(w or {}).get('name', s['worker'])} is not active")
        fr = self.svc.store.put("flow_run", {
            "id": new_id("fr"), "parent": fid, "name": wf["name"], "goal": goal[:6000], "actor": actor,
            "status": "running", "started": time.time(), "finished": None, "error": None,
            "steps": [{**s, "status": "pending", "run": None, "result": None, "started": None, "finished": None}
                      for s in steps]})
        threading.Thread(target=self._go, args=(fr["id"],), daemon=True, name=fr["id"]).start()
        return fr

    def cancel(self, frid: str, actor: str) -> dict:
        fr = self.svc.store.update("flow_run", frid, cancel_requested_by=actor)
        self._halt(fr, actor)
        return fr

    def _halt(self, fr: dict, actor: str) -> None:
        for s in fr["steps"]:
            if s.get("run") and s["status"] == "running":
                self.svc.runtime.cancel(s["run"], actor)
            if s.get("approval") and s["status"] == "waiting":
                try:
                    self.svc.runtime.decide_approval(s["approval"], "rejected", actor, "workflow stopped")
                except (KeyError, ValueError):
                    pass

    def get(self, frid: str) -> dict:
        fr = self.svc.store.get("flow_run", frid)
        if fr is None:
            raise KeyError("no such workflow run")
        return self._public(fr)

    def _public(self, fr: dict) -> dict:
        names = {w["id"]: w["name"] for w in self.svc.store.list("worker")}
        fr["steps"] = normalize(fr["steps"])
        for s in fr["steps"]:
            if s["kind"] == "worker":
                s["worker_name"] = names.get(s["worker"], s["worker"])
        return fr

    def _save(self, fr: dict) -> dict:
        cur = self.svc.store.get("flow_run", fr["id"]) or {}
        fr["cancel_requested_by"] = cur.get("cancel_requested_by")
        return self.svc.store.put("flow_run", fr)

    def _context(self, fr: dict, step: dict) -> str:
        up = ancestors(fr["steps"], step["id"])
        parts = []
        for i, s in enumerate(fr["steps"]):
            if s["id"] in up:
                who = s.get("worker_name") or "Human"
                parts.append(f"Step \"{s['name']}\" ({who}): {str(s.get('result') or '(no result)')[:2500]}")
        return "\n\n".join(parts) or "(you are the first step)"

    # ---- engine: launch every step whose inputs are done, poll, repeat ------------------------------------
    def _go(self, frid: str) -> None:
        st = self.svc.store
        fr = st.get("flow_run", frid)
        fr["steps"] = normalize(fr["steps"])
        names = {w["id"]: w["name"] for w in st.list("worker")}
        for s in fr["steps"]:
            if s["kind"] == "worker":
                s["worker_name"] = names.get(s["worker"], s["worker"])
        owner = next(s["worker"] for s in fr["steps"] if s["kind"] == "worker")  # shared workspace
        by = {s["id"]: s for s in fr["steps"]}
        try:
            while True:
                if (st.get("flow_run", frid) or {}).get("cancel_requested_by"):
                    fr["status"] = "cancelled"
                    self._halt(fr, "workflow cancelled")
                    break
                for s in fr["steps"]:  # launch ready steps
                    if s["status"] == "pending" and all(by[a]["status"] == "done" for a in s["after"]):
                        s["started"] = time.time()
                        if s["kind"] == "checkpoint":
                            self._open_checkpoint(fr, s)
                        else:
                            self._launch(fr, s, owner)
                        self._save(fr)
                changed = False
                for s in fr["steps"]:  # poll active steps
                    if s["status"] in ACTIVE and self._poll(s):
                        s["finished"] = time.time()
                        changed = True
                if changed:
                    self._save(fr)
                bad = [s for s in fr["steps"] if s["status"] in ("failed", "stopped")]
                if bad:
                    b = bad[0]
                    fr["status"] = "cancelled" if b["status"] == "stopped" else "failed"
                    if b["status"] == "failed":
                        fr["error"] = f"step \"{b['name']}\" failed: {str(b.get('result') or '')[:300]}"
                    self._halt(fr, "workflow stopped")
                    for s in fr["steps"]:
                        if s["status"] == "pending":
                            s["status"] = "skipped"
                    break
                if all(s["status"] == "done" for s in fr["steps"]):
                    fr["status"] = "done"
                    break
                fr["status"] = "waiting" if any(s["status"] == "waiting" for s in fr["steps"]) else "running"
                time.sleep(1.5)
        except Exception as e:
            fr.update(status="failed", error=f"{type(e).__name__}: {e}")
        fr["finished"] = time.time()
        self._save(fr)

    def _launch(self, fr, step, owner) -> None:
        nxt = [s["name"] for s in fr["steps"] if step["id"] in s["after"]]
        task = (f"You are doing the step \"{step['name']}\" in the workflow \"{fr['name']}\".\n\n"
                f"Goal of this workflow run:\n{fr['goal']}\n\nResults of the steps before yours:\n{self._context(fr, step)}\n\n"
                f"Your step:\n{step['instructions']}\n\n"
                f"Do only your step, with your own tools, then reply with a concise result for "
                f"{'the next step(s): ' + ', '.join(nxt) if nxt else 'the human (you are the last step)'} "
                "(what you did, what you found, anything they must know).")
        run = self.svc.runtime.start(step["worker"], task, f"workflow: {fr['name']}", kind="workflow",
                                     workspace_owner=owner if step["worker"] != owner else None)
        step.update(run=run["id"], status="running", deadline=time.time() + STEP_TIMEOUT_S)

    def _open_checkpoint(self, fr, step) -> None:
        a = self.svc.store.put("approval", {
            "id": new_id("q"), "parent": fr["id"], "status": "pending", "kind": "question", "worker": None,
            "worker_name": f"Workflow · {fr['name']}", "owner": fr["actor"], "tool": "checkpoint",
            "question": f"{step['instructions']}\n\nSo far:\n{self._context(fr, step)[:3000]}",
            "options": ["Continue", "Stop"], "arguments": {}, "reasons": ["workflow checkpoint"],
            "task": fr["goal"][:300], "task_ref": None, "risk": "read", "tainted": False,
            "link": f"#workflows/{fr['parent']}/{fr['id']}"})
        step.update(status="waiting", approval=a["id"])

    def _poll(self, step) -> bool:
        """Advance one active step; True when it reached a final state."""
        if step["kind"] == "checkpoint":
            a = self.svc.store.get("approval", step["approval"])
            if a["status"] == "pending":
                return False
            ans = str(a.get("answer") or a.get("note") or "")
            go = a["status"] == "answered" and not ans.strip().lower().startswith("stop")
            step["result"] = f"{a.get('decided_by') or 'human'}: {ans or a['status']}"
            step["status"] = "done" if go else "stopped"
            return True
        r = self.svc.store.get("run", step["run"])
        if r["status"] in ("running", "waiting_approval"):
            if time.time() > step.get("deadline", 1e18):
                self.svc.runtime.cancel(r["id"], "workflow step timeout")
            return False
        step["result"] = (r.get("final") or r.get("error") or "")[:4000]
        step["status"] = "done" if r["status"] == "completed" else "failed"
        return True
