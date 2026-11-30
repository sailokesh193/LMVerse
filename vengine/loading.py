"""load_model(): fetch a HF checkpoint and map its weights onto our Transformer."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Iterator

import torch
from safetensors import safe_open

from .config import LLAMA_LIKE, ModelConfig
from .model import Transformer

_DTYPES = {
    "float32": torch.float32, "fp32": torch.float32,
    "float16": torch.float16, "fp16": torch.float16, "half": torch.float16,
    "bfloat16": torch.bfloat16, "bf16": torch.bfloat16,
}


def resolve_checkpoint(name: str, revision: str | None = None) -> Path:
    if os.path.isdir(name):
        return Path(name)
    from huggingface_hub import snapshot_download

    kw = dict(revision=revision, allow_patterns=["*.json", "*.safetensors", "*.model", "*.txt", "*.tiktoken"])
    try:  # prefer the local cache: no network round-trips when the model is already downloaded
        path = Path(snapshot_download(name, local_files_only=True, **kw))
        if any(path.glob("*.safetensors")) and (path / "config.json").exists():
            return path
    except Exception:
        pass
    return Path(snapshot_download(name, **kw))


def read_config(path: Path) -> ModelConfig:
    with open(path / "config.json") as f:
        hf = json.load(f)
    if "text_config" in hf and "num_hidden_layers" not in hf:
        hf = {**hf["text_config"], "model_type": hf["text_config"].get("model_type", hf.get("model_type"))}
    return ModelConfig.from_hf(hf)


def _iter_safetensors(path: Path) -> Iterator[tuple[str, torch.Tensor]]:
    files = sorted(path.glob("*.safetensors"))
    if not files:
        raise FileNotFoundError(f"no .safetensors files in {path} (pickle checkpoints are not loaded)")
    for file in files:
        with safe_open(str(file), framework="pt") as f:
            for key in f.keys():
                yield key, f.get_tensor(key)


# ---- per-family name mapping: HF key -> list of (our key, tensor) ------------------------------

_LLAMA_RULES = [
    (r"^model\.embed_tokens\.", "embed."),
    (r"^model\.norm\.", "final_norm."),
    (r"^model\.layers\.(\d+)\.input_layernorm\.", r"blocks.\1.ln1."),
    (r"^model\.layers\.(\d+)\.post_attention_layernorm\.", r"blocks.\1.ln2."),
    (r"^model\.layers\.(\d+)\.self_attn\.", r"blocks.\1.attn."),
    (r"^model\.layers\.(\d+)\.mlp\.", r"blocks.\1.mlp."),
    (r"^lm_head\.", "lm_head."),
]


def _map_llama(key: str, t: torch.Tensor):
    key = re.sub(r"^model\.language_model\.", "model.", key)
    for pat, rep in _LLAMA_RULES:
        if re.match(pat, key):
            return [(re.sub(pat, rep, key), t)]
    return []  # e.g. rotary inv_freq buffers


def _map_gpt2(cfg: ModelConfig):
    d = cfg.d_model

    def fn(key: str, t: torch.Tensor):
        key = re.sub(r"^transformer\.", "", key)
        if key.endswith(".attn.bias") or key.endswith(".attn.masked_bias"):
            return []  # causal-mask buffers
        simple = {"wte.weight": "embed.weight", "wpe.weight": "pos_embed.weight",
                  "ln_f.weight": "final_norm.weight", "ln_f.bias": "final_norm.bias",
                  "lm_head.weight": "lm_head.weight"}
        if key in simple:
            return [(simple[key], t)]
        m = re.match(r"^h\.(\d+)\.(.+)$", key)
        if not m:
            return []
        i, rest = m.groups()
        pre = f"blocks.{i}."
        if rest.startswith("ln_1."):
            return [(pre + "ln1." + rest[5:], t)]
        if rest.startswith("ln_2."):
            return [(pre + "ln2." + rest[5:], t)]
        # GPT-2 uses Conv1D: weights are [in, out], so transpose to nn.Linear's [out, in].
        if rest == "attn.c_attn.weight":
            q, k, v = t.t().split(d, dim=0)
            return [(pre + "attn.q_proj.weight", q), (pre + "attn.k_proj.weight", k), (pre + "attn.v_proj.weight", v)]
        if rest == "attn.c_attn.bias":
            q, k, v = t.split(d, dim=0)
            return [(pre + "attn.q_proj.bias", q), (pre + "attn.k_proj.bias", k), (pre + "attn.v_proj.bias", v)]
        names = {"attn.c_proj": "attn.o_proj", "mlp.c_fc": "mlp.up_proj", "mlp.c_proj": "mlp.down_proj"}
        mod, kind = rest.rsplit(".", 1)
        if mod in names:
            return [(pre + names[mod] + "." + kind, t.t() if kind == "weight" else t)]
        return []

    return fn


def load_weights(model: Transformer, path: Path, dtype: torch.dtype) -> None:
    cfg = model.cfg
    mapper = _map_gpt2(cfg) if cfg.model_type == "gpt2" else _map_llama
    params = dict(model.named_parameters(remove_duplicate=False))
    loaded: set[str] = set()
    for key, tensor in _iter_safetensors(path):
        for ours, t in mapper(key, tensor):
            if ours == "lm_head.weight" and cfg.tie_embeddings:
                continue  # tied: comes from the embedding
            if ours not in params:
                raise KeyError(f"checkpoint key {key!r} -> {ours!r} has no matching parameter")
            p = params[ours]
            if p.shape != t.shape:
                raise ValueError(f"{ours}: checkpoint shape {tuple(t.shape)} != model shape {tuple(p.shape)}")
            with torch.no_grad():
                p.copy_(t.to(dtype))
            loaded.add(ours)
    missing = [n for n in params if n not in loaded and not (n == "lm_head.weight" and cfg.tie_embeddings)]
    if cfg.tie_embeddings:
        loaded.add("lm_head.weight")
    if missing:
        raise KeyError(f"weights missing from checkpoint: {missing[:8]}{'...' if len(missing) > 8 else ''}")


def load_model(
    name: str,
    device: str | torch.device | None = None,
    dtype: str | torch.dtype | None = None,
    devices: list[str] | None = None,
    revision: str | None = None,
    tokenizer: bool = True,
) -> Transformer:
    """Load a HF causal LM (by hub id or local directory) into vengine.

    device: where to put the model (default: cuda if available). devices: split layers across
    several GPUs instead, e.g. ``["cuda:0", "cuda:1", "cuda:2"]``. dtype: default is the
    checkpoint's dtype on GPU and float32 on CPU.
    """
    path = resolve_checkpoint(name, revision)
    cfg = read_config(path)
    if devices:
        device = devices[0]
    device = torch.device(device or ("cuda" if torch.cuda.is_available() else "cpu"))
    if isinstance(dtype, str):
        dtype = _DTYPES[dtype]
    if dtype is None:
        dtype = _DTYPES.get(cfg.dtype or "float32", torch.float32) if device.type == "cuda" else torch.float32

    with torch.device("meta"):
        model = Transformer(cfg)
    target = torch.device(devices[0]) if devices else device
    model.to_empty(device=target)
    if cfg.tie_embeddings:  # to_empty() breaks the tie; restore it
        model.lm_head.weight = model.embed.weight
    model.to(dtype)
    load_weights(model, path, dtype)
    if devices and len(devices) > 1:
        model.place(devices)
    model.eval().requires_grad_(False)
    model.name_or_path = name

    if tokenizer:
        try:
            from transformers import AutoTokenizer

            model.tokenizer = AutoTokenizer.from_pretrained(str(path))
        except Exception as e:  # tokenizer files may be absent (e.g. tiny test checkpoints)
            model.tokenizer = None
            model._tokenizer_error = e
    return model
