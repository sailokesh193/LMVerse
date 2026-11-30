"""Depth Projector: carry a mid-layer residual state forward into final-layer coordinates.

Two ways to read what a layer "is about to say":

* Direct readout     unembed(final_norm(h_l))            -- assumes layer l already speaks the
                                                            output layer's coordinates
* Projected readout  unembed(final_norm(P_l h_l))        -- P_l is the Depth Projector

P_l is the average sensitivity of the final residual stream to layer l, over a text corpus:

    P_l = mean over source t and later positions t' >= t of  d h_final[t'] / d h_l[t]

(The idea follows the Jacobian-based readouts in Gurnee et al. 2026; the direct readout is the
special case P_l = I.)

How we fit P_l: one backward pass from  sum_t' h_final[t'][i]  yields row i of
sum_t' d h_final[t'] / d h_l[t]  for every layer and every source position at once (causality makes
t' < t vanish). Running c copies of a text with one-hot gradients on c different output dims gives
c rows per pass, so d_model / c passes per text fit every layer's projector.
"""

from __future__ import annotations

from contextlib import nullcontext

import torch

from ..model import Transformer


def fit_projector(model: Transformer, token_lists: list[list[int]], chunk: int = 16, lock=None,
                  progress=None, should_stop=lambda: False) -> torch.Tensor:
    """Returns P [n_layers, d_model, d_model] float32 on the model's output device.
    P[n_layers - 1] is the identity (the last layer *is* the final residual)."""
    L, d = model.n_layers, model.d_model
    dev = model.output_device
    P = torch.zeros(L, d, d, dtype=torch.float32, device=dev)
    pairs = 0
    total = len(token_lists) * ((d + chunk - 1) // chunk)
    step = 0
    for toks in token_lists:
        T = len(toks)
        text = torch.tensor(toks, dtype=torch.long)[None]
        for i0 in range(0, d, chunk):
            if should_stop():
                raise InterruptedError("stopped")
            c = min(chunk, d - i0)
            saved: dict[int, torch.Tensor] = {}

            def leaf(x, ctx):  # make the graph start here so every residual requires grad
                return x.detach().requires_grad_(True)

            def grab(x, ctx):
                saved[ctx.address.layer] = x

            with (lock or nullcontext()), torch.enable_grad(), \
                    model.hooks([("embed", leaf), ("resid_post.*", grab)]):
                model(text.expand(c, T), stop_at_layer=L)
                out = saved[L - 1]
                g = torch.zeros_like(out)
                g[torch.arange(c), :, torch.arange(i0, i0 + c)] = 1
                grads = torch.autograd.grad(out, [saved[l] for l in range(L - 1)], g)
            for l, gr in enumerate(grads):
                P[l, i0:i0 + c] += gr.float().sum(1).to(dev)  # sum over source positions
            step += 1
            if progress:
                progress(step / total, f"projector: {step}/{total} passes")
        pairs += T * (T + 1) // 2
    P /= pairs
    P[L - 1] = torch.eye(d, device=dev)
    return P


@torch.inference_mode()
def readout(model: Transformer, h: torch.Tensor, layer: int, P: torch.Tensor | None = None) -> torch.Tensor:
    """[..., d] residual at `layer` -> [..., V] float32 logits. P=None: direct readout."""
    x = h.to(device=model.output_device, dtype=torch.float32)
    if P is not None:
        x = x @ P[layer].T
    return model.lm_head(model.final_norm(x.to(model.dtype))).float()
