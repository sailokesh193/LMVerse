"""Knowledge graph: durable facts the team learns while working, each one traceable and governed.

A *fact* is subject -[relation]-> object plus a one-sentence statement, with:
  source      where it came from (run, document, human, mistake fix, system)
  trust       confirmed (a human said or approved it) > inferred (a co-worker concluded it) > untrusted
  status      active | proposed (waiting for review) | rejected | retired
  data_class  the data class of whoever produced it; a co-worker only sees facts at or below its own class
  scope       whose knowledge it is: one co-worker's own (learned from its work) or "team" (shared with everyone)

Each co-worker builds its own knowledge from its own work and sees only that plus the team layer. A human shares a
fact with the team (the review queue suggests it when two co-workers learned the same fact separately).

Facts learned from untrusted input (email, web) are never active until a human confirms them, so outside content
cannot plant "knowledge" (e.g. a changed bank account). Facts contradicting an active one are flagged, not merged.
Only *facts* live here; behaviour is improved through lessons and training (learning.py).
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import threading
import time

from .router import route
from .store import new_id
from .tools import CATALOG, Tool, ToolContext, _obj, _tokens

TRUST_RANK = {"untrusted": 0, "inferred": 1, "confirmed": 2}
DATA_RANK = {"public": 0, "internal": 1, "confidential": 2}
NODE_TYPES = ("person", "coworker", "team", "customer", "vendor", "project", "component", "task", "policy",
              "decision", "category", "tool", "metric", "thing")
TEAM = "team"
STOP = set("a an the of to in on for and or is are was be by with as at it this that from into".split())

EXTRACT_PROMPT = """You maintain a company knowledge graph for a team of digital co-workers.
Read the finished piece of work below and extract DURABLE facts that will help future work: who owns or decides
what, how things are categorised, project conventions, policies, decisions and their reasons, preferences people
stated, relationships between systems. Do NOT extract task progress ("I ran the tests", "TASK-3 is done"),
opinions, or anything only true for this one task. Prefer facts a human stated (answers to questions).

Be quick: pick the few most useful facts, do not deliberate over wording or types.
Return ONLY a JSON array (max 5 items, [] if nothing durable):
[{"subject": "...", "relation": "short verb phrase, e.g. 'is categorised as', 'owns', 'requires', 'decided'",
  "object": "...", "sentence": "one plain sentence stating the fact", "from_human": true|false,
  "subject_type": "optional: person|coworker|vendor|customer|project|component|policy|decision|category|tool|metric",
  "object_type": "optional, same choices"}]"""

BG_MAX_TOKENS = 6000  # the served model always reasons first (LM Studio ignores the off switches)


def wait_idle(store, max_wait_s: float = 3600) -> None:
    """Background learning yields to real work: wait until no co-worker run is actively using a model."""
    t0 = time.time()
    while time.time() - t0 < max_wait_s and store.list("run", status="running", limit=1):
        time.sleep(15)


# Relations where a subject has ONE value at a time: a different object is a contradiction, not a second fact.
SINGLE_VALUED = re.compile(r"^(is|are) (categori[sz]ed|classified|classed|mapped|filed) (as|under|to)$|^(is|are)$|^has (role|owner|budget|"
                           r"price|cost|deadline|bank account|iban|address|email|phone|status|manager|limit)$|^(is )?owned by$|^reports to$|"
                           r"^belongs to$|^(is )?due (on|by)$|^costs$|^(is )?located in$")


def _single_valued(rel: str) -> bool:
    return bool(SINGLE_VALUED.match(rel.strip().lower()))


def _same_thing(a: str, b: str) -> bool:
    a, b = _key(a), _key(b)
    return a == b or (min(len(a), len(b)) >= 4 and (a in b or b in a))


def _key(name: str) -> str:
    return re.sub(r"\s+", " ", str(name).strip().lower())


def _terms(s: str) -> set[str]:
    return {t for t in _tokens(s) if t not in STOP and len(t) > 1}


class Knowledge:
    def __init__(self, svc):
        self.svc, self.store = svc, svc.store
        self.q: list[str] = []
        self.qlock = threading.Lock()
        self.wake = threading.Event()
        self._migrate_scopes()
        self._recheck_conflicts()
        threading.Thread(target=self._worker, daemon=True, name="kg-learner").start()

    def _migrate_scopes(self) -> None:
        """Facts from before per-co-worker knowledge: give a learned fact to the co-worker that learned it."""
        by_name = {w["name"]: w["id"] for w in self.store.list("worker")}
        for f in self.store.list("kg_fact", limit=5000):
            if f.get("scope"):
                continue
            src = f.get("source") or {}
            scope = TEAM
            if src.get("kind") == "run" and src.get("worker") in by_name:
                scope = by_name[src["worker"]]
            elif src.get("kind") == "mistake":
                m = self.store.get("mistake", src.get("ref", ""))
                scope = (m or {}).get("parent") or TEAM
            self.store.update("kg_fact", f["id"], scope=scope)

    @staticmethod
    def scope_of(f: dict) -> str:
        return f.get("scope") or TEAM

    @staticmethod
    def related_scopes(scope: str) -> set[str] | None:
        """Scopes whose facts can duplicate or contradict a fact in `scope` (None = every scope)."""
        return None if scope == TEAM else {scope, TEAM}

    def _recheck_conflicts(self) -> None:
        """Drop contradiction flags that the current rules no longer consider contradictions."""
        for f in self.store.list("kg_fact", limit=5000):
            if not f.get("conflicts"):
                continue
            keep = []
            for cid in f["conflicts"]:
                c = self.store.get("kg_fact", cid)
                overlap = TEAM in (self.scope_of(c), self.scope_of(f)) or self.scope_of(c) == self.scope_of(f) if c else False
                if overlap and _single_valued(f["relation"]) and not _same_thing(c["object_name"], f["object_name"]):
                    keep.append(cid)
            if keep != f["conflicts"]:
                self.store.update("kg_fact", f["id"], conflicts=keep)

    # ---- nodes ------------------------------------------------------------------------------------
    def node(self, name: str, type_: str = "thing") -> dict:
        name = re.sub(r"\s+", " ", str(name).strip())[:120]
        if not name:
            raise ValueError("empty node name")
        nid = "kn_" + hashlib.sha1(_key(name).encode()).hexdigest()[:10]
        n = self.store.get("kg_node", nid)
        type_ = type_ if type_ in NODE_TYPES else "thing"
        if n is None:
            n = self.store.put("kg_node", {"id": nid, "name": name, "type": type_})
        elif n["type"] == "thing" and type_ != "thing":
            n = self.store.update("kg_node", nid, type=type_)
        return n

    # ---- facts ------------------------------------------------------------------------------------
    def add_fact(self, subject: str, relation: str, obj: str, *, sentence: str = "", source: dict, trust: str,
                 data_class: str = "internal", actor: str, subject_type: str = "thing", object_type: str = "thing",
                 scope: str = TEAM) -> dict:
        if trust not in TRUST_RANK:
            raise ValueError("trust must be confirmed, inferred or untrusted")
        relation = re.sub(r"\s+", " ", str(relation).strip().lower())[:60]
        if not relation:
            raise ValueError("a fact needs a relation")
        s, o = self.node(subject, subject_type), self.node(obj, object_type)
        sentence = (sentence or f"{s['name']} {relation} {o['name']}.").strip()[:400]
        scope = scope or TEAM
        everywhere = [f for f in self.store.list("kg_fact", parent=s["id"], limit=500)
                      if f["relation"] == relation and f["status"] in ("active", "proposed")]
        rel = self.related_scopes(scope)
        live = [f for f in everywhere if rel is None or self.scope_of(f) in rel]
        matches = lambda f: f["object"] == o["id"] or _same_thing(f["object_name"], o["name"])
        # the same fact already in this scope (or the team layer) is more evidence, not a new fact
        same = next((f for f in live if matches(f) and self.scope_of(f) in (scope, TEAM)), None)
        if same:  # seen again: more evidence, maybe more trust
            src = (same.get("sources") or [])[-9:] + [source]
            upd = {"sources": src, "seen": same.get("seen", 1) + 1}
            if TRUST_RANK[trust] > TRUST_RANK[same["trust"]]:
                upd["trust"] = trust
                if trust != "untrusted" and same["status"] == "proposed":
                    upd["status"] = "active"
            return self.store.update("kg_fact", same["id"], **upd)
        status = "proposed" if trust == "untrusted" else "active"
        conflicts = [f["id"] for f in live if f["status"] == "active" and not matches(f)] if _single_valued(relation) else []
        # other co-workers learned the same thing on their own: suggest sharing it with the team
        twins = [f for f in everywhere if matches(f) and self.scope_of(f) not in (scope, TEAM)] if scope != TEAM else []
        f = self.store.put("kg_fact", {
            "id": new_id("kf"), "parent": s["id"], "subject": s["id"], "subject_name": s["name"], "relation": relation,
            "object": o["id"], "object_name": o["name"], "sentence": sentence, "trust": trust, "status": status,
            "data_class": data_class if data_class in DATA_RANK else "internal", "source": source, "sources": [source],
            "seen": 1, "created_by": actor, "conflicts": conflicts, "valid_from": time.time(), "scope": scope,
            "twins": [t["id"] for t in twins]})
        for t in twins:
            self.store.update("kg_fact", t["id"], twins=sorted(set(t.get("twins") or []) | {f["id"]}))
        for cid in conflicts:
            c = self.store.get("kg_fact", cid)
            self.store.update("kg_fact", cid, conflicts=sorted(set(c.get("conflicts") or []) | {f["id"]}))
        return f

    def review(self, fid: str, decision: str, actor: str, note: str = "") -> dict:
        f = self.store.get("kg_fact", fid)
        if f is None:
            raise KeyError("no such fact")
        if decision == "confirm":
            upd = {"status": "active", "trust": "confirmed", "confirmed_by": actor}
        elif decision == "reject":
            upd = {"status": "rejected"}
        elif decision == "retire":
            upd = {"status": "retired", "valid_to": time.time()}
        elif decision == "share":
            return self.share(fid, actor)
        else:
            raise ValueError("decision must be confirm, reject, retire or share")
        f = self.store.update("kg_fact", fid, **upd, reviewed_by=actor, review_note=note[:500], reviewed_at=time.time())
        if decision == "confirm":  # confirming one side of a contradiction retires the other side
            for cid in f.get("conflicts") or []:
                c = self.store.get("kg_fact", cid)
                if c and c["status"] in ("active", "proposed") and c["trust"] != "confirmed":
                    self.store.update("kg_fact", cid, status="retired", valid_to=time.time(),
                                      review_note=f"superseded by {fid}", reviewed_by=actor)
        return f

    def share(self, fid: str, actor: str) -> dict:
        """Move a co-worker's fact into the team layer; copies other co-workers learned separately fold into it."""
        f = self.store.get("kg_fact", fid)
        if f is None:
            raise KeyError("no such fact")
        if self.scope_of(f) == TEAM:
            return f
        if f["status"] not in ("active", "proposed"):
            raise ValueError(f"cannot share a {f['status']} fact")
        seen, sources = f.get("seen", 1), list(f.get("sources") or [])
        for tid in f.get("twins") or []:
            t = self.store.get("kg_fact", tid)
            if t and t["status"] in ("active", "proposed"):
                seen += t.get("seen", 1)
                sources += t.get("sources") or []
                self.store.update("kg_fact", tid, status="retired", valid_to=time.time(), merged_into=fid,
                                  review_note="shared with the team as " + fid, reviewed_by=actor)
        f = self.store.update("kg_fact", fid, scope=TEAM, twins=[], seen=seen, sources=sources[-10:],
                              shared_by=actor, shared_from=self.scope_of(f), shared_at=time.time())
        # in the team layer it can now contradict facts other co-workers hold
        if _single_valued(f["relation"]):
            clash = [c for c in self.store.list("kg_fact", parent=f["subject"], limit=500)
                     if c["id"] != fid and c["relation"] == f["relation"] and c["status"] == "active"
                     and not _same_thing(c["object_name"], f["object_name"])]
            for c in clash:
                self.store.update("kg_fact", c["id"], conflicts=sorted(set(c.get("conflicts") or []) | {fid}))
            if clash:
                f = self.store.update("kg_fact", fid, conflicts=sorted(set(f.get("conflicts") or []) | {c["id"] for c in clash}))
        return f

    def visible(self, f: dict, data_class: str) -> bool:
        return DATA_RANK.get(f.get("data_class", "internal"), 1) <= DATA_RANK.get(data_class, 1)

    def knows(self, f: dict, worker_id: str | None) -> bool:
        """What a co-worker knows: its own facts plus the team layer (None = everyone's)."""
        return worker_id is None or self.scope_of(f) in (worker_id, TEAM)

    def search(self, query: str, data_class: str = "confidential", limit: int = 8, statuses=("active",),
               worker_id: str | None = None) -> list[dict]:
        q = _terms(query)
        if not q:
            return []
        facts = [f for f in self.store.list("kg_fact", limit=5000)
                 if f["status"] in statuses and self.visible(f, data_class) and self.knows(f, worker_id)]
        if not facts:
            return []
        docs = {f["id"]: _terms(f"{f['subject_name']} {f['relation']} {f['object_name']} {f['sentence']}") for f in facts}
        n = len(facts)
        df = {t: sum(1 for d in docs.values() if t in d) for t in q}
        scored = []
        for f in facts:
            hit = q & docs[f["id"]]
            if not hit:
                continue
            s = sum(math.log(1 + n / (df[t] or 1)) for t in hit)
            s *= (1.0, 0.8, 0.5)[2 - TRUST_RANK[f["trust"]]] * (1 + 0.1 * min(f.get("seen", 1), 5))
            if worker_id and self.scope_of(f) == worker_id:
                s *= 1.15  # its own experience is the most specific to its work
            scored.append((s, f))
        scored.sort(key=lambda x: -x[0])
        return [f for _, f in scored[:limit]]

    def context_for(self, w: dict, task: str, limit: int = 6) -> list[dict]:
        """Facts injected into a co-worker's instructions: only active, trusted facts it is cleared to see."""
        return [f for f in self.search(task, w.get("data_class", "internal"), limit * 2, worker_id=w.get("id"))
                if f["trust"] != "untrusted"][:limit]

    # ---- structure (people, co-workers, projects, tasks) -------------------------------------------
    def sync_structure(self) -> None:
        sys = {"kind": "system", "ref": "workforce"}
        ws = [w for w in self.store.list("worker") if w["status"] != "retired"]
        names = {w["id"]: w["name"] for w in ws}
        for w in ws:
            self._sys_fact(w["name"], "coworker", "has role", (w.get("studio_role") or w.get("blueprint") or "co-worker").replace("-", " "),
                           "thing", f"{w['name']} is a digital co-worker: {w['role'][:160]}.", sys)
            for p in self.svc.workspaces.projects(w["id"]):
                if not p.startswith("scn-"):
                    self._sys_fact(w["name"], "coworker", "works on", p, "project", f"{w['name']} works on the {p} project.", sys)
        allowed = self.svc._allowed_map(self.svc.team_policy(), ws)
        for a, tos in allowed.items():
            for b in tos:
                if a in names and b in names:
                    self._sys_fact(names[a], "coworker", "can hand work to", names[b], "coworker",
                                   f"{names[a]} can hand work to {names[b]}.", sys)

    def _sys_fact(self, s, st, rel, o, ot, sentence, source):
        sn, on = self.node(s, st), self.node(o, ot)
        if not any(f["relation"] == rel and f["object"] == on["id"] and f["status"] == "active"
                   for f in self.store.list("kg_fact", parent=sn["id"], limit=200)):
            self.add_fact(s, rel, o, sentence=sentence, source=source, trust="confirmed", actor="system",
                          subject_type=st, object_type=ot)

    # ---- views ------------------------------------------------------------------------------------
    def overview(self, focus: str | None = None, query: str = "", scope: str | None = None) -> dict:
        """scope None = everything; "team" = only the shared layer; a co-worker id = what that co-worker knows."""
        self.sync_structure()
        ws = {w["id"]: w for w in self.store.list("worker") if w["status"] != "retired"}
        if scope not in (None, TEAM) and scope not in ws:
            raise KeyError("no such co-worker")
        inscope = (lambda f: True) if scope is None else (lambda f: self.scope_of(f) == TEAM) if scope == TEAM \
            else (lambda f: self.knows(f, scope))
        allf_raw = self.store.list("kg_fact", limit=5000)
        facts = [f for f in allf_raw if f["status"] in ("active", "proposed") and inscope(f)]
        nodes = {n["id"]: n for n in self.store.list("kg_node", limit=5000)}
        if query:
            facts = [f for f in self.search(query, limit=60, statuses=("active", "proposed")) if inscope(f)]
        if focus:
            facts = [f for f in facts if focus in (f["subject"], f["object"])]
        deg: dict[str, int] = {}
        for f in facts:
            for k in (f["subject"], f["object"]):
                deg[k] = deg.get(k, 0) + 1
        keep = sorted(deg, key=lambda k: -deg[k])[:120]
        ks = set(keep)
        edges = [f for f in facts if f["subject"] in ks and f["object"] in ks]
        names = {TEAM: "Team", **{k: w["name"] for k, w in ws.items()}}
        label = lambda f: {**f, "scope": self.scope_of(f), "scope_name": names.get(self.scope_of(f), "a retired co-worker"),
                           "twin_names": sorted({names.get(self.scope_of(t), "?") for t in
                                                 (self.store.get("kg_fact", i) for i in f.get("twins") or [])
                                                 if t and t["status"] in ("active", "proposed")})}
        facts = [label(f) for f in facts]
        allf = [f for f in allf_raw if inscope(f)]
        live = [f for f in allf_raw if f["status"] == "active"]
        scopes = [{"id": TEAM, "name": "Shared with the team", "facts": sum(self.scope_of(f) == TEAM for f in live)}] + [
            {"id": k, "name": w["name"], "own": sum(self.scope_of(f) == k for f in live),
             "facts": sum(self.knows(f, k) for f in live)} for k, w in ws.items()]
        share = [f for f in allf if f["status"] == "active" and self.scope_of(f) != TEAM and any(
            (t := self.store.get("kg_fact", i)) and t["status"] in ("active", "proposed") for i in f.get("twins") or [])]
        seen_pair = set()
        share = [f for f in share if not (frozenset([f["id"], *f["twins"]]) in seen_pair or seen_pair.add(frozenset([f["id"], *f["twins"]])))]
        return {
            "nodes": [{**nodes[k], "degree": deg[k]} for k in keep if k in nodes],
            "edges": [{k: f[k] for k in ("id", "subject", "object", "relation", "trust", "status")} for f in edges],
            "facts": sorted(facts, key=lambda f: -f.get("updated", 0))[:200],
            "review": [label(f) for f in allf if f["status"] == "proposed" or (f["status"] == "active" and f.get("conflicts"))][:50],
            "share": [label(f) for f in share][:30],
            "scope": scope, "scopes": scopes,
            "stats": {"facts": sum(f["status"] == "active" for f in allf),
                      "own": sum(f["status"] == "active" and self.scope_of(f) == scope for f in allf) if scope not in (None, TEAM) else None,
                      "team": sum(f["status"] == "active" and self.scope_of(f) == TEAM for f in allf),
                      "confirmed": sum(f["status"] == "active" and f["trust"] == "confirmed" for f in allf),
                      "inferred": sum(f["status"] == "active" and f["trust"] == "inferred" for f in allf),
                      "proposed": sum(f["status"] == "proposed" for f in allf),
                      "conflicts": sum(f["status"] == "active" and bool(f.get("conflicts")) for f in allf),
                      "nodes": len({k for f in allf if f["status"] in ("active", "proposed") for k in (f["subject"], f["object"])}),
                      "learned_runs": len([x for x in self.store.list("kg_extract", limit=5000)
                                           if scope in (None, TEAM) or x.get("worker") == scope])},
            "focus": nodes.get(focus) if focus else None,
            "auto_learn": self.auto_learn(),
        }

    def auto_learn(self) -> bool:
        s = self.store.get("setting", "kg_auto_learn")
        return True if s is None else bool(s.get("on"))

    def set_auto_learn(self, on: bool) -> None:
        self.store.put("setting", {"id": "kg_auto_learn", "on": bool(on)})

    # ---- learning from finished runs ----------------------------------------------------------------
    def enqueue(self, run_id: str) -> None:
        if not self.auto_learn() or self.store.get("kg_extract", run_id):
            return
        with self.qlock:
            if run_id not in self.q:
                self.q.append(run_id)
        self.wake.set()

    def _worker(self) -> None:
        while True:
            self.wake.wait(30)
            self.wake.clear()
            while True:
                with self.qlock:
                    rid = self.q.pop(0) if self.q else None
                if rid is None:
                    break
                wait_idle(self.store)
                try:
                    self.learn_from_run(rid)
                except Exception as e:  # never break the loop; record why
                    self.store.put("kg_extract", {"id": rid, "status": "error", "error": f"{type(e).__name__}: {e}"[:300]})

    def learn_from_run(self, run_id: str) -> dict:
        r = self.store.get("run", run_id)
        w = self.store.get("worker", r["parent"]) if r else None
        if not r or not w or r["status"] != "completed":
            return self.store.put("kg_extract", {"id": run_id, "status": "skipped", "facts": []})
        answers = [s for s in self.store.list("step", parent=run_id, limit=400) if s["type"] == "answer"]
        human = "\n".join(f"- Q: {s.get('question', '')[:300]}\n  A (human): {s.get('answer', '')[:500]}" for s in answers)
        text = (f"Co-worker: {w['name']} ({w['role'][:120]})\nTask:\n{r['task'][:2500]}\n\n"
                + (f"Human answers during the work:\n{human}\n\n" if human else "")
                + f"Final result:\n{(r.get('final') or '')[:4000]}")
        d = route(self.svc.reg, w, text, 0)
        if d["model"] is None:
            if any(c["why"].startswith("busy") for c in d["candidates"]):
                with self.qlock:
                    self.q.append(run_id)  # capacity, not failure: try again later
                time.sleep(20)
                return {"status": "deferred"}
            return self.store.put("kg_extract", {"id": run_id, "status": "skipped", "facts": [],
                                                 "error": "no model is allowed for this co-worker's data class"})
        res = self.svc.reg.chat(d["model"], [{"role": "system", "content": EXTRACT_PROMPT},
                                             {"role": "user", "content": text}], None, BG_MAX_TOKENS)
        items = parse_json_list(res.text)
        out = []
        for it in items[:5]:
            try:
                trust = "untrusted" if r.get("tainted") else ("confirmed" if it.get("from_human") and human else "inferred")
                f = self.add_fact(it["subject"], it["relation"], it["object"], sentence=it.get("sentence", ""),
                                  source={"kind": "run", "ref": run_id, "worker": w["name"]}, trust=trust,
                                  data_class=w.get("data_class", "internal"), actor=w["name"], scope=w["id"],
                                  subject_type=it.get("subject_type", "thing"), object_type=it.get("object_type", "thing"))
                out.append(f["id"])
            except (KeyError, ValueError, TypeError):
                continue
        return self.store.put("kg_extract", {"id": run_id, "status": "done", "facts": out, "model": res.model,
                                             "worker": w["id"], "proposed": len(items), "raw": (res.text or "")[:1500]})


def parse_json_list(text: str) -> list[dict]:
    text = re.sub(r"<think>[\s\S]*?</think>", "", text or "")
    m = re.search(r"\[[\s\S]*\]", text)
    if not m:
        return []
    try:
        v = json.loads(m.group(0))
    except json.JSONDecodeError:
        return []
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


# ---- tools co-workers use --------------------------------------------------------------------------

def kg_search(ctx: ToolContext, args: dict) -> str:
    kg = ctx.extra.get("knowledge")
    hits = kg.search(args["query"], ctx.worker.get("data_class", "internal"), 8,
                     statuses=("active", "proposed"), worker_id=ctx.worker["id"]) if kg else []
    if not hits:
        return "Nothing in your knowledge or the team's matches."
    lab = {"confirmed": "confirmed by a human", "inferred": "inferred by a co-worker", "untrusted": "UNVERIFIED (from outside content)"}
    return "\n".join(f"- {f['sentence']} [{'team knowledge' if kg.scope_of(f) == TEAM else 'your own knowledge'}; "
                     f"{lab[f['trust']]}{', awaiting review' if f['status'] == 'proposed' else ''}"
                     f"{', CONTRADICTED by another fact' if f.get('conflicts') else ''}; {f['id']}]" for f in hits)


def kg_remember(ctx: ToolContext, args: dict) -> str:
    kg = ctx.extra.get("knowledge")
    if kg is None:
        raise RuntimeError("knowledge graph unavailable")
    tainted = bool(ctx.run.get("tainted"))
    f = kg.add_fact(args["subject"], args["relation"], args["object"], sentence=args.get("sentence", ""),
                    source={"kind": "run", "ref": ctx.run["id"], "worker": ctx.worker["name"]},
                    trust="untrusted" if tainted else "inferred", data_class=ctx.worker.get("data_class", "internal"),
                    actor=ctx.worker["name"], scope=ctx.worker["id"])
    note = " It came after reading outside content, so a human must confirm it first." if tainted else ""
    conflict = " It contradicts an existing fact; a human will resolve it." if f.get("conflicts") else ""
    return f"Recorded fact {f['id']} ({f['status']}).{note}{conflict}"


CATALOG["kg_search"] = Tool(
    "kg_search", "Search what you and the team know (who owns what, vendors, projects, decisions, policies). "
    "Each fact says whether it is yours or the team's and whether a human confirmed it.", _obj({"query": {"type": "string"}}, ["query"]), "read", kg_search)
CATALOG["kg_remember"] = Tool(
    "kg_remember", "Record a durable fact in your own knowledge (an ownership, decision, convention or policy), not task "
    "progress. A human can share it with the whole team.",
    _obj({"subject": {"type": "string"}, "relation": {"type": "string", "description": "short verb phrase"},
          "object": {"type": "string"}, "sentence": {"type": "string", "description": "the fact as one plain sentence"}},
         ["subject", "relation", "object", "sentence"]), "write", kg_remember)
