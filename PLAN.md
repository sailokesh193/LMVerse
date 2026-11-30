# vengine — an interpretability engine built from scratch

A from-scratch take on the ideas behind [interp-engine](https://github.com/decoderesearch/interp-engine):
run LLMs with **standardized, named hook points**, so you can **read** (capture) and **write** (steer)
any internal activation with the same API on any supported architecture.

Hardware target: 3× RTX 3060 (12 GB each).

## Design

```
vengine/
  points.py     Address + the registry of standardized points (names, shapes, meaning)
  config.py     ModelConfig: normalizes HF config.json for every family into one schema
  hooks.py      HookPoint: an identity module that runs registered fns (capture / steer)
  model.py      ONE transformer implementation, configured by flags
                (norm type, rope/learned pos, gated MLP, GQA, qk-norm, biases, sliding window)
  loading.py    load_model(): fetch safetensors, map each family's weight names onto ours
  capture.py    capture(), run_with_cache(), ActivationCache
  steering.py   SteeringSpec / LayerSteeringSpec / AddSpec, AblateSpec, ClampSpec, ... + steer()
  generate.py   KV-cached generate / generate_stream (greedy, temperature, top-k, top-p)
  lens.py       logit lens helpers
  validate.py   compare every point against HF Transformers
  __main__.py   CLI: `python -m vengine points|validate|generate`
```

The core idea: rather than hooking into each HF model (whose module names differ per family),
we **re-implement the forward pass once**, with a `HookPoint` at every standardized point.
Each architecture is just a config. That's why `resid_post.10` or `attn_probs.3` means the same thing everywhere.

Standard points per layer:
`resid_pre → attn_in → q,k,v → q_normed,k_normed → q_rot,k_rot → attn_scores → attn_probs → z → attn_out
→ resid_mid → mlp_in → mlp_pre, mlp_pre_linear → mlp_act → mlp_post → mlp_out → resid_post`.
Global points: `embed`, `pos_embed`, `final_norm`, `logits`.

## Phases

| # | Phase | Status |
|---|-------|--------|
| 1 | Core eager engine: GPT-2 + Llama/Mistral/Qwen2/Qwen3 families, HF weight loading, multi-GPU layer split | done |
| 2 | Capture API: `Address`, `capture`, `run_with_cache`, wildcards, early stop, logit lens | done |
| 3 | Steering + generation: spec ops, KV cache, sampling, left-padded batches | done |
| 4 | Validator + tests: every point vs HF Transformers (tiny random models + real checkpoints) | done |
| 5 | More architectures: Gemma 2/3 (sandwich norms, soft-capping, embed scaling), MoE (Mixtral/Qwen-MoE: router points), MLA (DeepSeek) | todo |
| 6 | Fast path: SDPA when patterns aren't hooked (done); static taps; Triton kernels; vLLM plugin | todo |
| 7 | Points visualizer + GPU sizer web UI | todo |

## Deltascope (built on the engine): what did fine-tuning change?

`python -m vengine serve --base <base> --tuned <tuned>` → http://127.0.0.1:8765

| Instrument | Question it answers |
|---|---|
| Param Shift | Where did the weights move, and is the move low-rank? |
| Behavior Drift | On the tuned model's own responses, where do the two models disagree (per token, per layer)? |
| Layer Readout | What is each layer about to say? Direct readout, or projected via the fitted Depth Projector |
| Delta Vocabulary | Which tokens does the fine-tune promote / suppress at each layer? |
| Causal Probes | Inject / Remove / Handoff: how much of the behavior change moves with a direction or a layer's state? |
| Delta Steering | Generate with the delta direction added to base or removed from tuned |
| Release Gate | Policy thresholds → pass / warn / block (`python -m vengine gate runs/<pair>/report.json`) |

Governed API: scoped API keys (read, run, steer, steer:remove, admin), rate limits, bounded inputs,
hash-chained audit log, model allowlist, provenance. Agent harness: `python -m vengine.server.agent_mcp`
(MCP tools over the same governed API). Next platform steps: see COWORKER_PLAN.md.
