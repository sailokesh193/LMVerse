"""Validate vengine against HF Transformers, point by point.

We hook the HF model's own modules at the places that correspond to our standardized points,
run the same tokens through both models, and compare.
"""

from __future__ import annotations

from dataclasses import dataclass

import torch

from .capture import run_with_cache
from .model import Transformer


@dataclass
class PointDiff:
    address: str
    max_abs: float
    rel: float  # ||a - b|| / ||b||
    cos: float

    def ok(self, tol: float) -> bool:
        return self.rel <= tol


def _out(o):
    return o[0] if isinstance(o, tuple) else o


def _hf_layers(hf):
    if hasattr(hf, "transformer"):  # gpt2
        return hf.transformer.h
    return hf.model.layers


def hf_capture(hf, cfg, tokens: torch.Tensor) -> dict[str, torch.Tensor]:
    """Run the HF model with forward hooks; return {address: tensor} in our layouts."""
    acts: dict[str, torch.Tensor] = {}
    handles = []
    H, K, D = cfg.n_heads, cfg.n_kv_heads, cfg.d_head

    def fwd(name, fn=lambda t: t):
        def hook(_m, _args, out):
            acts[name] = fn(_out(out)).detach()
        return hook

    def pre(name, fn=lambda t: t):
        def hook(_m, args, kwargs):
            x = args[0] if args else kwargs.get("hidden_states", next(iter(kwargs.values())))
            acts[name] = fn(x).detach()
        return hook

    def heads(n):
        return lambda t: t.view(*t.shape[:-1], n, D)

    def reg(mod, name, fn=lambda t: t):
        handles.append(mod.register_forward_hook(fwd(name, fn)))

    def reg_pre(mod, name, fn=lambda t: t):
        handles.append(mod.register_forward_pre_hook(pre(name, fn), with_kwargs=True))

    gpt2 = cfg.model_type == "gpt2"
    if gpt2:
        reg(hf.transformer.wte, "embed")
        reg(hf.transformer.wpe, "pos_embed")
        reg(hf.transformer.ln_f, "final_norm")
    else:
        reg(hf.model.embed_tokens, "embed")
        reg(hf.model.norm, "final_norm")

    for i, L in enumerate(_hf_layers(hf)):
        reg_pre(L, f"resid_pre.{i}")
        reg(L, f"resid_post.{i}")
        if gpt2:
            reg(L.ln_1, f"attn_in.{i}")
            reg(L.attn, f"attn_out.{i}")
            reg(L.ln_2, f"mlp_in.{i}")
            reg(L.mlp, f"mlp_out.{i}")
            reg_pre(L.attn.c_proj, f"z.{i}", heads(H))
            reg(L.mlp.c_fc, f"mlp_pre.{i}")
            reg(L.mlp.act, f"mlp_act.{i}")
            reg_pre(L.mlp.c_proj, f"mlp_post.{i}")
        else:
            A = L.self_attn
            reg(L.input_layernorm, f"attn_in.{i}")
            reg(A, f"attn_out.{i}")
            reg(L.post_attention_layernorm, f"mlp_in.{i}")
            reg(L.mlp, f"mlp_out.{i}")
            reg(A.q_proj, f"q.{i}", heads(H))
            reg(A.k_proj, f"k.{i}", heads(K))
            reg(A.v_proj, f"v.{i}", heads(K))
            if cfg.qk_norm:  # HF qwen3 norms [b, pos, heads, D] before transposing
                reg(A.q_norm, f"q_normed.{i}")
                reg(A.k_norm, f"k_normed.{i}")
            reg_pre(A.o_proj, f"z.{i}", heads(H))
            reg(L.mlp.gate_proj, f"mlp_pre.{i}")
            reg(L.mlp.up_proj, f"mlp_pre_linear.{i}")
            reg(L.mlp.act_fn, f"mlp_act.{i}")
            reg_pre(L.mlp.down_proj, f"mlp_post.{i}")
    try:
        with torch.inference_mode():
            out = hf(tokens.to(hf.device), output_attentions=True)
    finally:
        for h in handles:
            h.remove()
    acts["logits"] = out.logits.detach()
    for i, a in enumerate(out.attentions or []):
        if a is not None:
            acts[f"attn_probs.{i}"] = a.detach()
    return acts


def compare(model: Transformer, hf, tokens: torch.Tensor) -> list[PointDiff]:
    ref = hf_capture(hf, model.cfg, tokens)
    names = [n for n in ref if n in model.hook_points]
    _, ours = run_with_cache(model, tokens, names)
    diffs = []
    for n in names:
        a = ours[n].float().to(ref[n].device)
        b = ref[n].float()
        if a.shape != b.shape:
            raise AssertionError(f"{n}: shape {tuple(a.shape)} vs HF {tuple(b.shape)}")
        d = (a - b)
        diffs.append(PointDiff(
            n,
            float(d.abs().max()),
            float(d.norm() / b.norm().clamp_min(1e-12)),
            float(torch.nn.functional.cosine_similarity(a.flatten(), b.flatten(), dim=0)),
        ))
    return diffs


def load_hf(name_or_path: str, device, dtype):
    from transformers import AutoModelForCausalLM

    hf = AutoModelForCausalLM.from_pretrained(name_or_path, dtype=dtype, attn_implementation="eager")
    return hf.to(device).eval()


def validate(name: str, device: str = "cpu", dtype: str = "float32", prompt: str | None = None,
             tol: float | None = None, verbose: bool = True, hf_device: str | None = None) -> list[PointDiff]:
    from .loading import _DTYPES, load_model, resolve_checkpoint

    path = str(resolve_checkpoint(name))
    torch_dtype = _DTYPES[dtype]
    model = load_model(path, device=device, dtype=torch_dtype)
    hf = load_hf(path, hf_device or device, torch_dtype)
    if prompt is None:
        prompt = "The capital of France is Paris. The capital of Germany is"
    tokens = model.to_tokens(prompt) if model.tokenizer else torch.randint(0, model.cfg.d_vocab, (1, 16))
    diffs = compare(model, hf, tokens)
    tol = tol if tol is not None else (1e-4 if torch_dtype == torch.float32 else 3e-2)
    if verbose:
        bad = [d for d in diffs if not d.ok(tol)]
        print(f"{name}: compared {len(diffs)} points against HF ({dtype}, {device}), tol rel<={tol:g}")
        worst = sorted(diffs, key=lambda d: -d.rel)[:8]
        for d in worst:
            print(f"  {d.address:<22} rel={d.rel:.2e}  max_abs={d.max_abs:.2e}  cos={d.cos:.6f}")
        print("PASS" if not bad else f"FAIL: {len(bad)} points over tolerance: {[d.address for d in bad][:10]}")
    return diffs
