"""Session: one base/tuned pair, its Deltascope report, and the interactive queries on top of it."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

import torch

from ..capture import capture
from ..generate import generate
from .behavior_drift import behavior_drift, make_sequences
from .causal_probes import causal_probes
from .pair import ModelPair, Sequences
from .param_shift import param_shift
from .probes import DEFAULT_PROBES, PROJECTOR_CORPUS, Probe
from .projector import fit_projector, readout

READOUTS = ("direct", "projected")


def _slug(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name)


def _readable(tok: str) -> bool:
    return bool(tok.strip()) and "�" not in tok


class Session:
    def __init__(self, pair: ModelPair, probes: list[Probe] | None = None, out_dir: str | Path = "runs"):
        self.pair = pair
        self.probes = probes or list(DEFAULT_PROBES)
        self.out_dir = Path(out_dir)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.report: dict | None = None
        self.seqs: Sequences | None = None
        self.deltas: torch.Tensor | None = None  # [L, d]: mean tuned - base residual per layer
        self.resid_norm: torch.Tensor | None = None
        self.hidden: dict[str, torch.Tensor] = {}  # [L, n_tokens, d] residuals at scored tokens
        self.projectors: dict[str, torch.Tensor] = {}
        self._load_projectors()

    # ---- full analysis ---------------------------------------------------------------------------
    def analyze(self, max_new_tokens: int = 48, progress=None) -> dict:
        t0 = time.time()
        stage = lambda lo, hi: (lambda f, m: progress and progress(lo + (hi - lo) * f, m))
        fit_rows = [i for i in range(len(self.probes)) if i % 2 == 0]
        eval_rows = [i for i in range(len(self.probes)) if i % 2 == 1]

        params = param_shift(self.pair, stage(0.0, 0.08))
        if progress:
            progress(0.08, "generating tuned responses")
        seqs = make_sequences(self.pair, self.probes, max_new_tokens)
        drift, deltas, resid_norm, hidden = behavior_drift(self.pair, self.probes, seqs, fit_rows,
                                                           progress=stage(0.15, 0.3))
        probes = causal_probes(self.pair, seqs, eval_rows, deltas, progress=stage(0.3, 1.0))
        for row in probes["layers"]:
            row["delta_rel"] = row["delta_norm"] / max(float(resid_norm[row["layer"]]), 1e-6)

        self.seqs, self.deltas, self.resid_norm, self.hidden = seqs, deltas, resid_norm, hidden
        self.report = {
            "pair": self.pair.info(),
            "created": time.strftime("%Y-%m-%d %H:%M:%S"),
            "seconds": round(time.time() - t0, 1),
            "max_new_tokens": max_new_tokens,
            "probes": [p.to_dict() for p in self.probes],
            "param_shift": params,
            "behavior_drift": drift,
            "causal_probes": probes,
        }
        self._save()
        if progress:
            progress(1.0, "done")
        return self.report

    def _run_dir(self) -> Path:
        d = self.out_dir / f"{_slug(self.pair.base_name)}__{_slug(self.pair.tuned_name)}"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _save(self) -> None:
        d = self._run_dir()
        (d / "report.json").write_text(json.dumps(self.report))
        torch.save({"deltas": self.deltas, "resid_norm": self.resid_norm}, d / "deltas.pt")

    def export_direction(self, layer: int) -> Path:
        """Save delta_l as a steering vector usable with vengine.AddSpec."""
        p = self._run_dir() / f"delta_resid_post_{layer}.pt"
        torch.save({"vector": self.deltas[layer], "point": f"resid_post.{layer}",
                    "base": self.pair.base_name, "tuned": self.pair.tuned_name}, p)
        return p

    # ---- Depth Projector -------------------------------------------------------------------------
    def _projector_path(self, which: str) -> Path:
        name = self.pair.base_name if which == "base" else self.pair.tuned_name
        return self.out_dir / "projectors" / f"{_slug(name)}.pt"

    def _load_projectors(self) -> None:
        for which in ("base", "tuned"):
            p = self._projector_path(which)
            if p.exists():
                m = self.pair.model(which)
                self.projectors[which] = torch.load(p, map_location=m.output_device).float()

    def fit_projectors(self, n_texts: int = 16, chunk: int = 16, progress=None, should_stop=lambda: False) -> None:
        """Fit both models' projectors concurrently (they live on different GPUs)."""
        from concurrent.futures import ThreadPoolExecutor

        tok = self.pair.tokenizer
        texts = [tok(t)["input_ids"][:64] for t in PROJECTOR_CORPUS[:n_texts]]
        frac = {"base": 0.0, "tuned": 0.0}

        def one(which):
            def prog(f, msg):
                frac[which] = f
                if progress:
                    progress(sum(frac.values()) / 2, f"base {frac['base']:.0%}, tuned {frac['tuned']:.0%}")
            P = fit_projector(self.pair.model(which), texts, chunk=chunk, lock=self.pair.lock(which),
                              progress=prog, should_stop=should_stop)
            path = self._projector_path(which)
            path.parent.mkdir(parents=True, exist_ok=True)
            torch.save(P.half().cpu(), path)
            return which, P

        with ThreadPoolExecutor(2) as ex:
            for which, P in ex.map(one, ("base", "tuned")):
                self.projectors[which] = P
        if progress:
            progress(1.0, "done")

    def _projector(self, which: str, mode: str) -> torch.Tensor | None:
        if mode not in READOUTS:
            raise ValueError(f"readout must be one of {READOUTS}")
        if mode == "direct":
            return None
        if which not in self.projectors:
            raise ValueError("Depth Projector not fitted yet: run it from the Layer Readout tab")
        return self.projectors[which]

    # ---- Layer Readout ---------------------------------------------------------------------------
    def layer_readout(self, row: int | None = None, token: int = 0, text: str | None = None, chat: bool = True,
                      mode: str = "direct", k: int = 5) -> dict:
        """Per-layer top-k readouts of both models at one position.

        row/token: the position predicting response token `token` of probe `row`.
        text: arbitrary text instead; reads the next-token position at its end."""
        if text is not None:
            ids = self.pair.encode(Probe(text, "custom", chat))
            pos, target = len(ids) - 1, None
        else:
            s = self.seqs
            ids = s.ids[row][s.mask[row]].tolist()
            pos = s.prompt_lens[row] - 1 + token
            target = ids[pos + 1] if pos + 1 < len(ids) else None
        t = torch.tensor([ids])
        lps = {}
        for which in ("base", "tuned"):
            m = self.pair.model(which)
            P = self._projector(which, mode)
            with self.pair.lock(which):
                h = capture(m, t, "resid_post.*").stack("resid_post")[:, 0, pos]  # [L, d]
                lps[which] = torch.stack([readout(m, h[l], l, P) for l in range(m.n_layers)]).log_softmax(-1).cpu()
        dec = lambda i: self.pair.tokenizer.decode([i])
        layers = []
        for l in range(self.pair.n_layers):
            lb, lt = lps["base"][l], lps["tuned"][l]
            out = {"layer": l, "kl": max(float((lt.exp() * (lt - lb)).sum()), 0.0)}
            for which, lp in (("base", lb), ("tuned", lt)):
                v, i = lp.exp().topk(k)
                out[which] = [[dec(int(a)), float(b)] for b, a in zip(v, i)]
                if target is not None:
                    out[f"{which}_target_p"] = float(lp[target].exp())
                    out[f"{which}_target_rank"] = int((lp > lp[target]).sum()) + 1
            layers.append(out)
        return {"mode": mode, "position": pos, "target": dec(target) if target is not None else None,
                "context": self.pair.tokenizer.decode(ids[max(0, pos - 24): pos + 1]), "layers": layers}

    # ---- Delta Vocabulary ------------------------------------------------------------------------
    @torch.inference_mode()
    def delta_vocabulary(self, layer: int, mode: str = "direct", k: int = 15, chunk: int = 256) -> dict:
        """Tokens whose readout probability at `layer` rose / fell most from base to tuned, averaged
        over every response token of every probe. Each model is read with its own unembedding."""
        mean_p = {}
        for which in ("base", "tuned"):
            m = self.pair.model(which)
            P = self._projector(which, mode)
            H = self.hidden[which][layer]
            acc = torch.zeros(m.cfg.d_vocab, dtype=torch.float64, device=m.output_device)
            with self.pair.lock(which):
                for i in range(0, H.shape[0], chunk):
                    acc += readout(m, H[i:i + chunk].float(), layer, P).softmax(-1).sum(0).double()
            mean_p[which] = (acc / H.shape[0]).cpu()
        diff = mean_p["tuned"] - mean_p["base"]
        dec = lambda i: self.pair.tokenizer.decode([i])

        def pick(order):
            out = []
            for i in order.tolist():
                t = dec(i)
                if _readable(t):
                    out.append({"token": t, "delta": float(diff[i]), "base": float(mean_p["base"][i]),
                                "tuned": float(mean_p["tuned"][i])})
                if len(out) == k:
                    break
            return out

        order = diff.argsort(descending=True)
        return {"layer": layer, "mode": mode, "promoted": pick(order[: 20 * k]),
                "suppressed": pick(order.flip(0)[: 20 * k])}

    # ---- Delta Steering --------------------------------------------------------------------------
    def delta_steering(self, text: str, layer: int, alpha: float, max_tokens: int = 64, chat: bool = True,
                       temperature: float = 0.0, variants=("base", "base_plus", "tuned", "tuned_minus")) -> dict:
        """Four generations: base, base + alpha*delta, tuned, tuned - alpha*delta."""
        ids = torch.tensor([self.pair.encode(Probe(text, "custom", chat))])
        d = self.deltas[layer]
        addr = f"resid_post.{layer}"

        def add(sign):
            def fn(x, ctx):
                v = (sign * alpha * d).to(device=x.device, dtype=x.dtype)
                if ctx.pos_offset == 0:  # prompt pass: leave the attention-sink token alone
                    x = x.clone()
                    x[:, 1:] += v
                    return x
                return x + v
            return fn

        def run(which, hook=None):
            m = self.pair.model(which)
            with self.pair.lock(which), m.hooks([(addr, hook)] if hook else []):
                return generate(m, ids, max_tokens=max_tokens, temperature=temperature, seed=0)[0].text

        plan = {"base": ("base", None), "base_plus": ("base", add(+1)),
                "tuned": ("tuned", None), "tuned_minus": ("tuned", add(-1))}
        return {v: run(*plan[v]) for v in variants}

    def state(self) -> dict:
        return {"pair": self.pair.info(), "has_report": self.report is not None,
                "projectors": {w: w in self.projectors for w in ("base", "tuned")},
                "n_probes": len(self.probes)}
