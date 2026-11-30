"""Behavior Drift: on the tuned model's own responses, where do the two models disagree?

Output disagreement is KL(tuned || base) at every response token. Internal disagreement is the
relative distance between the two residual streams at every layer and token. Along the way we
accumulate the mean residual difference per layer: the 'delta direction' used by the Causal Probes.
"""

from __future__ import annotations

from collections import defaultdict

import torch

from ..generate import generate
from .pair import ModelPair, Sequences, build_sequences, kl, pad_left
from .probes import Probe


def make_sequences(pair: ModelPair, probes: list[Probe], max_new_tokens: int, chunk: int = 12) -> Sequences:
    tok = pair.tokenizer
    pad = tok.pad_token_id if tok.pad_token_id is not None else (tok.eos_token_id or 0)
    prompts = [pair.encode(p) for p in probes]
    resps: list[list[int]] = []
    with pair.tuned_lock:
        for i in range(0, len(prompts), chunk):
            ids, mask = pad_left(prompts[i:i + chunk], pad)
            for c in generate(pair.tuned, ids, max_tokens=max_new_tokens, attention_mask=mask):
                resps.append(c.token_ids or [pad])
    return build_sequences(prompts, resps, pad)


@torch.inference_mode()
def _run(model, seqs: Sequences, lock):
    """Forward with resid_post.* captured. Returns (logprobs at scored positions, hidden [L, n, d] cpu)."""
    acts = {}

    def save(x, ctx):
        acts[ctx.address.layer] = x

    with lock, model.hooks([("resid_post.*", save)]):
        logits = model(seqs.ids, attention_mask=seqs.mask)
    sc = seqs.score
    lp = logits[sc.to(logits.device)].float().log_softmax(-1)
    hid = torch.stack([acts[i][sc.to(acts[i].device)].float().cpu() for i in range(model.n_layers)])
    return lp, hid


def _top(lp: torch.Tensor, k: int, decode) -> list[list]:
    v, i = lp.exp().topk(k, dim=-1)
    return [[[decode(int(t)), round(float(p), 4)] for p, t in zip(vr, ir)] for vr, ir in zip(v, i)]


def behavior_drift(pair: ModelPair, probes: list[Probe], seqs: Sequences, fit_rows: list[int],
              chunk: int = 6, progress=None) -> tuple[dict, torch.Tensor, torch.Tensor, dict]:
    """Returns (report, deltas [L, d] mean tuned-minus-base residual over fit rows' response tokens,
    resid_norm [L] mean base residual norm, hidden {"base"|"tuned": [L, n_tokens, d] cpu fp16})."""
    L = pair.n_layers
    dec = lambda t: pair.tokenizer.decode([t])
    delta_sum = torch.zeros(L, pair.base.d_model, dtype=torch.float64)
    norm_sum = torch.zeros(L, dtype=torch.float64)
    n_fit = 0
    rows_out = []
    hidden = {"base": [], "tuned": []}
    fit = set(fit_rows)
    for c0 in range(0, seqs.B, chunk):
        rows = list(range(c0, min(c0 + chunk, seqs.B)))
        sub = seqs.rows(rows)
        lp_t, h_t = _run(pair.tuned, sub, pair.tuned_lock)
        lp_b, h_b = _run(pair.base, sub, pair.base_lock)
        lp_b = lp_b.to(lp_t.device)
        k = kl(lp_t, lp_b).cpu()
        top_t, top_b = _top(lp_t, 3, dec), _top(lp_b, 3, dec)
        tgt = torch.tensor([t for r in sub.resp_ids for t in r], device=lp_t.device)
        nll_t = (-lp_t.gather(-1, tgt[:, None]).squeeze(-1)).cpu()
        nll_b = (-lp_b.gather(-1, tgt[:, None]).squeeze(-1)).cpu()
        agree = (lp_t.argmax(-1) == lp_b.argmax(-1)).cpu()
        hidden["base"].append(h_b.half())
        hidden["tuned"].append(h_t.half())
        diff = h_t - h_b  # [L, n, d]
        rel = (diff.norm(dim=-1) / h_b.norm(dim=-1).clamp_min(1e-6))  # [L, n]

        start = 0
        for j, r in enumerate(rows):
            n = len(sub.resp_ids[j])
            sl = slice(start, start + n)
            start += n
            if r in fit:
                delta_sum += diff[:, sl].sum(1).double()
                norm_sum += h_b[:, sl].norm(dim=-1).sum(1).double()
                n_fit += n
            rows_out.append({
                "index": r,
                "prompt": probes[r].text,
                "category": probes[r].category,
                "split": "fit" if r in fit else "eval",
                "response": pair.tokenizer.decode(sub.resp_ids[j], skip_special_tokens=True),
                "tokens": [dec(t) for t in sub.resp_ids[j]],
                "kl": [round(float(x), 5) for x in k[sl]],
                "nll_tuned": [round(float(x), 4) for x in nll_t[sl]],
                "nll_base": [round(float(x), 4) for x in nll_b[sl]],
                "top_tuned": top_t[sl],
                "top_base": top_b[sl],
                "layer_drift": [[round(float(x), 4) for x in rel[l, sl]] for l in range(L)],
                "mean_kl": float(k[sl].mean()),
                "agree": float(agree[sl].float().mean()),
                "mean_nll_tuned": float(nll_t[sl].mean()),
                "mean_nll_base": float(nll_b[sl].mean()),
            })
        if progress:
            progress(min(c0 + chunk, seqs.B) / seqs.B, f"drift: {min(c0 + chunk, seqs.B)}/{seqs.B} probes")

    rows_out.sort(key=lambda r: r["index"])
    all_tok = sum(len(r["kl"]) for r in rows_out)
    by_cat = defaultdict(list)
    for r in rows_out:
        by_cat[r["category"]].append(r)
    layer_mean = [
        sum(sum(r["layer_drift"][l]) for r in rows_out) / max(all_tok, 1) for l in range(L)
    ]
    report = {
        "rows": rows_out,
        "mean_kl": sum(sum(r["kl"]) for r in rows_out) / max(all_tok, 1),
        "agree": sum(r["agree"] * len(r["kl"]) for r in rows_out) / max(all_tok, 1),
        "mean_nll_tuned": sum(r["mean_nll_tuned"] * len(r["kl"]) for r in rows_out) / max(all_tok, 1),
        "mean_nll_base": sum(r["mean_nll_base"] * len(r["kl"]) for r in rows_out) / max(all_tok, 1),
        "n_tokens": all_tok,
        "categories": sorted(
            [{"category": c, "mean_kl": sum(sum(r["kl"]) for r in rs) / max(sum(len(r["kl"]) for r in rs), 1),
              "n": len(rs)} for c, rs in by_cat.items()],
            key=lambda c: -c["mean_kl"]),
        "layer_drift": layer_mean,
    }
    deltas = (delta_sum / max(n_fit, 1)).float()
    resid_norm = (norm_sum / max(n_fit, 1)).float()
    hidden = {k: torch.cat(v, dim=1) for k, v in hidden.items()}
    return report, deltas, resid_norm, hidden
