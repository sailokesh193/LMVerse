"""Causal Probes: how much of the fine-tune's behavior can we move between the two models?

Measured on held-out probes (delta directions are fit on the other split) as *recovery*: the
fraction of the output gap KL(target || source) that the intervention closes.

* Inject   base + a*delta_l at resid_post.l -> behaves like tuned?  (is the change ~one direction?)
* Remove   tuned - a*delta_l                -> behaves like base?   (is that direction necessary?)
* Handoff  base continues from tuned's whole resid_post.l -> tuned?  (how much of the change is
           already computed by layer l, versus added by the layers after it?)
"""

from __future__ import annotations

import torch

from .pair import ModelPair, Sequences, kl, scored_logprobs

DEFAULT_ALPHAS = (0.5, 1.0, 1.5, 2.0, 3.0)


def _add_fn(vec: torch.Tensor, alpha: float, mask: torch.Tensor):
    cache: dict = {}

    def fn(x, ctx):
        key = x.device
        if key not in cache:
            cache[key] = (vec.to(device=x.device, dtype=x.dtype), mask.to(x.device)[..., None].to(x.dtype))
        v, m = cache[key]
        return x + alpha * v * m

    return fn


def _replace_fn(value: torch.Tensor):
    def fn(x, ctx):
        return value.to(device=x.device, dtype=x.dtype)

    return fn


@torch.inference_mode()
def _capture_resid(model, seqs: Sequences) -> dict[int, torch.Tensor]:
    acts = {}

    def save(x, ctx):
        acts[ctx.address.layer] = x.clone()

    with model.hooks([("resid_post.*", save)]):
        model(seqs.ids, attention_mask=seqs.mask, stop_at_layer=model.n_layers)
    return acts


def causal_probes(pair: ModelPair, seqs: Sequences, eval_rows: list[int], deltas: torch.Tensor,
               alphas=DEFAULT_ALPHAS, layers: list[int] | None = None, progress=None) -> dict:
    ev = seqs.rows(eval_rows)
    smask = ev.steer_mask()
    layers = list(range(pair.n_layers)) if layers is None else layers
    dev = pair.tuned.output_device

    with pair.tuned_lock:
        lp_t = scored_logprobs(pair.tuned, ev)
        tuned_resid = _capture_resid(pair.tuned, ev)
    with pair.base_lock:
        lp_b = scored_logprobs(pair.base, ev).to(dev)
    gap_fwd = kl(lp_t, lp_b).sum().item()  # KL(tuned || base)
    gap_rev = kl(lp_b, lp_t).sum().item()  # KL(base || tuned)

    out = []
    total = len(layers) * (2 * len(alphas) + 1)
    done = 0

    def tick(msg):
        nonlocal done
        done += 1
        if progress:
            progress(done / total, msg)

    for l in layers:
        addr = f"resid_post.{l}"
        d = deltas[l]
        fwd, rev = [], []
        for a in alphas:
            with pair.base_lock:
                lp = scored_logprobs(pair.base, ev, [(addr, _add_fn(d, a, smask))]).to(dev)
            fwd.append(1 - kl(lp_t, lp).sum().item() / gap_fwd)
            tick(f"inject: layer {l} alpha {a}")
        for a in alphas:
            with pair.tuned_lock:
                lp = scored_logprobs(pair.tuned, ev, [(addr, _add_fn(d, -a, smask))])
            rev.append(1 - kl(lp_b, lp).sum().item() / gap_rev)
            tick(f"remove: layer {l} alpha {a}")
        with pair.base_lock:
            lp = scored_logprobs(pair.base, ev, [(addr, _replace_fn(tuned_resid[l]))]).to(dev)
        handoff = 1 - kl(lp_t, lp).sum().item() / gap_fwd
        tick(f"handoff: layer {l}")
        bf, br = max(range(len(alphas)), key=lambda i: fwd[i]), max(range(len(alphas)), key=lambda i: rev[i])
        out.append({
            "layer": l,
            "inject": fwd[bf], "inject_alpha": alphas[bf], "inject_curve": fwd,
            "remove": rev[br], "remove_alpha": alphas[br], "remove_curve": rev,
            "handoff": handoff,
            "delta_norm": float(d.norm()),
        })
    return {"alphas": list(alphas), "layers": out, "gap_kl": gap_fwd / max(int(ev.score.sum()), 1),
            "eval_rows": eval_rows}
