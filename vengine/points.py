"""Standardized hook points and addresses.

A *point* is a named place in the forward pass (e.g. ``resid_post``). An *address* is a point
plus a layer index (``resid_post.10``) for per-layer points, or just the point name for global
points (``embed``, ``final_norm``, ``logits``). The same address means the same thing on every
supported architecture.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PointInfo:
    name: str
    layered: bool
    shape: str
    description: str
    # Config feature the point needs, if any: "learned_pos", "rope", "qk_norm", "gated_mlp".
    requires: str | None = None


_POINT_LIST = [
    PointInfo("embed", False, "[batch, pos, d_model]", "Token embeddings."),
    PointInfo("pos_embed", False, "[batch, pos, d_model]", "Learned positional embeddings.", "learned_pos"),
    PointInfo("resid_pre", True, "[batch, pos, d_model]", "Residual stream entering the layer."),
    PointInfo("attn_in", True, "[batch, pos, d_model]", "Residual after the pre-attention norm (input to Q/K/V)."),
    PointInfo("q", True, "[batch, pos, n_heads, d_head]", "Query projection, before qk-norm and rotary."),
    PointInfo("k", True, "[batch, pos, n_kv_heads, d_head]", "Key projection, before qk-norm and rotary."),
    PointInfo("v", True, "[batch, pos, n_kv_heads, d_head]", "Value projection."),
    PointInfo("q_normed", True, "[batch, pos, n_heads, d_head]", "Queries after per-head RMSNorm.", "qk_norm"),
    PointInfo("k_normed", True, "[batch, pos, n_kv_heads, d_head]", "Keys after per-head RMSNorm.", "qk_norm"),
    PointInfo("q_rot", True, "[batch, pos, n_heads, d_head]", "Queries after rotary embedding.", "rope"),
    PointInfo("k_rot", True, "[batch, pos, n_kv_heads, d_head]", "Keys after rotary embedding.", "rope"),
    PointInfo("attn_scores", True, "[batch, n_heads, q_pos, k_pos]", "Scaled pre-softmax scores (masked = -inf)."),
    PointInfo("attn_probs", True, "[batch, n_heads, q_pos, k_pos]", "Attention pattern (post-softmax)."),
    PointInfo("z", True, "[batch, pos, n_heads, d_head]", "Per-head attention output, before the output projection."),
    PointInfo("attn_out", True, "[batch, pos, d_model]", "Attention sublayer output (after o_proj)."),
    PointInfo("resid_mid", True, "[batch, pos, d_model]", "Residual after adding attention output."),
    PointInfo("mlp_in", True, "[batch, pos, d_model]", "Residual after the pre-MLP norm."),
    PointInfo("mlp_pre", True, "[batch, pos, d_mlp]", "Pre-activation: gate proj (gated MLP) or up proj (plain MLP)."),
    PointInfo("mlp_pre_linear", True, "[batch, pos, d_mlp]", "Linear (up) branch of a gated MLP.", "gated_mlp"),
    PointInfo("mlp_act", True, "[batch, pos, d_mlp]", "Activation function output act(mlp_pre)."),
    PointInfo("mlp_post", True, "[batch, pos, d_mlp]", "Input to the down projection (act * up for gated MLPs)."),
    PointInfo("mlp_out", True, "[batch, pos, d_model]", "MLP sublayer output."),
    PointInfo("resid_post", True, "[batch, pos, d_model]", "Residual stream leaving the layer."),
    PointInfo("final_norm", False, "[batch, pos, d_model]", "Residual after the final norm (input to unembed)."),
    PointInfo("logits", False, "[batch, pos, d_vocab]", "Output logits."),
]

POINTS: dict[str, PointInfo] = {p.name: p for p in _POINT_LIST}


@dataclass(frozen=True, order=True)
class Address:
    point: str
    layer: int | None = None

    def __post_init__(self) -> None:
        info = POINTS.get(self.point)
        if info is None:
            raise ValueError(f"unknown point {self.point!r}; known points: {', '.join(POINTS)}")
        if info.layered and self.layer is None:
            raise ValueError(f"{self.point!r} is per-layer: use '{self.point}.N' or '{self.point}.*'")
        if not info.layered and self.layer is not None:
            raise ValueError(f"{self.point!r} is a global point and takes no layer")

    @classmethod
    def parse(cls, value: "str | Address") -> "Address":
        if isinstance(value, Address):
            return value
        if not isinstance(value, str):
            raise TypeError(f"expected str or Address, got {type(value).__name__}")
        if "." in value:
            point, layer = value.rsplit(".", 1)
            if not layer.lstrip("-").isdigit():
                raise ValueError(f"bad layer in address {value!r}")
            return cls(point, int(layer))
        return cls(value)

    @property
    def info(self) -> PointInfo:
        return POINTS[self.point]

    def __str__(self) -> str:
        return self.point if self.layer is None else f"{self.point}.{self.layer}"


AddressLike = "str | Address"
