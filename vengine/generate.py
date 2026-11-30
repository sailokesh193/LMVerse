"""KV-cached generation. Any active hooks (steering, capture) apply on every step."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterator

import torch

from .model import KVCache, Transformer


@dataclass
class Step:
    index: int
    token_id: int
    token_str: str
    logprob: float


@dataclass
class Completion:
    token_ids: list[int]
    text: str
    logprobs: list[float] = field(default_factory=list)


def sample(logits: torch.Tensor, temperature: float = 0.0, top_k: int | None = None,
           top_p: float | None = None, generator: torch.Generator | None = None) -> torch.Tensor:
    """logits: [batch, vocab] -> token ids [batch]. temperature 0 = greedy."""
    if temperature <= 0:
        return logits.argmax(-1)
    logits = logits.float() / temperature
    if top_k is not None:
        kth = logits.topk(top_k, dim=-1).values[..., -1:]
        logits = logits.masked_fill(logits < kth, float("-inf"))
    if top_p is not None:
        sorted_logits, idx = logits.sort(dim=-1, descending=True)
        probs = sorted_logits.softmax(-1)
        drop = probs.cumsum(-1) - probs > top_p  # keep the smallest set reaching top_p
        sorted_logits = sorted_logits.masked_fill(drop, float("-inf"))
        logits = torch.full_like(logits, float("-inf")).scatter(-1, idx, sorted_logits)
    probs = logits.softmax(-1)
    return torch.multinomial(probs, 1, generator=generator).squeeze(-1)


def _eos_ids(model: Transformer) -> set[int]:
    ids: set[int] = set()
    e = model.cfg.eos_token_id
    if isinstance(e, int):
        ids.add(e)
    elif isinstance(e, list):
        ids.update(e)
    if model.tokenizer is not None and model.tokenizer.eos_token_id is not None:
        ids.add(model.tokenizer.eos_token_id)
    return ids


@torch.inference_mode()
def generate_tokens(
    model: Transformer,
    tokens: torch.Tensor,
    max_tokens: int = 64,
    attention_mask: torch.Tensor | None = None,
    temperature: float = 0.0,
    top_k: int | None = None,
    top_p: float | None = None,
    stop_at_eos: bool = True,
    seed: int | None = None,
) -> Iterator[tuple[torch.Tensor, torch.Tensor]]:
    """Batched decode loop. Yields (token_ids [batch], logprobs [batch]) per step.
    Rows that hit EOS keep emitting EOS until every row is done."""
    if tokens.dim() == 1:
        tokens = tokens[None]
    b = tokens.shape[0]
    gen = None
    if seed is not None:
        gen = torch.Generator(device=model.output_device).manual_seed(seed)
    eos = _eos_ids(model) if stop_at_eos else set()
    eos_t = torch.tensor(sorted(eos), device=model.output_device, dtype=torch.long)
    done = torch.zeros(b, dtype=torch.bool, device=model.output_device)

    cache = KVCache(model.n_layers)
    logits = model(tokens, attention_mask=attention_mask, cache=cache)[:, -1]
    step_mask = None if attention_mask is None else torch.ones(b, 1, dtype=torch.bool)
    for _ in range(max_tokens):
        nxt = sample(logits, temperature, top_k, top_p, gen)
        if eos_t.numel():
            nxt = torch.where(done, eos_t[0], nxt)
        lp = torch.log_softmax(logits.float(), -1).gather(-1, nxt[:, None]).squeeze(-1)
        yield nxt, lp
        if eos_t.numel():
            done |= torch.isin(nxt, eos_t)
            if done.all():
                return
        logits = model(nxt[:, None], attention_mask=step_mask, cache=cache)[:, -1]


def generate_stream(model: Transformer, tokens: torch.Tensor, max_tokens: int = 64, **kw) -> Iterator[Step]:
    """Stream one prompt token by token."""
    if tokens.dim() == 2 and tokens.shape[0] != 1:
        raise ValueError("generate_stream takes a single prompt; use generate() for batches")
    for i, (ids, lps) in enumerate(generate_tokens(model, tokens, max_tokens, **kw)):
        tid = int(ids[0])
        text = model.tokenizer.decode([tid]) if model.tokenizer is not None else str(tid)
        yield Step(i, tid, text, float(lps[0]))


def generate(model: Transformer, tokens: torch.Tensor, max_tokens: int = 64,
             attention_mask: torch.Tensor | None = None, **kw) -> list[Completion]:
    """Generate for a batch. Returns one Completion per row, cut at the first EOS."""
    if tokens.dim() == 1:
        tokens = tokens[None]
    ids, lps = [], []
    for t, lp in generate_tokens(model, tokens, max_tokens, attention_mask=attention_mask, **kw):
        ids.append(t.cpu())
        lps.append(lp.cpu())
    eos = _eos_ids(model) if kw.get("stop_at_eos", True) else set()
    out = []
    for r in range(tokens.shape[0]):
        row = [int(s[r]) for s in ids]
        row_lp = [float(s[r]) for s in lps]
        for j, t in enumerate(row):
            if t in eos:
                row, row_lp = row[: j + 1], row_lp[: j + 1]
                break
        text = model.tokenizer.decode(row, skip_special_tokens=True) if model.tokenizer is not None else ""
        out.append(Completion(row, text, row_lp))
    return out
