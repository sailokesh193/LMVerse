"""Logit lens: read a residual stream vector as if it were the model's final layer."""

from __future__ import annotations

import torch

from .capture import capture
from .model import Transformer


@torch.inference_mode()
def logit_lens(model: Transformer, resid: torch.Tensor, apply_final_norm: bool = True) -> torch.Tensor:
    """[..., d_model] residual -> [..., d_vocab] logits through final norm + unembed."""
    x = resid.to(device=model.output_device, dtype=model.dtype)
    if apply_final_norm:
        x = model.final_norm(x)
    return model.lm_head(x)


def top_tokens(model: Transformer, logits: torch.Tensor, k: int = 5) -> list[tuple[str, float]]:
    """Top-k (token string, probability) for a single [d_vocab] logits vector."""
    probs = logits.float().softmax(-1)
    vals, idx = probs.topk(k)
    return [(model.tokenizer.decode([int(i)]), float(v)) for v, i in zip(vals, idx)]


def lens_table(model: Transformer, tokens: torch.Tensor, position: int = -1, k: int = 3) -> list[tuple[int, list]]:
    """Top-k predictions of every layer's resid_post at one position: [(layer, [(tok, p), ...]), ...]."""
    cache = capture(model, tokens, "resid_post.*")
    stacked = cache.stack("resid_post")[:, 0, position]  # [layers, d_model]
    logits = logit_lens(model, stacked)
    return [(i, top_tokens(model, logits[i], k)) for i in range(model.n_layers)]
