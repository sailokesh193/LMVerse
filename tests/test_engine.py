import pytest
import torch

from vengine import (AblateSpec, AddSpec, Address, ClampSpec, LayerSteeringSpec, SteeringSpec, ZeroSpec,
                     capture, generate, load_model, run_with_cache, steer)
from vengine.generate import generate_tokens
from vengine.validate import compare, load_hf

from .conftest import FAMILIES


def _load(d):
    return load_model(d, device="cpu", dtype=torch.float32)


def _tokens(seed=0, n=12, b=1):
    g = torch.Generator().manual_seed(seed)
    return torch.randint(0, 97, (b, n), generator=g)


# ---- equivalence with HF -----------------------------------------------------------------------

@pytest.mark.parametrize("family", FAMILIES)
def test_matches_hf_every_point(tiny_dirs, family):
    model = _load(tiny_dirs[family])
    hf = load_hf(tiny_dirs[family], "cpu", torch.float32)
    diffs = compare(model, hf, _tokens())
    assert len(diffs) > 10
    bad = [(d.address, d.rel) for d in diffs if d.rel > 1e-5]
    assert not bad, bad


@pytest.mark.parametrize("family", FAMILIES)
def test_padded_batch_matches_unpadded(tiny_dirs, family):
    model = _load(tiny_dirs[family])
    short, long = _tokens(1, 7), _tokens(2, 10)
    ids = torch.zeros(2, 10, dtype=torch.long)
    ids[0, 3:], ids[1] = short[0], long[0]
    mask = torch.ones(2, 10, dtype=torch.bool)
    mask[0, :3] = False
    with torch.inference_mode():
        batched = model(ids, attention_mask=mask)
        solo = model(short)
    torch.testing.assert_close(batched[0, 3:], solo[0], rtol=1e-4, atol=1e-4)


# ---- capture -----------------------------------------------------------------------------------

def test_capture_shapes_and_early_stop(tiny_dirs):
    model = _load(tiny_dirs["qwen3"])
    t = _tokens()
    cache = capture(model, t, ["resid_post.*", "attn_probs.1", "z.0", Address("q_normed", 2)])
    assert cache["resid_post.0"].shape == (1, 12, 64)
    assert cache["attn_probs.1"].shape == (1, 4, 12, 12)
    assert cache["z.0"].shape == (1, 12, 4, 24)
    assert cache.stack("resid_post").shape == (3, 1, 12, 64)
    # early-stopped capture equals the full-pass capture
    early = capture(model, t, "resid_post.0")["resid_post.0"]
    _, full = run_with_cache(model, t, "resid_post.0")
    torch.testing.assert_close(early, full["resid_post.0"])
    # attention rows sum to 1 and are causal
    p = cache["attn_probs.1"]
    torch.testing.assert_close(p.sum(-1), torch.ones(1, 4, 12))
    assert p[0, :, 0, 1:].abs().max() == 0


def test_unavailable_point_errors(tiny_dirs):
    model = _load(tiny_dirs["gpt2"])
    with pytest.raises(KeyError):
        capture(model, _tokens(), "q_rot.0")
    with pytest.raises(ValueError):
        Address.parse("resid_post")


def test_sdpa_and_explicit_attention_agree(tiny_dirs):
    model = _load(tiny_dirs["mistral"])  # sliding window exercises the mask
    t = _tokens(n=20)
    with torch.inference_mode():
        fast = model(t)
    slow, _ = run_with_cache(model, t, "attn_probs.*")  # forces the explicit path
    torch.testing.assert_close(fast, slow, rtol=1e-4, atol=1e-4)


# ---- steering ----------------------------------------------------------------------------------

def test_steering_ops(tiny_dirs):
    model = _load(tiny_dirs["llama"])
    t = _tokens()
    base = capture(model, t, ["resid_post.1", "resid_post.2"])
    v = torch.randn(64)

    with steer(model, SteeringSpec(layers={1: LayerSteeringSpec([AddSpec(v, scale=0.0)])})):
        same = capture(model, t, "resid_post.2")
    torch.testing.assert_close(same["resid_post.2"], base["resid_post.2"])

    with steer(model, SteeringSpec(layers={1: LayerSteeringSpec([AddSpec(v, scale=3.0, positions=[5])])})):
        s = capture(model, t, ["resid_post.1", "resid_post.2"])
    diff = s["resid_post.1"] - base["resid_post.1"]
    torch.testing.assert_close(diff[0, 5], 3.0 * v)
    assert diff[0, :5].abs().max() == 0 and diff[0, 6:].abs().max() == 0
    assert not torch.allclose(s["resid_post.2"][0, 6:], base["resid_post.2"][0, 6:])  # flows forward
    torch.testing.assert_close(s["resid_post.2"][0, :5], base["resid_post.2"][0, :5])  # not backward

    with steer(model, SteeringSpec(layers={1: LayerSteeringSpec([AblateSpec(v)])})):
        a = capture(model, t, "resid_post.1")["resid_post.1"]
    assert (a @ (v / v.norm())).abs().max() < 1e-4

    with steer(model, SteeringSpec(layers={1: LayerSteeringSpec([ClampSpec(v, 2.5)])})):
        c = capture(model, t, "resid_post.1")["resid_post.1"]
    torch.testing.assert_close(c @ (v / v.norm()), torch.full((1, 12), 2.5), rtol=1e-4, atol=1e-4)

    spec = SteeringSpec(layers={0: LayerSteeringSpec([ZeroSpec(heads=[1])], point="z")})
    with steer(model, spec):
        z = capture(model, t, "z.0")["z.0"]
    assert z[:, :, 1].abs().max() == 0 and z[:, :, 0].abs().max() > 0

    assert all(not hp.active for hp in model.hook_points.values())  # hooks cleaned up


# ---- generation --------------------------------------------------------------------------------

@pytest.mark.parametrize("family", FAMILIES)
def test_kv_cache_matches_full_forward(tiny_dirs, family):
    model = _load(tiny_dirs[family])
    t = _tokens(n=6)
    out = generate(model, t, max_tokens=10, stop_at_eos=False)[0].token_ids
    seq = torch.cat([t, torch.tensor([out[:-1]])], dim=1)
    with torch.inference_mode():
        greedy = model(seq)[0, 5:].argmax(-1).tolist()
    assert out == greedy


def test_steered_generation_uses_absolute_positions(tiny_dirs):
    model = _load(tiny_dirs["qwen2"])
    t = _tokens(n=6)
    v = torch.randn(64) * 50
    spec = SteeringSpec(layers={0: LayerSteeringSpec([AddSpec(v, positions=slice(8, None))])})
    plain = generate(model, t, max_tokens=8, stop_at_eos=False)[0].token_ids
    with steer(model, spec):
        steered = generate(model, t, max_tokens=8, stop_at_eos=False)[0].token_ids
    # tokens 0-2 are predicted from positions 5-7, before steering kicks in at position 8
    assert steered[:3] == plain[:3]
    assert steered != plain


def test_batched_generation_with_padding(tiny_dirs):
    model = _load(tiny_dirs["llama"])
    short, long = _tokens(3, 5), _tokens(4, 8)
    ids = torch.zeros(2, 8, dtype=torch.long)
    ids[0, 3:], ids[1] = short[0], long[0]
    mask = torch.ones(2, 8, dtype=torch.bool)
    mask[0, :3] = False
    both = generate(model, ids, max_tokens=6, attention_mask=mask, stop_at_eos=False)
    assert both[0].token_ids == generate(model, short, max_tokens=6, stop_at_eos=False)[0].token_ids
    assert both[1].token_ids == generate(model, long, max_tokens=6, stop_at_eos=False)[0].token_ids
