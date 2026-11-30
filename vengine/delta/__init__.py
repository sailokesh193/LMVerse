"""Deltascope: see what fine-tuning changed inside a model.

    from vengine.delta import ModelPair, Session
    s = Session(ModelPair("Qwen/Qwen3-0.6B-Base", "Qwen/Qwen3-0.6B"))
    report = s.analyze()

Instruments:
  Param Shift        where the weights moved, and how low-rank the move is     (param_shift.py)
  Behavior Drift     per-token output divergence on the tuned model's own text  (behavior_drift.py)
  Layer Readout      direct / projected readouts of both models, layer by layer (projector.py)
  Delta Vocabulary   tokens the fine-tune promotes / suppresses at each layer   (session.py)
  Causal Probes      Inject / Remove / Handoff: move the change between models  (causal_probes.py)
  Delta Steering     generate with the delta direction added or removed         (session.py)
"""

from .pair import ModelPair
from .probes import DEFAULT_PROBES, Probe
from .session import Session

__all__ = ["ModelPair", "Session", "Probe", "DEFAULT_PROBES"]
