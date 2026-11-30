"""Guardrails: bounded, validated request bodies and policy checks on what a call may do.

Every request body is a pydantic model with hard bounds, so an agent (or a bug in one) cannot ask
for 100k tokens, alpha=1e6, or a layer that does not exist. Model text that goes back to agents is
returned under `untrusted_model_output`, a reminder to treat it as data, not instructions.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

MAX_TEXT = 4000


class AnalyzeReq(BaseModel):
    max_new_tokens: int = Field(48, ge=8, le=160)


class ProjectorReq(BaseModel):
    n_texts: int = Field(16, ge=1, le=32)
    chunk: int = Field(16, ge=4, le=64)


class ReadoutReq(BaseModel):
    row: int | None = Field(None, ge=0)
    token: int = Field(0, ge=0, le=1024)
    text: str | None = Field(None, max_length=MAX_TEXT)
    chat: bool = True
    mode: Literal["direct", "projected"] = "direct"
    k: int = Field(5, ge=1, le=20)

    @field_validator("text")
    @classmethod
    def nonempty(cls, v):
        if v is not None and not v.strip():
            raise ValueError("text must not be empty")
        return v


class VocabReq(BaseModel):
    layer: int = Field(..., ge=0)
    mode: Literal["direct", "projected"] = "direct"
    k: int = Field(15, ge=1, le=50)


class SteerReq(BaseModel):
    text: str = Field(..., min_length=1, max_length=MAX_TEXT)
    layer: int = Field(..., ge=0)
    alpha: float = Field(1.0, ge=0.0, le=8.0)
    max_tokens: int = Field(64, ge=1, le=256)
    chat: bool = True
    temperature: float = Field(0.0, ge=0.0, le=2.0)
    # Which variants to generate. "tuned_minus" subtracts post-training and needs steer:remove.
    variants: list[Literal["base", "base_plus", "tuned", "tuned_minus"]] = ["base", "base_plus", "tuned", "tuned_minus"]


class GateReq(BaseModel):
    policy: dict | None = None


class KeyReq(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    scopes: list[str]


def check_layer(layer: int, n_layers: int) -> None:
    if not 0 <= layer < n_layers:
        raise ValueError(f"layer must be in [0, {n_layers - 1}]")
