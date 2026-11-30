# Digital Co-Worker Platform — plan

Goal: run digital co-workers (agents doing real work), **see how each one performs**, **turn
their work into training data**, **post-train models on it**, and **prove each new model is better
and safe before it ships**, with any model and a router choosing the right one per task.

```
        ┌──────────── Switchboard (gateway + router) ────────────┐
users → │  any model: local (vengine / vLLM) · hosted APIs        │ → co-workers' tools
        └───────┬───────────────────────────────────────▲────────┘
                │ every call, tool step, outcome        │ promote / canary / rollback
                ▼                                       │
        Flight Recorder (traces) ──► Scorecard (performance) ──► Review Queue (humans)
                │                                       │
                ▼                                       │
          Refinery (training data) ──► Forge (post-training) ──► Deltascope + Release Gate
                                                                 (built: what changed, is it safe)
        Governance across everything: keys/scopes, guardrails, audit chain, approvals, kill switch
```

## Components

| # | Name | What it does | Status |
|---|------|--------------|--------|
| 1 | **Switchboard** | One OpenAI-compatible endpoint all co-workers call. Model registry + **router**: picks a model per request by task complexity, availability (health, queue depth, free GPU memory), latency/cost budget, and data policy (sensitive data → local models only). Fallbacks, retries, circuit breakers. | todo |
| 2 | **Flight Recorder** | Stores every request, tool call, output, route decision, latency, cost and outcome as trace spans (OpenTelemetry-shaped), keyed by co-worker / task type / tenant. PII redaction at ingestion, retention rules, consent flags. | todo |
| 3 | **Scorecard** | Per-co-worker performance: task success, human acceptance rate, edit distance of human corrections, escalation rate, tool-error rate, latency, cost per task, policy violations. Evaluators: deterministic checks, rubric-based LLM judges (calibrated against human labels), and a human **Review Queue**. Regression alerts. | todo |
| 4 | **Refinery** | Turns traces into training data: SFT examples from accepted / human-corrected outputs; preference pairs (corrected ≻ original, winning route ≻ losing route); verifiable rewards from task outcomes. Dedup, PII scrub, decontamination against eval sets, category balancing. Every dataset is versioned by content hash with lineage back to traces. | todo |
| 5 | **Forge** | Post-training jobs: SFT → DPO/KTO → optional GRPO on verifiable rewards. LoRA / QLoRA adapters (one per co-worker or per skill, served together with multi-LoRA) or full fine-tunes for small models. Reproducible configs, seeds, checkpoints. | todo |
| 6 | **Deltascope** | Base vs candidate: Param Shift, Behavior Drift, Layer Readout, Delta Vocabulary, Causal Probes, Delta Steering. Probe suites become co-worker-specific (support, sales, coding…). | **built** |
| 7 | **Release Gate** | Policy file of thresholds over Deltascope + Scorecard metrics → pass / warn / block, used in CI and before promotion. Human approval required for production. | **built** (Deltascope metrics) |
| 8 | **Rollout** | Model promotion states: candidate → shadow (gets copies of traffic, answers discarded) → canary (5% via Switchboard) → production. Auto-rollback when online Scorecard metrics regress. | todo |
| 9 | **Governance** | API keys + scopes, rate limits, bounded inputs, hash-chained audit log, provenance (snapshot hashes, dataset hashes, configs), model cards, kill switch per co-worker / per model. | **built** for the Deltascope API; extend to all |
| 10 | **Agent harness** | Tool registry with per-tool permission scopes, sandboxed execution, step / token / time / cost budgets, human-in-the-loop checkpoints for risky actions, MCP for tool exposure, untrusted-output tagging against prompt injection. | partly built (MCP + tagging) |

## "Any model": three tiers

| Tier | Examples | Route & serve | Observe | Post-train | Deltascope |
|------|----------|---------------|---------|------------|------------|
| White-box local | Qwen3, Llama, Mistral, Gemma (after engine Phase 5) | vengine (interpretability) or vLLM (throughput) | full | yes | full |
| Open-weights, external host | same families on a GPU provider | vLLM / TGI endpoint | full | yes | full, after pulling weights |
| Hosted API | Claude, GPT, Gemini | provider SDKs | behavior only | no weights; use traces to **distill** into a local model (check provider terms) | behavior-level only |

The registry stores, per model: capabilities, context length, cost, latency profile, data
policy, health, and which co-workers it is approved for.

## Router design

1. **v1 rules** (ship first): task type → candidate models; complexity score from cheap features
   (prompt length, number of tools needed, required reasoning steps, domain tags); filter by
   availability and policy; choose the cheapest model whose historical success rate for that task
   type clears the target.
2. **v2 learned router**: a small classifier / contextual bandit trained on the Flight Recorder
   (features → outcome per model). It explores a little and exploits the best cost/quality
   trade-off. The same trace data that trains co-worker models also trains the router.
3. **Escalation**: a low-confidence answer, or a failed verifier, re-routes to a stronger model;
   the pair (weak answer, strong answer) becomes preference data.

## The improvement loop, concretely

1. Co-workers work through Switchboard → every step lands in the Flight Recorder.
2. Scorecard scores each task; low-confidence / failed / sampled tasks go to the Review Queue,
   where humans accept, edit or reject.
3. Refinery builds `dataset@<hash>` weekly (or on volume): SFT from accepted + corrected outputs,
   preference pairs from corrections and escalations.
4. Forge trains `candidate@<hash>` (adapter on the current production model).
5. Deltascope compares production → candidate on the co-worker's probe suite, and the held-out
   Scorecard eval set is re-run offline.
6. Release Gate decides; a human approves; Rollout runs shadow → canary → production with
   auto-rollback.

Guardrails specific to this loop:
- **Never train on raw unverified model output** (that compounds the model's own errors). Use only
  human-accepted, human-corrected, or verifier-passed data.
- Keep eval sets frozen and decontaminated; rotate a hidden slice to catch Goodhart effects on
  LLM judges.
- Track per-category drift (Deltascope) so a gain on one task can't silently cost another.

## Hardware fit (3× RTX 3060, 12 GB each)

- Serving: two to three ≤4B models at bf16, or one 7–8B model at 4-bit, plus a small router model.
- Forge: QLoRA SFT/DPO up to 7–8B on one GPU; full fine-tunes up to ~1B; Deltascope on ≤4B pairs.
- Larger models: hosted APIs through the Switchboard, or rented GPUs for training runs.

## Roadmap

| Phase | Scope | Size |
|-------|-------|------|
| P0 | Engine, Deltascope, governed API, MCP harness, Release Gate | **done** |
| P1 | Switchboard: registry, OpenAI-compatible proxy, rules router v1, Flight Recorder | 1–2 weeks |
| P2 | Scorecard + Review Queue UI, evaluator framework, alerts | 1–2 weeks |
| P3 | Refinery: SFT + preference builders, PII scrub, dedup, dataset versioning | 1 week |
| P4 | Forge: QLoRA SFT/DPO jobs, adapter registry, multi-LoRA serving | 2 weeks |
| P5 | Gate on Scorecard + Deltascope, shadow/canary rollout, auto-rollback | 1 week |
| P6 | Learned router, GRPO with verifiable rewards, engine Phase 5 (Gemma/MoE) | ongoing |

## Decisions needed

1. Which co-workers first (e.g. support agent, sales/email writer, code reviewer, analyst)?
2. Which models: local families, and which hosted APIs?
3. Where human feedback comes from (accept/edit buttons in your product, reviewers, both)?
4. Data sensitivity: may traces leave the machine (hosted judges / APIs), or must everything stay local?
