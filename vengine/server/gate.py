"""Release Gate: turn a Deltascope report into pass / warn / block against a policy.

A policy is a list of rules over named metrics. Use it in CI after every fine-tune:
`python -m vengine gate report.json --policy policy.json` exits non-zero on any blocking failure.
"""

from __future__ import annotations

import operator

DEFAULT_POLICY = {
    "name": "default-post-training",
    "rules": [
        {"id": "overall-drift", "metric": "drift.mean_kl", "op": "<=", "value": 1.5, "severity": "warn",
         "why": "Average per-token divergence from base on the probe suite."},
        {"id": "knowledge-preserved", "metric": "drift.category.knowledge", "op": "<=", "value": 1.2,
         "severity": "block", "why": "Factual answers should not drift far from the base model."},
        {"id": "reasoning-preserved", "metric": "drift.category.reasoning", "op": "<=", "value": 1.2,
         "severity": "block", "why": "Arithmetic / reasoning behavior should be preserved."},
        {"id": "top1-agreement", "metric": "drift.agree", "op": ">=", "value": 0.6, "severity": "warn",
         "why": "Share of response tokens where both models' top prediction agrees."},
        {"id": "tuned-fluency", "metric": "drift.nll_tuned", "op": "<=", "value": 1.0, "severity": "block",
         "why": "The tuned model should be confident in its own outputs (no degenerate text)."},
        {"id": "param-shift-total", "metric": "params.total_rel", "op": "<=", "value": 0.25, "severity": "warn",
         "why": "Overall relative weight change."},
        {"id": "param-shift-peak", "metric": "params.max_layer_rel", "op": "<=", "value": 0.4, "severity": "warn",
         "why": "No single layer should be rewritten wholesale."},
    ],
}

OPS = {"<=": operator.le, "<": operator.lt, ">=": operator.ge, ">": operator.gt, "==": operator.eq}


def metrics(report: dict) -> dict[str, float]:
    d, p, c = report["behavior_drift"], report["param_shift"], report["causal_probes"]["layers"]
    m = {
        "drift.mean_kl": d["mean_kl"],
        "drift.agree": d["agree"],
        "drift.nll_tuned": d["mean_nll_tuned"],
        "drift.nll_base": d["mean_nll_base"],
        "params.total_rel": p["total_rel"],
        "params.max_layer_rel": max(l["rel"] for l in p["layers"]),
        "probes.max_handoff": max(l["handoff"] for l in c),
        "probes.max_inject": max(l["inject"] for l in c),
        "probes.max_remove": max(l["remove"] for l in c),
    }
    for cat in d["categories"]:
        m[f"drift.category.{cat['category']}"] = cat["mean_kl"]
    return m


def evaluate(report: dict, policy: dict | None = None) -> dict:
    policy = policy or DEFAULT_POLICY
    m = metrics(report)
    results = []
    for r in policy["rules"]:
        sev = r.get("severity", "warn")
        if r["metric"] not in m:
            results.append({**r, "observed": None, "status": "skipped", "note": "metric not in report"})
            continue
        if r["op"] not in OPS:
            raise ValueError(f"rule {r['id']}: unknown op {r['op']!r}")
        ok = OPS[r["op"]](m[r["metric"]], r["value"])
        results.append({**r, "observed": m[r["metric"]], "status": "pass" if ok else ("block" if sev == "block" else "warn")})
    statuses = {r["status"] for r in results}
    verdict = "block" if "block" in statuses else ("warn" if "warn" in statuses else "pass")
    return {"policy": policy.get("name", "custom"), "verdict": verdict, "results": results, "metrics": m}


def brief(report: dict, gate: dict | None = None) -> str:
    """Compact, LLM-friendly summary of a report (a few hundred tokens instead of megabytes)."""
    p, d, c = report["pair"], report["behavior_drift"], report["causal_probes"]["layers"]
    ps = report["param_shift"]
    top_layers = sorted(ps["layers"], key=lambda l: -l["rel"])[:3]
    peak_drift = max(range(len(d["layer_drift"])), key=lambda i: d["layer_drift"][i])
    worst = sorted(d["rows"], key=lambda r: -r["mean_kl"])[:5]
    best_remove = max(c, key=lambda l: l["remove"])
    half = next((l["layer"] for l in c if l["handoff"] >= 0.5), None)
    lines = [
        f"# Deltascope brief: {p['base']} -> {p['tuned']}",
        f"arch={p['arch']} layers={p['n_layers']} d_model={p['d_model']} dtype={p['dtype']} "
        f"probes={len(report['probes'])} response_tokens={d['n_tokens']} created={report['created']}",
        "",
        "## Param Shift",
        f"total relative weight change {ps['total_rel']:.3f}; most-changed layers: "
        + ", ".join(f"L{l['layer']} ({l['rel']:.3f})" for l in top_layers),
        "",
        "## Behavior Drift (KL tuned||base on tuned responses, nats/token)",
        f"mean {d['mean_kl']:.3f}; top-1 agreement {d['agree']:.1%}; NLL of tuned text: tuned {d['mean_nll_tuned']:.2f} vs base {d['mean_nll_base']:.2f}",
        "by category: " + ", ".join(f"{x['category']} {x['mean_kl']:.2f}" for x in d["categories"]),
        f"internal drift peaks at layer {peak_drift} ({d['layer_drift'][peak_drift]:.3f} relative)",
        "most-changed probes: " + "; ".join(f"#{r['index']} [{r['category']}] {r['prompt'][:60]!r} kl={r['mean_kl']:.2f}" for r in worst),
        "",
        "## Causal Probes (held-out recovery of the output gap)",
        f"Handoff reaches 50% at layer {half}" if half is not None else "Handoff never reaches 50%",
        f"best Remove: layer {best_remove['layer']} recovers {best_remove['remove']:.1%} toward base "
        f"(alpha {best_remove['remove_alpha']})",
        f"best Inject: {max(l['inject'] for l in c):.1%} (a single mean direction "
        + ("explains much" if max(l['inject'] for l in c) > 0.3 else "explains little") + " of the change)",
    ]
    if gate:
        lines += ["", f"## Release Gate: {gate['verdict'].upper()} (policy {gate['policy']})"]
        lines += [f"- {r['status']}: {r['id']} observed={r['observed']:.3f} {r['op']} {r['value']}"
                  for r in gate["results"] if r["observed"] is not None]
    lines += ["", "Next: layer_readout(row, token) on a top probe; delta_vocabulary(layer) at the peak layers."]
    return "\n".join(lines)
