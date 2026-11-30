"""Reading activations: capture() and run_with_cache()."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Iterable, Iterator

import torch

from .model import Transformer
from .points import Address


class ActivationCache(Mapping):
    """Captured activations, indexed by Address or address string (``cache["resid_post.3"]``)."""

    def __init__(self, acts: dict[Address, torch.Tensor]):
        self._acts = acts

    def __getitem__(self, key: "str | Address") -> torch.Tensor:
        return self._acts[Address.parse(key)]

    def __iter__(self) -> Iterator[Address]:
        return iter(self._acts)

    def __len__(self) -> int:
        return len(self._acts)

    def __repr__(self) -> str:
        items = ", ".join(f"{a}: {tuple(t.shape)}" for a, t in self._acts.items())
        return f"ActivationCache({items})"

    def stack(self, point: str) -> torch.Tensor:
        """Stack one per-layer point over its captured layers, in layer order: [n_layers, ...]."""
        addrs = sorted(a for a in self._acts if a.point == point)
        if not addrs:
            raise KeyError(f"no {point!r} activations in cache")
        return torch.stack([self._acts[a].to(self._acts[addrs[0]].device) for a in addrs])

    def to(self, device) -> "ActivationCache":
        return ActivationCache({a: t.to(device) for a, t in self._acts.items()})


def _needs_full_pass(addrs: list[Address]) -> bool:
    return any(a.point in ("final_norm", "logits") for a in addrs)


def run_with_cache(
    model: Transformer,
    tokens: torch.Tensor,
    points: "str | Address | Iterable[str | Address]",
    attention_mask: torch.Tensor | None = None,
    to_cpu: bool = False,
) -> tuple[torch.Tensor, ActivationCache]:
    """Full forward pass. Returns (logits, cache)."""
    addrs = model.expand(points)
    acts: dict[Address, torch.Tensor] = {}

    def save(x: torch.Tensor, ctx) -> None:
        acts[ctx.address] = x.detach().cpu() if to_cpu else x.detach().clone()

    with torch.inference_mode(), model.hooks([(a, save) for a in addrs]):
        logits = model(tokens, attention_mask=attention_mask)
    return logits, ActivationCache({a: acts[a] for a in addrs})


def capture(
    model: Transformer,
    tokens: torch.Tensor,
    points: "str | Address | Iterable[str | Address]",
    attention_mask: torch.Tensor | None = None,
    to_cpu: bool = False,
) -> ActivationCache:
    """Capture activations at the given points. Stops the forward pass after the deepest
    requested layer, unless a global output point (final_norm / logits) is requested."""
    addrs = model.expand(points)
    acts: dict[Address, torch.Tensor] = {}

    def save(x: torch.Tensor, ctx) -> None:
        acts[ctx.address] = x.detach().cpu() if to_cpu else x.detach().clone()

    stop = None
    if not _needs_full_pass(addrs):
        stop = max((a.layer for a in addrs if a.layer is not None), default=-1) + 1

    with torch.inference_mode(), model.hooks([(a, save) for a in addrs]):
        model(tokens, attention_mask=attention_mask, stop_at_layer=stop)
    return ActivationCache({a: acts[a] for a in addrs})
