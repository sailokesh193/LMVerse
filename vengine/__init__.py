"""vengine: a from-scratch interpretability engine with standardized hook points."""

from .capture import ActivationCache, capture, run_with_cache
from .config import ModelConfig
from .generate import Completion, Step, generate, generate_stream, sample
from .hooks import HookContext, HookPoint
from .lens import lens_table, logit_lens, top_tokens
from .loading import load_model
from .model import KVCache, Transformer
from .points import POINTS, Address
from .steering import (
    AblateSpec,
    AddSpec,
    ClampSpec,
    FnSpec,
    LayerSteeringSpec,
    ReplaceSpec,
    ScaleSpec,
    SteeringSpec,
    ZeroSpec,
    steer,
)

__all__ = [
    "Address", "POINTS", "ModelConfig", "Transformer", "KVCache", "HookPoint", "HookContext",
    "load_model", "capture", "run_with_cache", "ActivationCache",
    "generate", "generate_stream", "sample", "Step", "Completion",
    "logit_lens", "top_tokens", "lens_table",
    "SteeringSpec", "LayerSteeringSpec", "AddSpec", "AblateSpec", "ClampSpec", "ScaleSpec",
    "ZeroSpec", "ReplaceSpec", "FnSpec", "steer",
]
