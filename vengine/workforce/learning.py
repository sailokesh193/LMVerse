"""Learning loop: every mistake is captured, explained, and fixed in the right place.

  capture   rejected actions, reviewer "CHANGES REQUESTED", failed or budget-stopped runs,
            failed scenario checks, thumbs-down / corrections
  diagnose  a model classifies each mistake as a missing FACT, a BEHAVIOUR problem, or a SETUP problem
            and drafts the fix (deterministic fallback when no model is free)
  fix       fact      -> that co-worker's own knowledge (confirmed), or the team's if the owner says so
            behaviour -> a lesson in the co-worker's instructions (works on the next run)
            setup     -> advice for the owner (access, budgets, instructions)
  per co-worker  mistakes, lessons, knowledge and the training set all belong to one co-worker, so each one can
            get its own adapter; only facts a human shares go to the whole team.
  train     lessons are a fast patch; training moves them into the model. Runs that succeeded *with* a lesson are
            exported *without* it (the model learns the behaviour, not the reminder), plus human corrections (DPO)
            and approved runs (SFT). A training job only starts when GPUs are free and must pass the scenario gate.
"""

from __future__ import annotations

import json
import re
import subprocess
import threading
import time

from . import policy
from .knowledge import BG_MAX_TOKENS, _terms, wait_idle
from .router import route
from .store import new_id

SOURCES = {"rejected": "You rejected an action", "review": "Reviewer requested changes", "failed": "Run failed",
           "budget": "Ran out of budget", "scenario": "Failed a hidden check", "correction": "You corrected the answer",
           "thumbs_down": "You rated it down"}
CATEGORIES = {"fact": "Missing or wrong fact", "behavior": "Behaviour", "setup": "Setup (access, budget, instructions)"}
MIN_TRAIN_EXAMPLES = 50     # below this a LoRA run mostly memorises
MIN_FREE_GPU_GB = 22        # QLoRA on a ~27B model, spread across GPUs

DIAG_PROMPT = """You review mistakes made by a digital co-worker so the team can fix the cause.
Classify the cause as exactly one of:
  "fact"     - it lacked or misused a piece of company knowledge (who owns what, a policy, a category, a convention)
  "behavior" - it knew enough but worked badly (skipped tests, ignored the spec, acted without asking, wrong tone,
               changed files it should not, gave up early)
  "setup"    - the co-worker was not set up to succeed (missing access, budget too small, unclear instructions)
Then draft the fix.
Return ONLY one JSON object:
{"category": "fact|behavior|setup", "title": "what went wrong, one short line",
 "explanation": "why, 1-2 sentences",
 "fact": {"subject": "...", "relation": "...", "object": "...", "sentence": "..."},   (only for fact)
 "lesson": "an imperative rule the co-worker should follow next time, one sentence",   (only for behavior)
 "advice": "what the owner should change, one sentence"}                              (only for setup)"""


class Learning:
    def __init__(self, svc):
        self.svc, self.store = svc, svc.store
        self.q: list[str] = []
        self.lock = threading.Lock()
        self.wake = threading.Event()
        threading.Thread(target=self._worker, daemon=True, name="learning").start()

    # ---- capture ----------------------------------------------------------------------------------------
    def capture(self, worker_id: str, source: str, evidence: str, run_id: str | None = None, ref: str | None = None,
                diagnose: bool = True) -> dict | None:
        if source not in SOURCES:
            raise ValueError("unknown mistake source")
        key = f"{source}:{ref or run_id}"
        if any(m.get("key") == key for m in self.store.list("mistake", parent=worker_id, limit=2000)):
            return None
        w = self.store.get("worker", worker_id)
        r = self.store.get("run", run_id) if run_id else None
        m = self.store.put("mistake", {
            "id": new_id("mk"), "parent": worker_id, "worker_name": (w or {}).get("name"), "key": key, "source": source,
            "run": run_id, "ref": ref, "task": (r or {}).get("task", "")[:600], "task_ref": (r or {}).get("task_ref"),
            "evidence": evidence[:3000], "status": "new", "diagnosis": None,
            "lessons_in_prompt": (r or {}).get("lessons") or []})
        if diagnose and not self.auto():
            m = self.store.update("mistake", m["id"], diagnosis=self._fallback(m))
        elif diagnose:
            with self.lock:
                self.q.append(m["id"])
            self.wake.set()
        return m

    def auto(self) -> bool:
        st = self.store.get("setting", "learning_auto")
        return True if st is None else bool(st.get("on"))

    def set_auto(self, on: bool) -> None:
        self.store.put("setting", {"id": "learning_auto", "on": bool(on)})

    def on_run_finished(self, run: dict) -> None:
        if str(run.get("task_ref") or "").startswith("SCN-") or "scn-" in (run.get("task") or "")[:200]:
            return  # scenario runs are graded by the scenario hook instead
        err = run.get("error") or ""
        if run["status"] == "failed" and "server restarted" not in err:
            self.capture(run["parent"], "failed", f"The run failed: {err}", run["id"])
        elif run["status"] == "stopped":
            self.capture(run["parent"], "budget", f"The run was stopped: {err}", run["id"])
        elif run["status"] == "completed":
            final = (run.get("final") or "").strip()
            if run.get("parent_run") and re.match(r"^\W*changes requested", final, re.I):
                parent = self.store.get("run", run["parent_run"])
                if parent:  # the mistake belongs to whoever's work was reviewed
                    self.capture(parent["parent"], "review", f"Review by {self._name(run['parent'])}:\n{final}",
                                 parent["id"], ref=run["id"])

    def on_approval(self, a: dict) -> None:
        if a.get("decided_by") == "scenario-script" or str(a.get("task_ref") or "").startswith("SCN-"):
            return  # scenario grading reports its own failures
        if a.get("kind") == "action" and a["status"] == "rejected" and a.get("note") != "run cancelled":
            args = json.dumps(a.get("arguments") or {})[:800]
            self.capture(a["worker"], "rejected", f"Tried to call {a['tool']} with {args}.\n"
                         f"The human rejected it{': ' + a['note'] if a.get('note') else ' (no reason given)'}.", a["parent"], ref=a["id"])

    def on_feedback(self, fb: dict) -> None:
        if fb.get("correction"):
            self.capture(fb["worker"], "correction", f"The human corrected the final answer to:\n{fb['correction']}"
                         + (f"\nComment: {fb['comment']}" if fb.get("comment") else ""), fb["parent"], ref=fb["id"])
        elif fb["rating"] < 0:
            self.capture(fb["worker"], "thumbs_down", f"The human rated the result down. {fb.get('comment') or ''}",
                         fb["parent"], ref=fb["id"])

    def on_scenario(self, res: dict, worker_id: str) -> None:
        bad = [c for c in res.get("checks") or [] if c.get("must") and not c.get("pass")]
        if res["status"] == "failed" and bad:
            ev = f"Scenario '{res['title']}' failed:\n" + "\n".join(f"- {c['name']}: {c.get('detail', '')}" for c in bad)
            self.capture(worker_id, "scenario", ev, res.get("run"), ref=res["id"])

    def backfill(self, max_runs: int = 12) -> dict:
        """Look back over past work: capture old mistakes and teach the graph from recent finished runs."""
        before = len(self.store.list("mistake", limit=5000))
        runs = self.store.list("run", limit=400)
        for r in runs:
            if r["status"] in ("failed", "stopped", "completed"):
                self.on_run_finished(r)
        for a in self.store.list("approval", status="rejected", limit=500):
            self.on_approval(a)
        for fb in self.store.list("feedback", limit=500):
            self.on_feedback(fb)
        queued = 0
        for r in runs:
            scn = str(r.get("task_ref") or "").startswith("SCN-") or "scn-" in (r.get("task") or "")[:200]
            if r["status"] == "completed" and not scn and not self.store.get("kg_extract", r["id"]) and queued < max_runs:
                self.svc.knowledge.enqueue(r["id"])
                queued += 1
        return {"mistakes_found": len(self.store.list("mistake", limit=5000)) - before, "runs_queued": queued}

    def _name(self, wid):
        w = self.store.get("worker", wid)
        return w["name"] if w else wid

    # ---- diagnose -----------------------------------------------------------------------------------------
    def _worker(self) -> None:
        while True:
            self.wake.wait(30)
            self.wake.clear()
            while True:
                with self.lock:
                    mid = self.q.pop(0) if self.q else None
                if mid is None:
                    break
                wait_idle(self.store)
                try:
                    self.diagnose(mid)
                except Exception as e:
                    m = self.store.get("mistake", mid)
                    if m and not m.get("diagnosis"):
                        self.store.update("mistake", mid, diagnosis=self._fallback(m), diag_error=f"{type(e).__name__}: {e}"[:300])

    def diagnose(self, mid: str) -> dict:
        m = self.store.get("mistake", mid)
        w = self.store.get("worker", m["parent"])
        r = self.store.get("run", m["run"]) if m.get("run") else None
        text = (f"Co-worker: {w['name']} - {w['role'][:200]}\nTask:\n{m['task']}\n\nWhat happened:\n{m['evidence']}\n\n"
                + (f"Its final answer:\n{(r.get('final') or '')[:1500]}\n" if r and r.get("final") else "")
                + (f"Lessons it already had: {'; '.join(self._lesson_text(m['lessons_in_prompt']))}\n" if m["lessons_in_prompt"] else ""))
        d = route(self.svc.reg, w, text, 0)
        diag = None
        if d["model"]:
            res = self.svc.reg.chat(d["model"], [{"role": "system", "content": DIAG_PROMPT}, {"role": "user", "content": text}], None, BG_MAX_TOKENS)
            diag = parse_json_obj(res.text)
            if diag and diag.get("category") in CATEGORIES:
                diag["model"] = res.model
            else:
                diag = None
        diag = diag or self._fallback(m)
        diag["repeat_of"] = self._similar_lesson(m["parent"], diag.get("lesson") or diag.get("title") or "")
        return self.store.update("mistake", mid, diagnosis=diag)

    def _fallback(self, m: dict) -> dict:
        src, ev = m["source"], m["evidence"]
        if src == "budget":
            return {"category": "setup", "title": "Ran out of budget before finishing", "explanation": ev[:300],
                    "advice": "Raise the step/time budget for this kind of task, or split the task into smaller ones.", "model": None}
        if src == "failed":
            return {"category": "setup", "title": "The run failed", "explanation": ev[:300],
                    "advice": "Check the error in the run trace; it is usually access, a tool error or the model being unavailable.", "model": None}
        first = next((l.strip("-• ").strip() for l in ev.splitlines()[1:] if l.strip()), "") or ev[:200]
        return {"category": "behavior", "title": SOURCES[src], "explanation": ev[:300],
                "lesson": f"Avoid repeating this: {first[:220]}", "model": None}

    def _lesson_text(self, ids):
        return [l["text"] for l in (self.store.get("lesson", i) for i in ids) if l]

    def _similar_lesson(self, wid: str, text: str) -> str | None:
        t = _terms(text)
        for l in self.store.list("lesson", parent=wid, limit=200):
            lt = _terms(l["text"])
            if t and lt and len(t & lt) / max(1, min(len(t), len(lt))) >= 0.5:
                return l["id"]
        return None

    # ---- fix ----------------------------------------------------------------------------------------------
    def apply(self, mid: str, actor: str, edit: dict | None = None) -> dict:
        m = self.store.get("mistake", mid)
        if m is None:
            raise KeyError("no such mistake")
        if m["status"] != "new":
            raise ValueError(f"already {m['status']}")
        d = {**(m.get("diagnosis") or self._fallback(m)), **(edit or {})}
        cat = d.get("category")
        w = self.store.get("worker", m["parent"])
        if cat == "fact":
            f = d.get("fact") or {}
            if not all(str(f.get(k, "")).strip() for k in ("subject", "relation", "object")):
                raise ValueError("a fact fix needs subject, relation and object")
            scope = "team" if d.get("share") else m["parent"]
            kf = self.svc.knowledge.add_fact(f["subject"], f["relation"], f["object"], sentence=f.get("sentence", ""),
                                             source={"kind": "mistake", "ref": mid}, trust="confirmed",
                                             data_class=w.get("data_class", "internal"), actor=actor, scope=scope)
            fix = {"kind": "fact", "ref": kf["id"], "text": kf["sentence"], "scope": scope}
        elif cat == "behavior":
            text = str(d.get("lesson") or "").strip()
            if not text:
                raise ValueError("a behaviour fix needs a lesson")
            l = self.store.put("lesson", {"id": new_id("ls"), "parent": m["parent"], "text": text[:400], "active": True,
                                          "from_mistake": mid, "created_by": actor, "applied_runs": 0})
            fix = {"kind": "lesson", "ref": l["id"], "text": l["text"]}
        elif cat == "setup":
            fix = {"kind": "setup", "ref": m["parent"], "text": str(d.get("advice") or "")[:400]}
        else:
            raise ValueError("category must be fact, behavior or setup")
        return self.store.update("mistake", mid, status="fixed", fix=fix, diagnosis=d, fixed_by=actor, fixed_at=time.time())

    def dismiss(self, mid: str, actor: str, note: str = "") -> dict:
        return self.store.update("mistake", mid, status="dismissed", fixed_by=actor, note=note[:300], fixed_at=time.time())

    def set_lesson(self, lid: str, active: bool, actor: str, text: str | None = None) -> dict:
        upd = {"active": bool(active), "updated_by": actor}
        if text is not None and text.strip():
            upd["text"] = text.strip()[:400]
        return self.store.update("lesson", lid, **upd)

    def lessons_for(self, wid: str) -> list[dict]:
        return [l for l in self.store.list("lesson", parent=wid, limit=200, newest_first=False) if l.get("active")][:12]

    # ---- views --------------------------------------------------------------------------------------------
    def overview(self, worker_id: str | None = None) -> dict:
        all_ms = self.store.list("mistake", limit=2000)
        all_lessons = self.store.list("lesson", limit=2000)
        ws = [w for w in self.store.list("worker") if w["status"] != "retired"]
        if worker_id and not any(w["id"] == worker_id for w in ws):
            raise KeyError("no such co-worker")
        ms = [m for m in all_ms if not worker_id or m["parent"] == worker_id]
        lessons = [l for l in all_lessons if not worker_id or l["parent"] == worker_id]
        week = 7 * 86400
        now = time.time()
        weeks = []
        for i in range(7, -1, -1):
            a, b = now - (i + 1) * week, now - i * week
            wk = [m for m in ms if a <= m["created"] < b]
            weeks.append({"start": a, "count": len(wk), "repeat": sum(1 for m in wk if (m.get("diagnosis") or {}).get("repeat_of"))})
        names = {w["id"]: w["name"] for w in self.store.list("worker")}
        return {
            "mistakes": ms[:200],
            "lessons": [{**l, "worker_name": names.get(l["parent"], l["parent"])} for l in lessons],
            "weeks": weeks,
            "stats": {"open": sum(m["status"] == "new" for m in ms), "fixed": sum(m["status"] == "fixed" for m in ms),
                      "dismissed": sum(m["status"] == "dismissed" for m in ms),
                      "by_category": {c: sum((m.get("diagnosis") or {}).get("category") == c for m in ms) for c in CATEGORIES},
                      "by_source": {s: sum(m["source"] == s for m in ms) for s in SOURCES},
                      "repeats": sum(1 for m in ms if (m.get("diagnosis") or {}).get("repeat_of")),
                      "lessons_active": sum(1 for l in lessons if l.get("active"))},
            "sources": SOURCES, "categories": CATEGORIES, "auto_diagnose": self.auto(),
            "worker": worker_id, "training": self.training_status(worker_id),
            "workers": [{"id": w["id"], "name": w["name"],
                         "open": sum(m["parent"] == w["id"] and m["status"] == "new" for m in all_ms),
                         "mistakes": sum(m["parent"] == w["id"] for m in all_ms),
                         "repeats": sum(m["parent"] == w["id"] and bool((m.get("diagnosis") or {}).get("repeat_of")) for m in all_ms),
                         "lessons": sum(l["parent"] == w["id"] and bool(l.get("active")) for l in all_lessons),
                         "examples": self._examples(w["id"])} for w in ws],
        }

    def _examples(self, worker_id: str | None) -> int:
        ds = next((d for d in self.store.list("dataset", limit=200) if d.get("worker") == worker_id), None)
        return ((ds.get("total_examples") or ds.get("sft_examples", 0) + ds.get("dpo_pairs", 0)) if ds else 0)

    # ---- training: dataset + readiness ----------------------------------------------------------------------
    def build_training_set(self, actor: str, worker_id: str | None = None) -> dict:
        """SFT/DPO from human review (Refinery) + lesson distillation: runs that went well while a lesson was in
        the prompt are exported with the lesson removed, so training moves the behaviour into the model."""
        base = self.svc.export_dataset(worker_id, actor)
        d = self.svc.root / "datasets" / base["id"]
        distil = []
        bad_runs = {m.get("run") for m in self.store.list("mistake", limit=5000)}
        runs = self.store.list("run", parent=worker_id, limit=100000) if worker_id else self.store.list("run", limit=100000)
        for r in runs:
            if r["status"] != "completed" or not r.get("lessons") or not r.get("messages"):
                continue
            if r["id"] in bad_runs:
                continue  # a run that itself produced a mistake is not a good example
            fb = self.store.list("feedback", parent=r["id"])
            if fb and fb[0]["rating"] < 0:
                continue
            msgs = [dict(m) for m in r["messages"]]
            if msgs and msgs[0].get("role") == "system":
                msgs[0]["content"] = strip_lessons(msgs[0]["content"])
            msgs = [{**m, "content": policy.redact(policy.scrub_secrets(m.get("content") or ""))} for m in msgs]
            distil.append({"messages": msgs, "source": "lesson_distillation", "lessons": r["lessons"], "run": r["id"],
                           "worker": r["parent"]})
        (d / "distill.jsonl").write_text("".join(json.dumps(x) + "\n" for x in distil))
        total = base["sft_examples"] + base["dpo_pairs"] + len(distil)
        return self.store.update("dataset", base["id"], distill_examples=len(distil), total_examples=total,
                                 policy=base["policy"] + "; plus successful runs that followed a lesson, with the lesson removed")

    def gpu_free_gb(self) -> list[float]:
        try:
            out = subprocess.run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                                 capture_output=True, text=True, timeout=5).stdout
            return [round(int(x) / 1024, 1) for x in out.split()]
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return []

    def training_status(self, worker_id: str | None = None) -> dict:
        """Readiness of one co-worker's own adapter (worker_id) or of a team-wide adapter (None)."""
        last = next((d for d in self.store.list("dataset", limit=200) if d.get("worker") == worker_id), None)
        n = self._examples(worker_id)
        free = self.gpu_free_gb()
        blockers = []
        if n < MIN_TRAIN_EXAMPLES:
            blockers.append(f"{n} training examples in the latest dataset; about {MIN_TRAIN_EXAMPLES} are needed before training helps more than lessons")
        if sum(free) < MIN_FREE_GPU_GB:
            blockers.append(f"{sum(free):.0f} GB of GPU memory free ({', '.join(f'{x:.0f}' for x in free) or 'no GPU found'}); "
                            f"QLoRA on the 27B model needs about {MIN_FREE_GPU_GB} GB, so the serving model must be unloaded")
        base = (self.store.get("setting", "train_base") or {}).get("path")
        from pathlib import Path
        if not base or not Path(base).is_dir():
            blockers.append("no full-precision base weights folder is set (the served GGUF file cannot be trained); "
                            "set one once the bf16 weights are on disk")
        return {"worker": worker_id, "adapter": f"{worker_id}-lora" if worker_id else "team-lora",
                "base_weights": base, "dataset": last, "examples": n, "gpu_free_gb": free, "ready": False if blockers else True,
                "blockers": blockers, "min_examples": MIN_TRAIN_EXAMPLES,
                "gate": "a new model version must pass the scenario suite at least as well as the current one before rollout"}


def strip_lessons(system: str) -> str:
    return re.sub(r"\nLessons from past mistakes[^\n]*:\n(?:- .*\n)+", "\n", system)


def parse_json_obj(text: str) -> dict | None:
    text = re.sub(r"<think>[\s\S]*?</think>", "", text or "")
    m = re.search(r"\{[\s\S]*\}", text)
    if not m:
        return None
    try:
        v = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    return v if isinstance(v, dict) else None

