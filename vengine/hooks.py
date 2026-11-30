"""HookPoint: an identity module that runs registered functions on the tensor passing through."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import torch
from torch import nn

from .points import Address


@dataclass
class HookContext:
    """What a hook function learns about the call besides the tensor."""

    address: Address
    # Absolute position of index 0 along the pos dim (non-zero while decoding with a KV cache).
    pos_offset: int = 0


# A hook fn takes (tensor, ctx) and returns a replacement tensor or None (leave unchanged).
HookFn = Callable[[torch.Tensor, HookContext], "torch.Tensor | None"]


class HookHandle:
    def __init__(self, point: "HookPoint", fn: HookFn):
        self._point, self._fn = point, fn

    def remove(self) -> None:
        try:
            self._point.fns.remove(self._fn)
        except ValueError:
            pass


class HookPoint(nn.Module):
    def __init__(self, address: Address):
        super().__init__()
        self.address = address
        self.fns: list[HookFn] = []
        self.pos_offset = 0  # set by the model on each forward

    @property
    def active(self) -> bool:
        return bool(self.fns)

    def add(self, fn: HookFn) -> HookHandle:
        self.fns.append(fn)
        return HookHandle(self, fn)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        if not self.fns:
            return x
        ctx = HookContext(self.address, self.pos_offset)
        for fn in list(self.fns):
            out = fn(x, ctx)
            if out is not None:
                if out.shape != x.shape:
                    raise ValueError(f"hook at {self.address} changed shape {tuple(x.shape)} -> {tuple(out.shape)}")
                x = out
        return x

    def extra_repr(self) -> str:
        return str(self.address)
