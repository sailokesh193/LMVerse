"""Tiny random HF checkpoints for each supported family, saved to disk and loaded both ways."""

from __future__ import annotations

import pytest
import torch

TINY = dict(vocab_size=97, hidden_size=64, num_hidden_layers=3, num_attention_heads=4,
            intermediate_size=96, max_position_embeddings=128)


def _configs():
    from transformers import GPT2Config, LlamaConfig, MistralConfig, Qwen2Config, Qwen3Config

    return {
        "gpt2": GPT2Config(vocab_size=97, n_embd=64, n_layer=3, n_head=4, n_positions=128),
        "llama": LlamaConfig(**TINY, num_key_value_heads=2,
                             rope_scaling={"rope_type": "llama3", "factor": 8.0, "low_freq_factor": 1.0,
                                           "high_freq_factor": 4.0, "original_max_position_embeddings": 32}),
        "mistral": MistralConfig(**TINY, num_key_value_heads=2, sliding_window=5),
        "qwen2": Qwen2Config(**TINY, num_key_value_heads=2),
        "qwen3": Qwen3Config(**TINY, num_key_value_heads=2, head_dim=24),
    }


@pytest.fixture(scope="session")
def tiny_dirs(tmp_path_factory):
    from transformers import AutoModelForCausalLM

    out = {}
    for name, cfg in _configs().items():
        torch.manual_seed(0)
        hf = AutoModelForCausalLM.from_config(cfg)
        with torch.no_grad():  # make norm weights non-trivial so mapping bugs show up
            for n, p in hf.named_parameters():
                if "norm" in n or "ln_" in n:
                    p.add_(torch.randn_like(p) * 0.1)
        d = tmp_path_factory.mktemp(name)
        hf.save_pretrained(d, safe_serialization=True)
        out[name] = str(d)
    return out


FAMILIES = ["gpt2", "llama", "mistral", "qwen2", "qwen3"]
