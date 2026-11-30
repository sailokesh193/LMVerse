"""CLI.

    python -m vengine points   gpt2
    python -m vengine validate gpt2 --device cuda:0
    python -m vengine generate Qwen/Qwen1.5-1.8B "Once upon a time" --max-tokens 40
    python -m vengine lens     gpt2 "The Eiffel Tower is in the city of"
"""

from __future__ import annotations

import argparse
import sys


def cmd_points(a):
    from .loading import read_config, resolve_checkpoint
    from .points import POINTS

    cfg = read_config(resolve_checkpoint(a.model))
    dims = dict(batch="batch", pos="pos", d_model=cfg.d_model, n_heads=cfg.n_heads, n_kv_heads=cfg.n_kv_heads,
                d_head=cfg.d_head, d_mlp=cfg.d_mlp, d_vocab=cfg.d_vocab, q_pos="pos", k_pos="pos")
    print(f"{a.model}  ({cfg.model_type}, {cfg.n_layers} layers, d_model={cfg.d_model}, "
          f"heads={cfg.n_heads}/{cfg.n_kv_heads} kv, d_head={cfg.d_head}, d_mlp={cfg.d_mlp})\n")
    for p in POINTS.values():
        if not cfg.has(p.requires):
            continue
        shape = p.shape
        for k, v in dims.items():
            shape = shape.replace(k, str(v)) if k not in ("batch", "pos") else shape
        addr = f"{p.name}.{{0..{cfg.n_layers - 1}}}" if p.layered else p.name
        print(f"  {addr:<28} {shape:<34} {p.description}")


def cmd_validate(a):
    from .validate import validate

    diffs = validate(a.model, device=a.device, dtype=a.dtype, prompt=a.prompt, hf_device=a.hf_device)
    tol = 1e-4 if a.dtype == "float32" else 3e-2
    sys.exit(0 if all(d.ok(tol) for d in diffs) else 1)


def cmd_generate(a):
    from .generate import generate_stream
    from .loading import load_model

    model = load_model(a.model, device=a.device, dtype=a.dtype, devices=a.devices)
    tokens = model.to_tokens(a.prompt)
    print(a.prompt, end="", flush=True)
    for step in generate_stream(model, tokens, max_tokens=a.max_tokens, temperature=a.temperature, seed=a.seed):
        print(step.token_str, end="", flush=True)
    print()


def cmd_lens(a):
    from .lens import lens_table
    from .loading import load_model

    model = load_model(a.model, device=a.device, dtype=a.dtype, devices=a.devices)
    for layer, top in lens_table(model, model.to_tokens(a.prompt), k=a.k):
        print(f"  L{layer:<3} " + "  ".join(f"{t!r} {p:.2f}" for t, p in top))


def cmd_serve(a):
    from pathlib import Path

    import uvicorn

    from .server.app import Server, create_app

    allow = a.allow or [a.base, a.tuned, "Qwen/*", "meta-llama/*", "mistralai/*", "openai-community/*", "gpt2*"]
    server = Server(a.base, a.tuned, Path(a.runs), a.dtype, allow, auto_analyze=not a.no_analyze,
                    max_new_tokens=a.max_new_tokens, redact=a.redact)
    secret = server.gov.bootstrap_admin()
    url = f"http://{a.host}:{a.port}"
    print(f"\nDeltascope  {url}")
    if secret:
        print(f"  admin key created (shown once, also in {Path(a.runs) / 'governance' / 'ADMIN_KEY'}, mode 600)")
        print(f"  open: {url}/#key={secret}")
    else:
        print(f"  admin key: see {Path(a.runs) / 'governance' / 'ADMIN_KEY'}")
    if a.host not in ("127.0.0.1", "localhost"):
        print("  WARNING: listening beyond localhost; put TLS in front of this server.")
    uvicorn.run(create_app(server), host=a.host, port=a.port, log_level="warning")


def cmd_gate(a):
    import json

    from .server.gate import brief, evaluate

    report = json.load(open(a.report))
    policy = json.load(open(a.policy)) if a.policy else None
    g = evaluate(report, policy)
    print(brief(report, g))
    sys.exit(1 if g["verdict"] == "block" else 0)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="vengine")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p, needs_prompt=False):
        p.add_argument("model")
        if needs_prompt:
            p.add_argument("prompt")
        p.add_argument("--device", default=None)
        p.add_argument("--devices", nargs="+", default=None, help="split layers across these devices")
        p.add_argument("--dtype", default=None)

    p = sub.add_parser("points", help="list the points available on a model")
    p.add_argument("model")
    p.set_defaults(fn=cmd_points)

    p = sub.add_parser("validate", help="compare every point against HF Transformers")
    p.add_argument("model")
    p.add_argument("--device", default="cpu")
    p.add_argument("--dtype", default="float32")
    p.add_argument("--prompt", default=None)
    p.add_argument("--hf-device", default=None, help="put the HF reference model on another device")
    p.set_defaults(fn=cmd_validate)

    p = sub.add_parser("generate", help="generate text")
    common(p, needs_prompt=True)
    p.add_argument("--max-tokens", type=int, default=40)
    p.add_argument("--temperature", type=float, default=0.0)
    p.add_argument("--seed", type=int, default=None)
    p.set_defaults(fn=cmd_generate)

    p = sub.add_parser("lens", help="logit lens over every layer at the last position")
    common(p, needs_prompt=True)
    p.add_argument("-k", type=int, default=3)
    p.set_defaults(fn=cmd_lens)

    p = sub.add_parser("serve", help="Deltascope server: API + UI for a base/tuned pair")
    p.add_argument("--base", default="Qwen/Qwen3-0.6B-Base")
    p.add_argument("--tuned", default="Qwen/Qwen3-0.6B")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--dtype", default=None)
    p.add_argument("--runs", default="runs")
    p.add_argument("--allow", nargs="+", default=None, help="model allowlist (glob patterns)")
    p.add_argument("--max-new-tokens", type=int, default=48)
    p.add_argument("--no-analyze", action="store_true")
    p.add_argument("--redact", choices=["none", "hash", "drop"], default="hash",
                   help="how prompts are stored in the audit log")
    p.set_defaults(fn=cmd_serve)

    p = sub.add_parser("gate", help="evaluate a Deltascope report against a release policy (CI)")
    p.add_argument("report")
    p.add_argument("--policy", default=None)
    p.set_defaults(fn=cmd_gate)

    a = ap.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
