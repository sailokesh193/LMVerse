"""ModelPair: a base and a tuned checkpoint of the same architecture, plus shared helpers."""

from __future__ import annotations

import threading
from dataclasses import dataclass

import torch

from ..loading import load_model
from ..model import Transformer
from .probes import Probe


class ModelPair:
    def __init__(self, base: str, tuned: str, base_device: str | None = None, tuned_device: str | None = None,
                 dtype: str | torch.dtype | None = None):
        n = torch.cuda.device_count()
        base_device = base_device or ("cuda:0" if n else "cpu")
        tuned_device = tuned_device or (f"cuda:{1 % n}" if n else "cpu")
        self.base_name, self.tuned_name = base, tuned
        self.base: Transformer = load_model(base, device=base_device, dtype=dtype)
        self.tuned: Transformer = load_model(tuned, device=tuned_device, dtype=dtype)
        a, b = self.base.cfg, self.tuned.cfg
        for f in ("model_type", "n_layers", "d_model", "n_heads", "n_kv_heads", "d_head", "d_mlp"):
            if getattr(a, f) != getattr(b, f):
                raise ValueError(f"base and tuned differ in {f}: {getattr(a, f)} vs {getattr(b, f)}")
        if a.d_vocab != b.d_vocab:
            raise ValueError(f"vocab sizes differ ({a.d_vocab} vs {b.d_vocab}); token-level diffs need a shared vocab")
        self.tokenizer = self.tuned.tokenizer or self.base.tokenizer
        # One lock per model: hooks are global state on a model, so calls must not interleave.
        self.base_lock = threading.RLock()
        self.tuned_lock = threading.RLock()

    @property
    def n_layers(self) -> int:
        return self.base.n_layers

    def model(self, which: str) -> Transformer:
        return {"base": self.base, "tuned": self.tuned}[which]

    def lock(self, which: str):
        return {"base": self.base_lock, "tuned": self.tuned_lock}[which]

    def encode(self, probe: Probe) -> list[int]:
        tok = self.tokenizer
        if probe.chat and getattr(tok, "chat_template", None):
            msgs = [{"role": "user", "content": probe.text}]
            try:
                out = tok.apply_chat_template(msgs, add_generation_prompt=True, tokenize=True, enable_thinking=False)
            except TypeError:
                out = tok.apply_chat_template(msgs, add_generation_prompt=True, tokenize=True)
            return list(out["input_ids"] if hasattr(out, "keys") else out)
        return tok(probe.text)["input_ids"]

    def decode_each(self, ids: list[int]) -> list[str]:
        return [self.tokenizer.decode([i]) for i in ids]

    def info(self) -> dict:
        from ..loading import resolve_checkpoint

        if not hasattr(self, "_snapshots"):
            self._snapshots = (resolve_checkpoint(self.base_name).name, resolve_checkpoint(self.tuned_name).name)
        c = self.base.cfg
        return {
            "base": self.base_name, "tuned": self.tuned_name,
            # provenance: the exact snapshot (commit hash dir) each checkpoint was loaded from
            "base_snapshot": self._snapshots[0],
            "tuned_snapshot": self._snapshots[1],
            "base_device": str(self.base.input_device), "tuned_device": str(self.tuned.input_device),
            "dtype": str(self.base.dtype).replace("torch.", ""),
            "arch": c.model_type, "n_layers": c.n_layers, "d_model": c.d_model, "d_vocab": c.d_vocab,
        }


def pad_left(seqs: list[list[int]], pad_id: int) -> tuple[torch.Tensor, torch.Tensor]:
    n = max(map(len, seqs))
    ids = torch.full((len(seqs), n), pad_id, dtype=torch.long)
    mask = torch.zeros((len(seqs), n), dtype=torch.bool)
    for i, s in enumerate(seqs):
        ids[i, n - len(s):] = torch.tensor(s, dtype=torch.long)
        mask[i, n - len(s):] = True
    return ids, mask


@dataclass
class Sequences:
    """Prompt + tuned-model response for every probe, left-padded into one batch.

    ``score[b, t]`` marks the logit positions that predict response tokens: everything we measure
    (KL, hidden-state drift, causal-probe recovery) is measured there, i.e. on-policy for the tuned model.
    """

    ids: torch.Tensor  # [B, T]
    mask: torch.Tensor  # [B, T] real tokens
    score: torch.Tensor  # [B, T] scored positions
    prompt_lens: list[int]
    resp_ids: list[list[int]]

    @property
    def B(self) -> int:
        return self.ids.shape[0]

    def rows(self, rows: list[int]) -> "Sequences":
        ids, mask, score = self.ids[rows], self.mask[rows], self.score[rows]
        keep = mask.any(0).nonzero().min().item()  # drop columns that are padding in every row
        return Sequences(ids[:, keep:], mask[:, keep:], score[:, keep:],
                         [self.prompt_lens[r] for r in rows], [self.resp_ids[r] for r in rows])

    def steer_mask(self) -> torch.Tensor:
        """Real tokens except each row's first one (the attention-sink token, whose huge norm
        we never want to perturb)."""
        m = self.mask.clone()
        first = self.mask.float().argmax(1)
        m[torch.arange(self.B), first] = False
        return m


def build_sequences(prompt_ids: list[list[int]], resp_ids: list[list[int]], pad_id: int) -> Sequences:
    full = [p + r for p, r in zip(prompt_ids, resp_ids)]
    ids, mask = pad_left(full, pad_id)
    T = ids.shape[1]
    score = torch.zeros_like(mask)
    for b, (p, r) in enumerate(zip(prompt_ids, resp_ids)):
        off = T - len(p) - len(r)
        score[b, off + len(p) - 1: off + len(p) + len(r) - 1] = True
    return Sequences(ids, mask, score, [len(p) for p in prompt_ids], resp_ids)


def kl(lp: torch.Tensor, lq: torch.Tensor) -> torch.Tensor:
    """KL(P || Q) per row from log-probs [n, V]."""
    return (lp.exp() * (lp - lq)).sum(-1).clamp_min(0)


@torch.inference_mode()
def scored_logprobs(model: Transformer, seqs: Sequences, hooks=None) -> torch.Tensor:
    """Log-probs [n_scored, V] (float32, on the model's output device) at seqs.score positions."""
    with model.hooks(hooks or []):
        logits = model(seqs.ids, attention_mask=seqs.mask)
    return logits[seqs.score.to(logits.device)].float().log_softmax(-1)
