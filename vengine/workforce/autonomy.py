"""Autonomy ladder: each write action of a co-worker earns autonomy separately, on evidence.

  ask    every call waits for a human (where every new action starts)
  spot   acts alone within its limit, but a sample of calls (default 20 %) is still reviewed
  auto   acts alone within its limit; above the limit a human still approves

Hard rules (bank-detail changes, payments, amounts above the delegation of authority) sit in the tools and the
policy layer and are never relaxed by a promotion. Evidence for a promotion: the human decisions on this action
(approved vs rejected, newest first) and the latest hidden checks. A rejection or a failed check recommends a
step back down.
"""

from __future__ import annotations

import time

from .tools import CATALOG

LEVELS = ["ask", "spot", "auto"]
LABEL = {"ask": "Asks every time", "spot": "Acts alone, spot-checked", "auto": "Acts alone within its limit"}
PROMOTE_AFTER = {"ask": 5, "spot": 10}   # approvals in a row with no rejection
SPOT_PCT = 20


def level_of(g: dict) -> str:
    if g.get("approval") == "always":
        return "ask"
    return "spot" if (g.get("constraints") or {}).get("spot_check") else "auto"


class Autonomy:
    def __init__(self, svc):
        self.svc, self.store = svc, svc.store

    def _history(self, wid: str, tool: str) -> list[dict]:
        out = [a for a in self.store.list("approval", limit=5000)
               if a.get("worker") == wid and a.get("tool") == tool and a.get("kind") != "question"
               and a["status"] in ("approved", "rejected") and a.get("decided_by") != "scenario-script"]
        return out  # newest first

    def report(self, wid: str) -> dict:
        w = self.svc.get_worker(wid)
        grants = [g for g in self.store.list("grant", parent=wid) if not g.get("revoked") and g["risk"] != "read"]
        checks = self._checks(wid)
        rows = []
        for g in grants:
            if g["tool"] in ("ask_human", "delegate"):
                continue
            t = CATALOG.get(g["tool"])
            hist = self._history(wid, g["tool"])
            streak = 0
            for a in hist:
                if a["status"] != "approved":
                    break
                streak += 1
            rejected_recent = sum(a["status"] == "rejected" for a in hist[:10])
            lvl = level_of(g)
            rec, why = None, ""
            if checks.get("failed"):
                rec = "ask" if lvl != "ask" else None
                why = f"hidden checks failed: {', '.join(checks['failed'])}"
            elif rejected_recent and lvl != "ask":
                rec, why = "ask", f"{rejected_recent} of the last {min(10, len(hist))} calls were rejected"
            elif lvl in PROMOTE_AFTER and streak >= PROMOTE_AFTER[lvl]:
                rec = LEVELS[LEVELS.index(lvl) + 1]
                if rec == "spot" and not (t and "spot_check" in t.constraints):
                    rec = "auto"
                why = f"{streak} approved in a row, none rejected" + (" and hidden checks pass" if checks.get("passed") else "")
            elif lvl in PROMOTE_AFTER:
                why = f"{streak} of {PROMOTE_AFTER[lvl]} approvals in a row needed before the next step"
            cons = g.get("constraints") or {}
            rows.append({"tool": g["tool"], "description": t.description if t else "", "risk": g["risk"], "level": lvl,
                         "label": LABEL[lvl], "approval": g["approval"], "limit": cons.get("auto_limit"),
                         "spot_check": cons.get("spot_check"), "has_amount": bool(t and "auto_limit" in t.constraints),
                         "approved": sum(a["status"] == "approved" for a in hist), "rejected": sum(a["status"] == "rejected" for a in hist),
                         "streak": streak, "recommend": rec, "why": why,
                         "hard_rules": bool(t and t.assess)})
        from .s2p import EVENTS
        return {"worker": wid, "autonomy": w["autonomy"], "triggers": w.get("triggers") or [], "events": EVENTS,
                "actions": rows, "checks": checks, "levels": LABEL}

    def _checks(self, wid: str) -> dict:
        suites = [s for s in self.store.list("s2p_suite", limit=5) if s["status"] == "done"]
        if not suites:
            return {}
        res = [r for r in suites[0]["results"] if r.get("worker") == wid]
        return {"suite": suites[0]["id"], "passed": [r["title"] for r in res if r["status"] == "passed"],
                "failed": [r["title"] for r in res if r["status"] == "failed"]} if res else {}

    def set_level(self, wid: str, tool: str, level: str, limit: float | None, actor: str) -> dict:
        if level not in LEVELS:
            raise ValueError(f"level must be one of {LEVELS}")
        g = next((g for g in self.store.list("grant", parent=wid) if g["tool"] == tool and not g.get("revoked")), None)
        if g is None:
            raise KeyError(f"{tool} is not granted to this co-worker")
        if g["risk"] == "read":
            raise ValueError("read actions are always automatic")
        t = CATALOG[tool]
        cons = {k: v for k, v in (g.get("constraints") or {}).items() if k not in ("auto_limit", "spot_check")}
        if "auto_limit" in t.constraints:
            if level != "ask":
                if limit is None or float(limit) <= 0:
                    raise ValueError("set the amount this co-worker may approve alone")
                cons["auto_limit"] = float(limit)
            elif limit:
                cons["auto_limit"] = float(limit)
        if level == "spot":
            if "spot_check" not in t.constraints:
                raise ValueError("this action can only ask every time or act alone")
            cons["spot_check"] = SPOT_PCT
        approval = "always" if level == "ask" else ("on_taint" if g["approval"] == "on_taint" else "never")
        left = (g["expires_at"] - time.time()) / 86400 if g.get("expires_at") else None
        ng = self.svc.add_grant(wid, tool, approval, cons, max(1, left) if left else 90, actor)
        self.store.put("autonomy_change", {"id": ng["id"], "parent": wid, "tool": tool, "from": level_of(g), "to": level,
                                           "limit": cons.get("auto_limit"), "by": actor})
        return ng
