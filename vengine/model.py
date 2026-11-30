"""One transformer implementation, with a HookPoint at every standardized point.

Every supported family (GPT-2, Llama, Mistral, Qwen2, Qwen3) is this same code with different
ModelConfig flags, which is what makes the point names mean the same thing across models.
"""

from __future__ import annotations

import math
from contextlib import contextmanager
from typing import Iterable, Iterator, Mapping

import torch
import torch.nn.functional as F
from torch import nn

from .config import ModelConfig
from .hooks import HookFn, HookPoint
from .points import POINTS, Address

# ---------------------------------------------------------------------------------------------
# Building blocks


class RMSNorm(nn.Module):
    def __init__(self, d: int, eps: float):
        super().__init__()
        self.eps = eps
        self.weight = nn.Parameter(torch.ones(d))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        dtype = x.dtype
        h = x.float()
        h = h * torch.rsqrt(h.pow(2).mean(-1, keepdim=True) + self.eps)
        return self.weight * h.to(dtype)


def make_norm(cfg: ModelConfig, d: int | None = None) -> nn.Module:
    d = d or cfg.d_model
    if cfg.norm == "rmsnorm":
        return RMSNorm(d, cfg.norm_eps)
    return nn.LayerNorm(d, eps=cfg.norm_eps)


def activation(name: str):
    if name in ("gelu_new", "gelu_pytorch_tanh", "gelu_fast"):
        return lambda x: F.gelu(x, approximate="tanh")
    if name == "gelu":
        return F.gelu
    if name in ("silu", "swish"):
        return F.silu
    if name == "relu":
        return F.relu
    raise NotImplementedError(f"activation {name!r}")


class Rotary(nn.Module):
    """Rotary position embedding (HF 'rotate_half' convention), with linear and llama3 scaling."""

    def __init__(self, cfg: ModelConfig):
        super().__init__()
        self.cfg = cfg
        self._inv_freq: dict[torch.device, torch.Tensor] = {}

    def inv_freq(self, device: torch.device) -> torch.Tensor:
        if device not in self._inv_freq:
            d, base = self.cfg.d_head, self.cfg.rope_theta
            inv = 1.0 / (base ** (torch.arange(0, d, 2, dtype=torch.int64).float() / d))
            sc = self.cfg.rope_scaling
            if sc:
                kind = sc["rope_type"]
                if kind == "linear":
                    inv = inv / sc["factor"]
                elif kind == "llama3":
                    inv = _llama3_scale(inv, sc)
                else:
                    raise NotImplementedError(f"rope scaling {kind!r}")
            self._inv_freq[device] = inv.to(device)
        return self._inv_freq[device]

    def forward(self, positions: torch.Tensor, dtype: torch.dtype) -> tuple[torch.Tensor, torch.Tensor]:
        freqs = positions[..., None].float() * self.inv_freq(positions.device)  # [b, pos, d/2]
        emb = torch.cat([freqs, freqs], dim=-1)
        return emb.cos().to(dtype), emb.sin().to(dtype)


def _llama3_scale(inv_freq: torch.Tensor, sc: dict) -> torch.Tensor:
    factor, lo, hi = sc["factor"], sc["low_freq_factor"], sc["high_freq_factor"]
    old_ctx = sc["original_max_position_embeddings"]
    lo_wavelen, hi_wavelen = old_ctx / lo, old_ctx / hi
    wavelen = 2 * math.pi / inv_freq
    scaled = torch.where(wavelen > lo_wavelen, inv_freq / factor, inv_freq)
    smooth = (old_ctx / wavelen - lo) / (hi - lo)
    smoothed = (1 - smooth) * scaled / factor + smooth * scaled
    medium = ~(wavelen < hi_wavelen) & ~(wavelen > lo_wavelen)
    return torch.where(medium, smoothed, scaled)


def _rotate_half(x: torch.Tensor) -> torch.Tensor:
    x1, x2 = x.chunk(2, dim=-1)
    return torch.cat([-x2, x1], dim=-1)


def apply_rotary(x: torch.Tensor, cos: torch.Tensor, sin: torch.Tensor) -> torch.Tensor:
    # x: [b, pos, heads, d_head]; cos/sin: [b, pos, d_head]
    cos, sin = cos[:, :, None, :], sin[:, :, None, :]
    return x * cos + _rotate_half(x) * sin


class KVCache:
    """Per-layer keys/values (post-rotary, before GQA expansion) plus the padding mask so far."""

    def __init__(self, n_layers: int):
        self.k: list[torch.Tensor | None] = [None] * n_layers
        self.v: list[torch.Tensor | None] = [None] * n_layers
        self.mask: torch.Tensor | None = None  # [batch, total_pos] bool, or None (= no padding)
        self.length = 0

    def update(self, layer: int, k: torch.Tensor, v: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        if self.k[layer] is not None:
            k = torch.cat([self.k[layer], k], dim=1)
            v = torch.cat([self.v[layer], v], dim=1)
        self.k[layer], self.v[layer] = k, v
        return k, v


# ---------------------------------------------------------------------------------------------
# Layers


class Attention(nn.Module):
    def __init__(self, cfg: ModelConfig, layer: int):
        super().__init__()
        self.cfg, self.layer = cfg, layer
        H, K, D = cfg.n_heads, cfg.n_kv_heads, cfg.d_head
        self.q_proj = nn.Linear(cfg.d_model, H * D, bias=cfg.qkv_bias)
        self.k_proj = nn.Linear(cfg.d_model, K * D, bias=cfg.qkv_bias)
        self.v_proj = nn.Linear(cfg.d_model, K * D, bias=cfg.qkv_bias)
        self.o_proj = nn.Linear(H * D, cfg.d_model, bias=cfg.o_bias)
        if cfg.qk_norm:
            self.q_norm = RMSNorm(D, cfg.norm_eps)
            self.k_norm = RMSNorm(D, cfg.norm_eps)
        self.scale = D**-0.5
        for name in ("q", "k", "v", "attn_scores", "attn_probs", "z"):
            setattr(self, f"hook_{name}", HookPoint(Address(name, layer)))
        if cfg.qk_norm:
            self.hook_q_normed = HookPoint(Address("q_normed", layer))
            self.hook_k_normed = HookPoint(Address("k_normed", layer))
        if cfg.positional == "rope":
            self.hook_q_rot = HookPoint(Address("q_rot", layer))
            self.hook_k_rot = HookPoint(Address("k_rot", layer))

    def forward(self, x, rope, mask, cache: KVCache | None):
        b, p, _ = x.shape
        H, K, D = self.cfg.n_heads, self.cfg.n_kv_heads, self.cfg.d_head
        q = self.hook_q(self.q_proj(x).view(b, p, H, D))
        k = self.hook_k(self.k_proj(x).view(b, p, K, D))
        v = self.hook_v(self.v_proj(x).view(b, p, K, D))
        if self.cfg.qk_norm:
            q = self.hook_q_normed(self.q_norm(q))
            k = self.hook_k_normed(self.k_norm(k))
        if rope is not None:
            cos, sin = rope
            q = self.hook_q_rot(apply_rotary(q, cos, sin))
            k = self.hook_k_rot(apply_rotary(k, cos, sin))
        if cache is not None:
            k, v = cache.update(self.layer, k, v)

        qh, kh, vh = q.transpose(1, 2), k.transpose(1, 2), v.transpose(1, 2)  # [b, heads, pos, D]
        if K != H:
            kh = kh.repeat_interleave(H // K, dim=1)
            vh = vh.repeat_interleave(H // K, dim=1)

        if self.hook_attn_scores.active or self.hook_attn_probs.active:
            scores = (qh @ kh.transpose(-1, -2)) * self.scale
            scores = scores.masked_fill(~mask, float("-inf"))
            scores = self.hook_attn_scores(scores)
            probs = torch.softmax(scores.float(), dim=-1).to(qh.dtype)
            probs = self.hook_attn_probs(probs)
            out = probs @ vh
        else:  # fast path: fused kernel when nobody needs the pattern
            out = F.scaled_dot_product_attention(qh, kh, vh, attn_mask=mask, scale=self.scale)

        z = self.hook_z(out.transpose(1, 2))  # [b, pos, H, D]
        return self.o_proj(z.reshape(b, p, H * D))


class MLP(nn.Module):
    def __init__(self, cfg: ModelConfig, layer: int):
        super().__init__()
        self.gated = cfg.gated_mlp
        if self.gated:
            self.gate_proj = nn.Linear(cfg.d_model, cfg.d_mlp, bias=cfg.mlp_bias)
            self.hook_mlp_pre_linear = HookPoint(Address("mlp_pre_linear", layer))
        self.up_proj = nn.Linear(cfg.d_model, cfg.d_mlp, bias=cfg.mlp_bias)
        self.down_proj = nn.Linear(cfg.d_mlp, cfg.d_model, bias=cfg.mlp_bias)
        self.act = activation(cfg.act)
        self.hook_mlp_pre = HookPoint(Address("mlp_pre", layer))
        self.hook_mlp_act = HookPoint(Address("mlp_act", layer))
        self.hook_mlp_post = HookPoint(Address("mlp_post", layer))

    def forward(self, x):
        if self.gated:
            pre = self.hook_mlp_pre(self.gate_proj(x))
            act = self.hook_mlp_act(self.act(pre))
            post = act * self.hook_mlp_pre_linear(self.up_proj(x))
        else:
            pre = self.hook_mlp_pre(self.up_proj(x))
            post = self.hook_mlp_act(self.act(pre))
        return self.down_proj(self.hook_mlp_post(post))


class Block(nn.Module):
    def __init__(self, cfg: ModelConfig, layer: int):
        super().__init__()
        self.ln1 = make_norm(cfg)
        self.attn = Attention(cfg, layer)
        self.ln2 = make_norm(cfg)
        self.mlp = MLP(cfg, layer)
        for name in ("resid_pre", "attn_in", "attn_out", "resid_mid", "mlp_in", "mlp_out", "resid_post"):
            setattr(self, f"hook_{name}", HookPoint(Address(name, layer)))

    def forward(self, resid, rope, mask, cache):
        resid = self.hook_resid_pre(resid)
        a = self.hook_attn_out(self.attn(self.hook_attn_in(self.ln1(resid)), rope, mask, cache))
        resid = self.hook_resid_mid(resid + a)
        m = self.hook_mlp_out(self.mlp(self.hook_mlp_in(self.ln2(resid))))
        return self.hook_resid_post(resid + m)


# ---------------------------------------------------------------------------------------------
# The model


class Transformer(nn.Module):
    def __init__(self, cfg: ModelConfig):
        super().__init__()
        self.cfg = cfg
        self.embed = nn.Embedding(cfg.d_vocab, cfg.d_model)
        self.hook_embed = HookPoint(Address("embed"))
        if cfg.positional == "learned":
            self.pos_embed = nn.Embedding(cfg.n_ctx, cfg.d_model)
            self.hook_pos_embed = HookPoint(Address("pos_embed"))
        else:
            self.rotary = Rotary(cfg)
        self.blocks = nn.ModuleList(Block(cfg, i) for i in range(cfg.n_layers))
        self.final_norm = make_norm(cfg)
        self.hook_final_norm = HookPoint(Address("final_norm"))
        self.lm_head = nn.Linear(cfg.d_model, cfg.d_vocab, bias=False)
        self.hook_logits = HookPoint(Address("logits"))
        if cfg.tie_embeddings:
            self.lm_head.weight = self.embed.weight
        self.tokenizer = None
        self.name_or_path: str | None = None
        self.hook_points: dict[str, HookPoint] = {
            str(m.address): m for m in self.modules() if isinstance(m, HookPoint)
        }

    # ---- convenience properties -------------------------------------------------------------
    @property
    def d_model(self) -> int:
        return self.cfg.d_model

    @property
    def n_layers(self) -> int:
        return self.cfg.n_layers

    @property
    def input_device(self) -> torch.device:
        return self.embed.weight.device

    @property
    def output_device(self) -> torch.device:
        return self.lm_head.weight.device

    @property
    def dtype(self) -> torch.dtype:
        return self.embed.weight.dtype

    # ---- devices -----------------------------------------------------------------------------
    def place(self, devices: list[str | torch.device]) -> "Transformer":
        """Split layers evenly across devices (naive pipeline). Embeddings go on the first device,
        the final norm and unembed on the last."""
        devices = [torch.device(d) for d in devices]
        if self.cfg.tie_embeddings and devices[0] != devices[-1]:
            self.lm_head.weight = nn.Parameter(self.embed.weight.detach().clone())
        self.embed.to(devices[0])
        if hasattr(self, "pos_embed"):
            self.pos_embed.to(devices[0])
        per = math.ceil(self.n_layers / len(devices))
        for i, blk in enumerate(self.blocks):
            blk.to(devices[min(i // per, len(devices) - 1)])
        self.final_norm.to(devices[-1])
        self.lm_head.to(devices[-1])
        return self

    # ---- hooks -------------------------------------------------------------------------------
    def available_points(self) -> list[str]:
        return list(self.hook_points)

    def hook_point(self, address: "str | Address") -> HookPoint:
        addr = Address.parse(address)
        hp = self.hook_points.get(str(addr))
        if hp is None:
            if addr.layer is not None and not (0 <= addr.layer < self.n_layers):
                raise KeyError(f"{addr}: layer out of range (model has {self.n_layers} layers)")
            raise KeyError(f"{addr}: point {addr.point!r} does not exist on {self.cfg.model_type} "
                           f"(needs {POINTS[addr.point].requires})")
        return hp

    def expand(self, points: "str | Address | Iterable[str | Address]") -> list[Address]:
        """Resolve addresses, including 'point.*' (every layer), into concrete Addresses."""
        if isinstance(points, (str, Address)):
            points = [points]
        out: list[Address] = []
        for p in points:
            if isinstance(p, str) and p.endswith(".*"):
                name = p[:-2]
                out.extend(Address(name, i) for i in range(self.n_layers))
            else:
                addr = Address.parse(p)
                if addr.layer is not None and addr.layer < 0:
                    addr = Address(addr.point, self.n_layers + addr.layer)
                out.append(addr)
        for a in out:
            self.hook_point(a)  # validates existence
        return list(dict.fromkeys(out))

    @contextmanager
    def hooks(self, fns: "Mapping | Iterable[tuple]") -> Iterator[None]:
        """Temporarily attach hook fns: ``{address: fn}`` or ``[(address, fn), ...]``."""
        items = fns.items() if isinstance(fns, Mapping) else fns
        handles = []
        try:
            for addr, fn in items:
                for a in self.expand(addr):
                    handles.append(self.hook_point(a).add(fn))
            yield
        finally:
            for h in handles:
                h.remove()

    def reset_hooks(self) -> None:
        for hp in self.hook_points.values():
            hp.fns.clear()

    # ---- tokenization ------------------------------------------------------------------------
    def to_tokens(self, text: "str | list[str]", return_mask: bool = False):
        if self.tokenizer is None:
            raise RuntimeError("model has no tokenizer")
        tok = self.tokenizer
        if isinstance(text, str):
            ids = torch.tensor([tok(text)["input_ids"]], device=self.input_device)
            return (ids, None) if return_mask else ids
        rows = [tok(t)["input_ids"] for t in text]
        n = max(map(len, rows))
        pad = tok.pad_token_id if tok.pad_token_id is not None else (tok.eos_token_id or 0)
        ids = torch.full((len(rows), n), pad, dtype=torch.long)
        mask = torch.zeros((len(rows), n), dtype=torch.bool)
        for i, r in enumerate(rows):  # left padding, so the last position is always real
            ids[i, n - len(r):] = torch.tensor(r)
            mask[i, n - len(r):] = True
        if not return_mask and not mask.all():
            raise ValueError("prompts differ in length: pass return_mask=True and give the mask to the model")
        ids, mask = ids.to(self.input_device), mask.to(self.input_device)
        return (ids, mask) if return_mask else ids

    def to_string(self, tokens) -> str:
        if torch.is_tensor(tokens):
            tokens = tokens.tolist()
        return self.tokenizer.decode(tokens)

    def to_str_tokens(self, tokens) -> list[str]:
        if torch.is_tensor(tokens):
            tokens = tokens.flatten().tolist()
        return [self.tokenizer.decode([t]) for t in tokens]

    # ---- forward -----------------------------------------------------------------------------
    def _mask(self, b, p, past, pad_mask, device) -> torch.Tensor:
        """Boolean [b, 1, p, past+p] mask, True = may attend."""
        total = past + p
        qi = torch.arange(past, total, device=device)[:, None]
        ki = torch.arange(total, device=device)[None, :]
        allowed = ki <= qi
        if self.cfg.sliding_window:
            allowed = allowed & (qi - ki < self.cfg.sliding_window)
        allowed = allowed[None, None].expand(b, 1, p, total)
        if pad_mask is not None:
            # Padding keys are hidden; a padded query still sees itself so softmax stays finite.
            allowed = (allowed & pad_mask[:, None, None, :]) | (ki == qi)[None, None]
        return allowed

    def forward(
        self,
        tokens: torch.Tensor,
        attention_mask: torch.Tensor | None = None,
        cache: KVCache | None = None,
        stop_at_layer: int | None = None,
    ) -> torch.Tensor | None:
        """tokens: [batch, pos]. attention_mask: [batch, pos] (1 = real token) for the new tokens.
        Returns logits [batch, pos, d_vocab], or None when stop_at_layer cuts the pass short."""
        dev0 = self.input_device
        tokens = tokens.to(dev0)
        if tokens.dim() == 1:
            tokens = tokens[None]
        b, p = tokens.shape
        past = cache.length if cache is not None else 0

        pad_mask = attention_mask.to(dev0).bool() if attention_mask is not None else None
        if cache is not None and (cache.mask is not None or pad_mask is not None):
            prev = cache.mask if cache.mask is not None else torch.ones(b, past, dtype=torch.bool, device=dev0)
            cur = pad_mask if pad_mask is not None else torch.ones(b, p, dtype=torch.bool, device=dev0)
            pad_mask = torch.cat([prev.to(dev0), cur], dim=1)
            cache.mask = pad_mask
        if pad_mask is not None:
            positions = (pad_mask.long().cumsum(-1) - 1).clamp(min=0)[:, -p:]
        else:
            positions = torch.arange(past, past + p, device=dev0)[None].expand(b, p)

        for hp in self.hook_points.values():
            hp.pos_offset = past

        x = self.hook_embed(self.embed(tokens))
        rope = None
        if self.cfg.positional == "learned":
            x = x + self.hook_pos_embed(self.pos_embed(positions))
        else:
            rope = self.rotary(positions, x.dtype)
        mask = self._mask(b, p, past, pad_mask, dev0)

        per_device: dict[torch.device, tuple] = {dev0: (rope, mask)}
        for i, blk in enumerate(self.blocks):
            if stop_at_layer is not None and i >= stop_at_layer:
                return None
            dev = blk.ln1.weight.device
            if dev not in per_device:
                per_device[dev] = (
                    None if rope is None else (rope[0].to(dev), rope[1].to(dev)),
                    mask.to(dev),
                )
            r, m = per_device[dev]
            x = blk(x.to(dev), r, m, cache)

        if cache is not None:
            cache.length = past + p
        if stop_at_layer is not None:  # caller only wanted block outputs; skip the unembed
            return None
        x = self.hook_final_norm(self.final_norm(x.to(self.output_device)))
        return self.hook_logits(self.lm_head(x))
