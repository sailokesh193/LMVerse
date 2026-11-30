"""Proof it improves: per co-worker, per calendar week, how much of its work needed nobody and how much a person had
to correct. Computed only from what happened (runs, human decisions, recorded mistakes); test runs are left out.

A co-worker with a domain measure of its own (the Spend Analyst's right-first-time per import) shows that instead.
"""

from __future__ import annotations

import time

SCRIPTED = {"scenario-script", "replay-reviewer"}


def _is_test(r: dict) -> bool:
    return str(r.get("task_ref") or "").startswith("SCN-") or "scn-" in (r.get("task") or "")[:200]


def weekly(svc, wid: str, weeks: int = 8) -> dict:
    sp = svc.spend.evidence(wid)
    if sp is not None:
        return sp
    store = svc.store
    runs = [r for r in store.list("run", parent=wid, limit=5000)
            if r["status"] in ("completed", "failed", "stopped") and not _is_test(r)]
    touched: set[str] = set()
    for a in store.list("approval", limit=20000):
        if a.get("worker") == wid and a.get("decided_by") and a["decided_by"] not in SCRIPTED:
            touched.add(a["parent"])
    corrected = {m.get("run") for m in store.list("mistake", parent=wid, limit=5000) if m.get("run")}
    lessons = store.list("lesson", parent=wid, limit=2000)
    buckets: dict[str, dict] = {}
    for r in runs:
        t = r.get("finished") or r["started"]
        key = time.strftime("%G-W%V", time.localtime(t))
        b = buckets.setdefault(key, {"jobs": 0, "alone": 0, "corrected": 0, "end": 0.0})
        b["jobs"] += 1
        b["alone"] += r["id"] not in touched and r["id"] not in corrected and r["status"] == "completed"
        b["corrected"] += r["id"] in corrected
        b["end"] = max(b["end"], t)
    pts = []
    for key in sorted(buckets)[-weeks:]:
        b = buckets[key]
        pts.append({"period": "Week " + key.split("-W")[1].lstrip("0") + " · " + key[:4], "n": b["jobs"],
                    "lessons": sum(1 for l in lessons if l["created"] <= b["end"] and l.get("active")),
                    "values": {"alone": round(100 * b["alone"] / b["jobs"], 1),
                               "corrected": round(100 * b["corrected"] / b["jobs"], 1)}})
    return {"kind": "jobs", "unit": "%", "points": pts,
            "series": [{"key": "alone", "label": "Done without a person", "better": "up"},
                       {"key": "corrected", "label": "Corrected by a person", "better": "down"}],
            "note": "Each point is a calendar week of real work (test runs left out). Without a person: finished with no "
                    "approval, question or correction."}
