"""Writing activations: steering specs and the steer() context manager.

    spec = SteeringSpec(layers={10: LayerSteeringSpec(operations=[AddSpec(vector=v, scale=4.0)])})
    with steer(model, spec):
        ...

Each LayerSteeringSpec targets one point at one layer (default ``resid_post``). Operations run
in order. Positions are absolute token positions, and stay correct while decoding with a KV cache.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Callable, Iterator, Sequence, Union

import torch

from .hooks import HookContext
from .model import Transformer
from .points import Address

Positions = Union[None, int, Sequence[int], slice]

# Points whose dim 1 is not the token position.
_PATTERN_POINTS = ("attn_scores", "attn_probs")


def _pos_index(x: torch.Tensor, positions: Positions, offset: int) -> torch.Tensor | None:
    """Boolean mask over dim 1 (local positions) selecting the requested absolute positions."""
    if positions is None:
        return None
    n = x.shape[1]
    absolute = torch.arange(offset, offset + n, device=x.device)
    if isinstance(positions, slice):
        start, stop, step = positions.start or 0, positions.stop, positions.step or 1
        sel = absolute >= start
        if stop is not None:
            sel &= absolute < stop
        return sel & ((absolute - start) % step == 0)
    if isinstance(positions, int):
        positions = [positions]
    want = torch.tensor(list(positions), device=x.device)
    if (want < 0).any():
        raise ValueError("negative positions are ambiguous during generation; use absolute positions")
    return (absolute[:, None] == want[None, :]).any(-1)


def _where(x: torch.Tensor, new: torch.Tensor, sel: torch.Tensor | None) -> torch.Tensor:
    if sel is None:
        return new
    shape = [1, x.shape[1]] + [1] * (x.dim() - 2)
    return torch.where(sel.view(shape), new, x)


def _unit(direction: torch.Tensor, like: torch.Tensor) -> torch.Tensor:
    d = direction.to(device=like.device, dtype=torch.float32)
    return d / d.norm(dim=-1, keepdim=True).clamp_min(1e-12)


@dataclass
class AddSpec:
    """x += scale * vector (vector broadcasts against the point's trailing dims)."""
    vector: torch.Tensor
    scale: float = 1.0
    positions: Positions = None

    def apply(self, x, ctx):
        new = x + self.scale * self.vector.to(device=x.device, dtype=x.dtype)
        return _where(x, new, _pos_index(x, self.positions, ctx.pos_offset))


@dataclass
class AblateSpec:
    """Remove the component of x along a direction: x -= (x . d) d, d normalized."""
    direction: torch.Tensor
    positions: Positions = None

    def apply(self, x, ctx):
        d = _unit(self.direction, x)
        xf = x.float()
        new = (xf - (xf * d).sum(-1, keepdim=True) * d).to(x.dtype)
        return _where(x, new, _pos_index(x, self.positions, ctx.pos_offset))


@dataclass
class ClampSpec:
    """Set the projection of x onto a direction to a fixed value."""
    direction: torch.Tensor
    value: float
    positions: Positions = None

    def apply(self, x, ctx):
        d = _unit(self.direction, x)
        xf = x.float()
        new = (xf + (self.value - (xf * d).sum(-1, keepdim=True)) * d).to(x.dtype)
        return _where(x, new, _pos_index(x, self.positions, ctx.pos_offset))


@dataclass
class ScaleSpec:
    """x *= factor."""
    factor: float
    positions: Positions = None

    def apply(self, x, ctx):
        return _where(x, x * self.factor, _pos_index(x, self.positions, ctx.pos_offset))


@dataclass
class ZeroSpec:
    """Zero the activation, or only some heads (for per-head points like z, q, k, v, attn_probs)."""
    heads: Sequence[int] | None = None
    positions: Positions = None

    def apply(self, x, ctx):
        if self.heads is None:
            new = torch.zeros_like(x)
        else:
            new = x.clone()
            head_dim = 1 if ctx.address.point in _PATTERN_POINTS else 2
            new.index_fill_(head_dim, torch.tensor(list(self.heads), device=x.device), 0)
        return _where(x, new, _pos_index(x, self.positions, ctx.pos_offset))


@dataclass
class ReplaceSpec:
    """Replace x with a given tensor (e.g. an activation captured from another prompt)."""
    value: torch.Tensor
    positions: Positions = None

    def apply(self, x, ctx):
        v = self.value.to(device=x.device, dtype=x.dtype).expand_as(x)
        return _where(x, v, _pos_index(x, self.positions, ctx.pos_offset))


@dataclass
class FnSpec:
    """Arbitrary function fn(x, ctx) -> x."""
    fn: Callable[[torch.Tensor, HookContext], torch.Tensor]

    def apply(self, x, ctx):
        return self.fn(x, ctx)


Operation = Union[AddSpec, AblateSpec, ClampSpec, ScaleSpec, ZeroSpec, ReplaceSpec, FnSpec]


@dataclass
class LayerSteeringSpec:
    operations: list[Operation]
    point: str = "resid_post"


@dataclass
class SteeringSpec:
    layers: dict[int, Union[LayerSteeringSpec, list[LayerSteeringSpec]]] = field(default_factory=dict)
    # Global points (e.g. "embed"), keyed by point name.
    globals: dict[str, list[Operation]] = field(default_factory=dict)

    def hook_items(self, n_layers: int) -> list[tuple[Address, Callable]]:
        items = []
        for layer, specs in self.layers.items():
            if layer < 0:
                layer += n_layers
            for ls in specs if isinstance(specs, list) else [specs]:
                items.append((Address(ls.point, layer), _compose(ls.operations)))
        for point, ops in self.globals.items():
            items.append((Address(point), _compose(ops)))
        return items


def _compose(ops: list[Operation]):
    def fn(x, ctx):
        for op in ops:
            if op.__dict__.get("positions") is not None and ctx.address.point in _PATTERN_POINTS:
                raise ValueError(f"positions are not supported on {ctx.address.point}")
            x = op.apply(x, ctx)
        return x

    return fn


@contextmanager
def steer(model: Transformer, spec: SteeringSpec) -> Iterator[None]:
    """Apply a SteeringSpec for the duration of the block (forward passes and generation)."""
    with model.hooks(spec.hook_items(model.n_layers)):
        yield
