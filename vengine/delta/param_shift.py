"""Param Shift: where in the network fine-tuning moved the weights, and how low-rank the move is."""

from __future__ import annotations

import torch

from .pair import ModelPair

ATTN = ["q_proj", "k_proj", "v_proj", "o_proj"]
MLP = ["gate_proj", "up_proj", "down_proj"]
NORMS = ["ln1", "ln2", "q_norm", "k_norm"]


def _module_params(model, layer: int) -> dict[str, torch.Tensor]:
    blk = model.blocks[layer]
    out = {}
    for n in ATTN:
        out[n] = getattr(blk.attn, n).weight
    for n in MLP:
        m = getattr(blk.mlp, n, None)
        if m is not None:
            out[n] = m.weight
    for n in ("ln1", "ln2"):
        out[n] = getattr(blk, n).weight
    for n in ("q_norm", "k_norm"):
        m = getattr(blk.attn, n, None)
        if m is not None:
            out[n] = m.weight
    return out


@torch.no_grad()
def delta_stats(wb: torch.Tensor, wt: torch.Tensor, energy: float = 0.9) -> dict:
    wb = wb.to(device=wt.device, dtype=torch.float32)
    d = wt.float() - wb
    base_norm = wb.norm().item()
    dn = d.norm().item()
    out = {"rel": dn / max(base_norm, 1e-12), "delta_norm": dn, "base_norm": base_norm}
    if d.dim() == 2 and dn > 0:
        # Singular values via the smaller Gram matrix: cheap even for the embedding matrix.
        g = d.T @ d if d.shape[0] >= d.shape[1] else d @ d.T
        s2 = torch.linalg.eigvalsh(g.double()).flip(0).clamp_min(0)
        frac = s2.cumsum(0) / s2.sum()
        out["eff_rank"] = int((frac < energy).sum().item()) + 1
        out["top1_share"] = float(s2[0] / s2.sum())
        out["full_rank"] = int(min(d.shape))
    return out


def param_shift(pair: ModelPair, progress=None) -> dict:
    cells = []
    layer_tot = []
    for i in range(pair.n_layers):
        pb, pt = _module_params(pair.base, i), _module_params(pair.tuned, i)
        num = den = 0.0
        for name, wt in pt.items():
            s = delta_stats(pb[name], wt)
            num += s["delta_norm"] ** 2
            den += s["base_norm"] ** 2
            cells.append({"layer": i, "module": name, **s})
        layer_tot.append({"layer": i, "rel": (num / max(den, 1e-24)) ** 0.5})
        if progress:
            progress((i + 1) / pair.n_layers, f"weights: layer {i + 1}/{pair.n_layers}")

    globals_ = [{"module": "embed", **delta_stats(pair.base.embed.weight, pair.tuned.embed.weight)},
                {"module": "final_norm", **delta_stats(pair.base.final_norm.weight, pair.tuned.final_norm.weight)}]
    if not pair.tuned.cfg.tie_embeddings:
        globals_.append({"module": "lm_head", **delta_stats(pair.base.lm_head.weight, pair.tuned.lm_head.weight)})
    modules = [m for m in ATTN + MLP + NORMS if any(c["module"] == m for c in cells)]
    total_num = sum(c["delta_norm"] ** 2 for c in cells) + sum(g["delta_norm"] ** 2 for g in globals_)
    total_den = sum(c["base_norm"] ** 2 for c in cells) + sum(g["base_norm"] ** 2 for g in globals_)
    return {
        "modules": modules,
        "cells": cells,
        "layers": layer_tot,
        "globals": globals_,
        "total_rel": (total_num / total_den) ** 0.5,
    }
