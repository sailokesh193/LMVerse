"""Router: choose a model for each step from complexity, availability, cost and data policy.

Every decision is returned with its reasons and the full candidate table, and stored in the trace,
so routing is auditable and (later) learnable from outcomes.
"""

from __future__ import annotations

import re

from .models import Registry

_HARD = re.compile(r"\b(analy[sz]e|compare|plan|investigate|why|explain|reason|summari[sz]e|draft|write|"
                   r"calculate|multi|steps?|policy|refund|escalat|debug|code)\w*", re.I)


def complexity(task: str, n_tools: int, step: int, had_error: bool) -> tuple[float, list[str]]:
    reasons = []
    score = 0.0
    words = len(task.split())
    if words > 40:
        score += 0.25
        reasons.append(f"long task ({words} words)")
    hits = sorted({m.group(0).lower() for m in _HARD.finditer(task)})
    if hits:
        score += min(0.15 * len(hits), 0.45)
        reasons.append("reasoning cues: " + ", ".join(hits[:5]))
    if n_tools:
        score += 0.3
        reasons.append(f"{n_tools} tools available (needs reliable tool calling)")
    if step > 0:
        score += 0.1
        reasons.append("mid-run step with tool results")
    if had_error:
        score += 0.4
        reasons.append("previous attempt failed: escalate")
    return min(score, 1.0), reasons or ["short, simple request"]


def required_tier(c: float) -> int:
    return 1 if c < 0.3 else (2 if c < 0.6 else 3)


def route(reg: Registry, worker: dict, task: str, n_tools: int, step: int = 0,
          exclude: set[str] | None = None, had_error: bool = False) -> dict:
    policy = worker.get("model_policy", {})
    allowed = set(policy.get("allowed_models") or reg.entries.keys())
    data_class = worker.get("data_class", "internal")
    c, why = complexity(task, n_tools, step, had_error)
    need = max(required_tier(c), int(policy.get("min_tier", 1)))
    table = []
    for mid, e in reg.entries.items():
        ok, health = reg.health(mid)
        row = {"model": mid, "tier": e.tier, "cost": e.cost, "eligible": False, "why": ""}
        if mid not in allowed:
            row["why"] = "not allowed for this worker"
        elif exclude and mid in exclude:
            row["why"] = "excluded after failure"
        elif data_class not in e.data_classes:
            row["why"] = f"data class '{data_class}' not permitted on this model"
        elif n_tools and not e.tools:
            row["why"] = "not reliable at tool calling"
        elif not ok:
            row["why"] = health
        else:
            row["eligible"], row["why"] = True, "ok"
        table.append(row)
    eligible = [r for r in table if r["eligible"]]
    if not eligible:
        return {"model": None, "complexity": c, "required_tier": need, "reasons": why,
                "candidates": table, "note": "no eligible model"}
    strong = [r for r in eligible if r["tier"] >= need]
    if strong:  # cheapest model that is strong enough; prefer the worker's preferred model on ties
        pref = policy.get("preferred")
        pick = min(strong, key=lambda r: (r["cost"], r["tier"], r["model"] != pref))
        note = f"cheapest eligible model with tier >= {need}"
    else:
        pick = max(eligible, key=lambda r: r["tier"])
        note = f"no eligible model reaches tier {need}; using strongest available (degraded)"
    return {"model": pick["model"], "complexity": round(c, 2), "required_tier": need, "reasons": why,
            "candidates": table, "note": note}
