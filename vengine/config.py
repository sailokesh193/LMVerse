"""ModelConfig: one schema for every supported family, built from a HF config.json."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

LLAMA_LIKE = ("llama", "mistral", "qwen2", "qwen3")
SUPPORTED = ("gpt2",) + LLAMA_LIKE


@dataclass
class ModelConfig:
    model_type: str
    n_layers: int
    d_model: int
    n_heads: int
    n_kv_heads: int
    d_head: int
    d_mlp: int
    d_vocab: int
    n_ctx: int
    norm: str = "rmsnorm"  # "rmsnorm" | "layernorm"
    norm_eps: float = 1e-6
    act: str = "silu"
    gated_mlp: bool = True
    positional: str = "rope"  # "rope" | "learned"
    rope_theta: float = 10000.0
    rope_scaling: dict | None = None
    qkv_bias: bool = False
    o_bias: bool = False
    mlp_bias: bool = False
    qk_norm: bool = False
    tie_embeddings: bool = False
    sliding_window: int | None = None
    bos_token_id: int | None = None
    eos_token_id: int | list[int] | None = None
    dtype: str | None = None
    extra: dict = field(default_factory=dict)

    def has(self, feature: str | None) -> bool:
        if feature is None:
            return True
        return {
            "learned_pos": self.positional == "learned",
            "rope": self.positional == "rope",
            "qk_norm": self.qk_norm,
            "gated_mlp": self.gated_mlp,
        }[feature]

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_hf(cls, hf: dict[str, Any]) -> "ModelConfig":
        mt = hf.get("model_type")
        if mt not in SUPPORTED:
            raise NotImplementedError(f"model_type {mt!r} not supported yet (supported: {', '.join(SUPPORTED)})")
        dtype = hf.get("dtype") or hf.get("torch_dtype")
        if mt == "gpt2":
            d = hf["n_embd"]
            return cls(
                model_type=mt,
                n_layers=hf["n_layer"],
                d_model=d,
                n_heads=hf["n_head"],
                n_kv_heads=hf["n_head"],
                d_head=d // hf["n_head"],
                d_mlp=hf.get("n_inner") or 4 * d,
                d_vocab=hf["vocab_size"],
                n_ctx=hf.get("n_positions", 1024),
                norm="layernorm",
                norm_eps=hf.get("layer_norm_epsilon", 1e-5),
                act=hf.get("activation_function", "gelu_new"),
                gated_mlp=False,
                positional="learned",
                qkv_bias=True,
                o_bias=True,
                mlp_bias=True,
                tie_embeddings=hf.get("tie_word_embeddings", True),
                bos_token_id=hf.get("bos_token_id"),
                eos_token_id=hf.get("eos_token_id"),
                dtype=dtype,
            )

        # Llama-like families.
        n_heads = hf["num_attention_heads"]
        d_head = hf.get("head_dim") or hf["hidden_size"] // n_heads
        rope = hf.get("rope_parameters") or {}
        rope_theta = hf.get("rope_theta") or rope.get("rope_theta") or 10000.0
        scaling = hf.get("rope_scaling") or (rope if rope.get("rope_type", "default") != "default" else None)
        if scaling is not None:
            kind = scaling.get("rope_type") or scaling.get("type") or "default"
            scaling = None if kind == "default" else {**scaling, "rope_type": kind}

        sliding = None
        if mt == "mistral":
            sliding = hf.get("sliding_window")
        elif mt in ("qwen2", "qwen3") and hf.get("use_sliding_window"):
            # Qwen applies the window only to some layers (max_window_layers / layer_types).
            raise NotImplementedError("Qwen sliding-window attention is not supported yet")

        return cls(
            model_type=mt,
            n_layers=hf["num_hidden_layers"],
            d_model=hf["hidden_size"],
            n_heads=n_heads,
            n_kv_heads=hf.get("num_key_value_heads") or n_heads,
            d_head=d_head,
            d_mlp=hf["intermediate_size"],
            d_vocab=hf["vocab_size"],
            n_ctx=hf.get("max_position_embeddings", 4096),
            norm="rmsnorm",
            norm_eps=hf.get("rms_norm_eps", 1e-6),
            act=hf.get("hidden_act", "silu"),
            gated_mlp=True,
            positional="rope",
            rope_theta=float(rope_theta),
            rope_scaling=scaling,
            qkv_bias=True if mt == "qwen2" else bool(hf.get("attention_bias", False)),
            o_bias=bool(hf.get("attention_bias", False)) if mt == "llama" else False,
            mlp_bias=bool(hf.get("mlp_bias", False)),
            qk_norm=mt == "qwen3",
            tie_embeddings=bool(hf.get("tie_word_embeddings", False)),
            sliding_window=sliding,
            bos_token_id=hf.get("bos_token_id"),
            eos_token_id=hf.get("eos_token_id"),
            dtype=dtype,
        )
