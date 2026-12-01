"""Tests for the QFlux engine (qflux/engine.py), the CLI (qflux/cli.py), the Lean emitter
(qflux/lean_emit.py) and the benchmark runner (qflux/bench.py). Small instances are built here
with qflux.core; every engine answer is judged by the exact checker."""
import glob
import json
import math
import os
import random
import subprocess
import sys

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
from qflux import bench, core, engine, lean_emit  # noqa: E402


def inst(template, data, id_="test/t"):
    return {"schema": core.SCHEMA, "id": id_, "template": template, "data": data}


def three_colourable(n=12, p=0.6, seed=4):
    """Random graph with a planted 3-colouring (edges only between colour classes)."""
    rng = random.Random(seed)
    col = [i % 3 for i in range(n)]
    edges = [[i, j, rng.randint(1, 5)] for i in range(n) for j in range(i + 1, n)
             if col[i] != col[j] and rng.random() < p]
    return inst("noClashWithin", {"n": n, "edges": edges, "budget": 0})


def balanced_loads():
    """9 loads, 3 time steps: three copies of three rows, so an exact balance exists."""
    rows = [[5, 9, 2], [7, 1, 8], [3, 6, 4]]
    return inst("balancedWithin", {"loads": [r for r in rows for _ in range(3)], "tol": 0})


def hedged_book():
    """10 positions, dollar- and beta-neutral book with 6 open positions planted."""
    planted = [1, -1, 1, -1, 1, -1, 0, 0, 0, 0]
    beta = [78, 83, 99, 159, 73, 8, 110, 128, 85, 72]  # 78 - 83 + 99 - 159 + 73 - 8 = 0
    assert sum(b * s for b, s in zip(beta, planted)) == 0 and sum(planted) == 0
    return inst("hedgedWithin", {"factors": [{"name": "dollars", "coef": [1] * 10, "tol": 0, "lambda": 10},
                                             {"name": "beta", "coef": beta, "tol": 0}], "k": 6, "mu": 10}), planted


DECK_LINCOMB = {
    "vars": ["x", "y"], "field": "Q",
    "hyps": [
        {"name": "h1", "lhs": [[1, 1, {"x": 1, "y": 1}], [2, 1, {"x": 1}]], "rhs": [[1, 1, {}]]},
        {"name": "h2", "lhs": [[1, 1, {"x": 1}]], "rhs": [[1, 1, {"y": 1}]]},
    ],
    "goal": {"lhs": [[1, 1, {"x": 1, "y": 1}]], "rhs": [[-2, 1, {"y": 1}], [1, 1, {}]]},
    "exp": 1, "multipliers": [{}], "digits": 2,
}


def frustrated(n=24, seed=5):
    rng = random.Random(seed)
    edges = [[i, j, rng.randint(1, 5)] for i in range(n) for j in range(i + 1, n) if rng.random() < 0.5]
    return inst("noClashWithin", {"n": n, "edges": edges, "budget": 0})


def solve_i(I, **kw):
    return engine.solve_instance(I, **kw)


# --------------------------------------------------------------------------- physics constants
def test_kinetics_constants():
    assert abs(engine.E_Q_K - 0.0667) < 1e-4  # hbar * 2pi * 10 GHz / 7.2 / k_B
    v0, q0 = engine.kinetics(0.0)
    assert abs(v0 - 1.0) < 1e-12 and abs(q0 - 30 / 31) < 1e-12
    v1, q1 = engine.kinetics(1.0)
    expect = (math.exp(-0.15 / 0.015) + 30 * math.exp(-0.15 / engine.E_Q_K)) / 31
    assert abs(v1 - expect) < 1e-15 and q1 > 0.99
    vt, qt = engine.kinetics(1.0, "thermal")
    assert abs(vt - math.exp(-10.0)) < 1e-15 and qt == 0.0
    with pytest.raises(ValueError):
        engine.kinetics(0.5, "classical")


# --------------------------------------------------------------------------- reaches zero energy
def test_zero_energy_noclash_three_colourable():
    I = three_colourable()
    r = solve_i(I, seed=0, sweeps=300)
    assert r["valid"] and r["check"]["valid"] and r["energy"] == 0


def test_zero_energy_balanced_loads():
    I = balanced_loads()
    r = solve_i(I, seed=0, sweeps=300)
    assert r["valid"] and r["energy"] == 0
    A, B, C = core.phase_loads(I["data"]["loads"], r["trits"])
    assert A == B == C


def test_zero_energy_hedged_book():
    I, _ = hedged_book()
    r = solve_i(I, seed=0, sweeps=400, pair_moves=0.5)
    assert r["valid"] and r["energy"] == 0
    assert sum(r["trits"]) == 0 and sum(1 for x in r["trits"] if x) == 6


def test_zero_energy_deck_lincomb():
    I = inst("lincomb", DECK_LINCOMB)
    r = solve_i(I, seed=0, sweeps=200)
    assert r["valid"] and r["energy"] == 0
    assert core.lincomb_coefficients(I, r["trits"]) == [[1], [-2]]


def test_dataset_instance_if_present():
    """One real telecom instance (if the dataset has been built): the engine's answer is checked."""
    p = os.path.join(ROOT, "datasets", "qtl-telecom", "instances", "uji-b0-n24-loose.json")
    if not os.path.exists(p):
        pytest.skip("telecom dataset not built")
    I = core.load(p)
    r = solve_i(I, seed=0, sweeps=300)
    assert r["valid"] == core.check(I, r["trits"])["valid"] is True


# --------------------------------------------------------------------------- determinism & energy
def test_deterministic_by_seed():
    beg = core.compile_beg(frustrated(16)).to_json()
    kw = dict(sweeps=80, restarts=2, device="trapped=0.1 flux_noise=0.2 readout=0.1 reads=3 spares=2")
    a = engine.solve(beg, seed=11, **kw)
    b = engine.solve(beg, seed=11, **kw)
    c = engine.solve(beg, seed=12, **kw)
    for k in ("trits", "energy", "slips", "sweeps", "trace", "tries", "device", "tunnelled_fraction"):
        assert a[k] == b[k], k
    assert (a["slips"], a["trace"]) != (c["slips"], c["trace"])


def test_returned_energy_is_exact():
    for I in (frustrated(14), balanced_loads(), hedged_book()[0], inst("lincomb", DECK_LINCOMB)):
        beg = core.compile_beg(I)
        for seed in (0, 1):
            r = engine.solve(beg.to_json(), seed=seed, sweeps=60, restarts=2,
                             device="flux_noise=0.5 readout=0.05 reads=3")
            assert isinstance(r["energy"], int)
            assert r["energy"] == beg.energy(r["trits"])
            for t in r["tries"]:
                assert t["energy"] == beg.energy(t["trits"])


def test_trace_downsampled_and_counts():
    beg = core.compile_beg(frustrated(10)).to_json()
    r = engine.solve(beg, seed=0, sweeps=400, restarts=2)
    assert len(r["trace"]) <= engine.TRACE_POINTS
    assert r["sweeps"] == sum(t["sweeps"] for t in r["tries"]) == 800
    assert r["slips"] == sum(t["slips"] for t in r["tries"]) == sum(p[3] for p in r["trace"])
    assert 0.9 < r["tunnelled_fraction"] <= 1.0
    th = engine.solve(beg, seed=0, sweeps=50, restarts=1, physics="thermal")
    assert th["tunnelled_fraction"] == 0.0


# --------------------------------------------------------------------------- thermal vs tunnelling
def test_thermal_freezes_more_than_tunnelling():
    """Same schedule, same seeds, frustrated instance (no zero-energy state): thermal slips stop
    in the second half of the anneal, tunnelling keeps slipping, and the thermal energy is no lower
    on average."""
    beg = core.compile_beg(frustrated()).to_json()
    late, energy = {}, {}
    for phys in ("tunnelling", "thermal"):
        late[phys], energy[phys] = 0, []
        for seed in range(8):
            r = engine.solve(beg, physics=phys, seed=seed, sweeps=200, restarts=1)
            late[phys] += sum(p[3] for p in r["trace"] if p[0] >= 100)
            energy[phys].append(r["energy"])
    assert late["thermal"] * 4 < late["tunnelling"]
    assert np.mean(energy["thermal"]) >= np.mean(energy["tunnelling"])


# --------------------------------------------------------------------------- chip model
def test_trapped_loops_never_change():
    I = frustrated(20)
    beg = core.compile_beg(I).to_json()
    seen = 0
    for seed in range(3):
        r = engine.solve(beg, seed=seed, sweeps=60, restarts=2, device="trapped=0.3")
        dev = r["device"]
        assert dev["trapped"] and dev["remapped"] == []
        seen += len(dev["trapped"])
        for t in [r] + r["tries"]:
            for i, v in zip(dev["trapped"], dev["trapped_values"]):
                assert t["trits"][i] == v
    assert seen >= 3


def test_vote_reduces_readout_error():
    beg = core.compile_beg(frustrated(16)).to_json()
    r1 = engine.solve(beg, seed=3, sweeps=64, restarts=1, device="readout=0.2 reads=1")
    r7 = engine.solve(beg, seed=3, sweeps=64, restarts=1, device="readout=0.2 reads=7")
    v1, v7 = r1["device"]["vote"], r7["device"]["vote"]
    assert abs(v1["raw_error_rate"] - 0.2) < 0.03 and abs(v7["raw_error_rate"] - 0.2) < 0.03
    assert abs(v1["voted_error_rate"] - v1["raw_error_rate"]) < 1e-12  # one read: nothing to vote on
    assert v7["voted_error_rate"] < 0.25 * v1["voted_error_rate"]
    assert v7["votes_corrected"] > 0


def test_vote_tie_rule():
    rd = engine.Reader(engine.parse_device("readout=0 reads=2"), np.random.default_rng(0))
    # force reads by hand: counts (-1:1, 0:1) -> 0 ; (-1:1, +1:1) -> -1
    counts = np.array([[[1.0], [1.0]], [[1.0], [0.0]], [[0.0], [1.0]]])  # (3 values, 2 loops, 1 replica)
    voted = np.argmax(counts * 4.0 + engine.Reader._TIE, axis=0) - 1.0
    assert voted[:, 0].tolist() == [0.0, -1.0]
    assert rd.read(np.array([[1.0], [0.0], [-1.0]])).ravel().tolist() == [1.0, 0.0, -1.0]


def test_spares_remap_trapped_loops():
    I = three_colourable(12)
    beg = core.compile_beg(I).to_json()
    hits = 0
    for seed in range(6):
        r = engine.solve(beg, seed=seed, sweeps=200, device="trapped=0.15 spares=4")
        dev = r["device"]
        # the hot self-test finds exactly the trapped physical loops
        assert dev["flagged"] == dev["trapped_physical"]
        logical_flagged = [p for p in dev["flagged"] if p < 12]
        healthy_spares = [p for p in range(12, 16) if p not in dev["flagged"]]
        assert dev["spares_used"] == min(len(logical_flagged), len(healthy_spares))
        for i, frm, to in dev["remapped"]:
            assert i == frm and to >= 12 and i not in dev["trapped"]
        assert len(dev["trapped"]) == len(logical_flagged) - dev["spares_used"]
        if dev["remapped"] and not dev["trapped"]:
            hits += 1
            assert r["energy"] == 0  # all defects remapped: the colouring is still found
    assert hits >= 1


def test_parse_device():
    d = engine.parse_device("trapped=0.1 flux_noise=0.3 readout=0.1 spares=4 reads=5")
    assert d == {"trapped": 0.1, "flux_noise": 0.3, "readout": 0.1, "spares": 4, "reads": 5}
    assert engine.parse_device(None)["reads"] == 1
    assert engine.parse_device("reads=5.0")["reads"] == 5
    for bad in ("bogus=1", "reads=2.7", "spares=1.9", "reads=0", "spares=-1", "reads=abc", "flux_noise=nan",
                "readout=1.5", "trapped"):
        with pytest.raises(ValueError):
            engine.parse_device(bad)


def test_selftest_power_does_not_depend_on_replicas():
    """The hot self-test uses SELFTEST_REPLICAS whatever the run's replica count, so healthy loops
    are not flagged (and spares are not used up) in a 1-replica run."""
    beg = core.compile_beg(three_colourable(12)).to_json()
    for seed in range(12):
        r = engine.solve(beg, seed=seed, sweeps=20, restarts=1, replicas=1, device="trapped=0 spares=3")
        assert r["device"]["flagged"] == [] and r["device"]["spares_used"] == 0
    r = engine.solve(beg, seed=0, sweeps=20, restarts=1, replicas=1, device="trapped=0.3 spares=3")
    assert r["device"]["flagged"] == r["device"]["trapped_physical"]


# --------------------------------------------------------------------------- read-out protocol
def test_protocols_and_checker_calls():
    """deck: up to 3 read-outs at each of 32 read points per try; end: exactly one read-out per try,
    at the end of the schedule. checker_calls counts the calls to `check`; restarts = tries - 1."""
    I = frustrated(16)  # budget 0 is unreachable: every try runs to the end
    beg = core.compile_beg(I).to_json()
    calls = []

    def chk(tr):
        calls.append(tuple(tr))
        return core.check(I, tr)

    r = engine.solve(beg, seed=1, sweeps=64, restarts=3, check=chk)
    assert r["tries_run"] == 3 and r["restarts"] == 2 and r["max_tries"] == 3
    assert r["checker_calls"] == len(calls) == len(set(calls)) == sum(t["checker_calls"] for t in r["tries"])
    assert r["schedule"]["protocol"] == "deck" and r["schedule"]["check_every"] == 2
    assert max(t["checker_calls"] for t in r["tries"]) <= 3 * 33 and r["checker_calls"] > 3
    calls.clear()
    e = engine.solve(beg, seed=1, sweeps=64, restarts=3, check=chk, protocol="end")
    assert e["schedule"]["protocol"] == "end" and e["schedule"]["check_every"] == 64
    assert all(t["checker_calls"] <= 1 and t["sweeps"] == 64 for t in e["tries"]) and e["sweeps"] == 192
    assert e["checker_calls"] == len(calls) <= 3
    assert engine.solve(beg, seed=1, sweeps=64, restarts=1)["checker_calls"] == 0  # no check, no calls
    # a solvable instance stops at the first accepted read-out, under either protocol
    T = three_colourable()
    for proto in ("deck", "end"):
        r = solve_i(T, seed=0, sweeps=300, protocol=proto)
        assert r["valid"] and r["tries"][-1]["valid"] and r["checker_calls"] >= 1
        if proto == "end":
            assert all(t["sweeps"] == 300 for t in r["tries"])
    with pytest.raises(ValueError):
        engine.solve(beg, protocol="sometimes")


# --------------------------------------------------------------------------- pair moves
def test_pair_moves_conserve_sum():
    I = frustrated(12)
    beg = core.compile_beg(I).to_json()
    init = [1, 1, 1, 1, 0, 0, 0, 0, 0, -1, 0, 0]  # sum 3
    r = engine.solve(beg, seed=2, sweeps=100, restarts=3, pair_moves=1.0, init=init)
    assert r["slips"] > 0
    for t in [r] + r["tries"]:
        assert sum(t["trits"]) == 3
    # mixed moves do not conserve it
    r2 = engine.solve(beg, seed=2, sweeps=100, restarts=1, pair_moves=0.3, init=init)
    assert r2["slips"] > 0


def test_pair_move_energy_bookkeeping():
    """Fields stay consistent: with pair moves only, the trace energy equals the exact energy of
    some reachable state and the returned energy is exact."""
    I, planted = hedged_book()
    beg = core.compile_beg(I)
    r = engine.solve(beg.to_json(), seed=1, sweeps=300, restarts=2, pair_moves=1.0, init=[0] * 10,
                     check=lambda tr: core.check(I, tr))
    assert sum(r["trits"]) == 0 and r["energy"] == beg.energy(r["trits"])


@pytest.mark.parametrize("pair", [0.0, 0.5, 1.0])
def test_move_bookkeeping(monkeypatch, pair):
    """Every accepted dE (single slips and pair hops, with flux noise on) sums to the true energy
    change, and the incremental fields equal a recomputation (checked inside the engine)."""
    monkeypatch.setattr(engine, "CHECK_BOOKKEEPING", True)
    for I in (frustrated(10), balanced_loads(), hedged_book()[0], inst("lincomb", DECK_LINCOMB)):
        beg = core.compile_beg(I).to_json()
        r = engine.solve(beg, seed=4, sweeps=40, restarts=1, pair_moves=pair, device="flux_noise=0.4 trapped=0.1")
        assert r["slips"] > 0


# --------------------------------------------------------------------------- Lean emitter
def test_lean_emit_templates():
    I = inst("noClashWithin", {"n": 3, "edges": [[0, 1, 2], [1, 2, 1]], "budget": 0}, "telecom/tiny-1")
    src = lean_emit.emit_theorem(I, [-1, 0, 1], "tiny")
    assert src == ("theorem tiny : ∃ c : List Int, QFlux.noClashWithin 3 [(0, 1, 2), (1, 2, 1)] 0 c = true :=\n"
                   "  ⟨[-1, 0, 1], by decide⟩\n")
    with pytest.raises(ValueError):
        lean_emit.emit_theorem(I, [0, 0, 1], "bad")
    B = balanced_loads()
    w = solve_i(B, seed=0, sweeps=300)["trits"]
    s = lean_emit.emit_theorem(B, w, "bal", with_length=True)
    assert "∃ c : List Int, c.length = 9 ∧ QFlux.balancedWithin [[5, 9, 2], [5, 9, 2]" in s and "by decide" in s
    H, planted = hedged_book()
    s = lean_emit.emit_theorem(H, planted, "hedge")
    assert "QFlux.hedgedWithin [([1, 1, 1, 1, 1, 1, 1, 1, 1, 1], 0), ([" in s and " 6 c = true" in s
    data = lean_emit.emit_data(I, "tiny", "QFlux.Data.Telecom")
    assert "def tiny_edges : List (Nat × Nat × Nat) := [(0, 1, 2), (1, 2, 1)]" in data
    s = lean_emit.emit_theorem(I, [-1, 0, 1], "tiny2", data_ns="QFlux.Data.Telecom", data_name="tiny")
    assert "QFlux.noClashWithin QFlux.Data.Telecom.tiny_n QFlux.Data.Telecom.tiny_edges QFlux.Data.Telecom.tiny_budget c" in s
    assert lean_emit.lean_ident("energy/uci-peak-12-opt") == "uci_peak_12_opt"
    assert lean_emit.lean_ident("x/3-loads") == "i_3_loads"


def test_lean_emit_lincomb():
    I = inst("lincomb", DECK_LINCOMB, "math/deck")
    w = solve_i(I, seed=0, sweeps=200)["trits"]
    src = lean_emit.emit_lincomb(I, w, "deck")
    assert src == ("theorem deck (x y : ℚ) (h1 : x * y + 2 * x = 1) (h2 : x = y) :\n"
                   "    x * y = -2 * y + 1 := by\n"
                   "  linear_combination (exp := 1) h1 - 2 * h2\n")
    f = lean_emit.emit_file(I, w)
    assert f.startswith("import Mathlib.Tactic.LinearCombination\n") and "theorem deck " in f
    assert lean_emit.poly_text([[3, 2, {"x": 2}], [-1, 1, {}]]) == "(3 / 2) * x ^ 2 - 1"


def test_lean_emit_rings_and_constant_equations():
    """A generic carrier 'R with [CommRing]' becomes type binders; a numeral-only equation is
    ascribed to the carrier (else Lean reads it in ℕ); a trailing note in data.ring is dropped."""
    d = {"vars": ["x"], "field": "Q", "ring": "R with [CommRing]",
         "hyps": [{"name": "h", "lhs": [[2, 1, {}]], "rhs": [[4, 1, {}]]}],
         "goal": {"lhs": [], "rhs": [[2, 1, {}]]}, "exp": 1, "multipliers": [{}], "digits": 1}
    I = inst("lincomb", d, "math/const")
    assert core.check(I, [1])["valid"]
    assert lean_emit.emit_lincomb(I, [1], "c") == (
        "theorem c {R : Type*} [CommRing R] (x : R) (h : (2 : R) = 4) :\n    (0 : R) = 2 := by\n"
        "  linear_combination (exp := 1) h\n")
    assert lean_emit.ring_binders(inst("lincomb", dict(d, ring="α with [CommRing, IsDomain]"))) == (
        "{α : Type*} [CommRing α] [IsDomain α]", "α", "")
    assert lean_emit.ring_binders(inst("lincomb", dict(d, ring="ℤ (ℕ variables cast to ℤ)"))) == (
        "", "ℤ", "ℕ variables cast to ℤ")
    assert lean_emit.ring_binders(inst("lincomb", {k: v for k, v in d.items() if k != "ring"}))[1] == "ℚ"
    f = lean_emit.emit_file(inst("lincomb", dict(d, ring="ℤ (ℕ variables cast to ℤ)")), [1], "c")
    assert "(x : ℤ) (h : (2 : ℤ) = 4)" in f and "-- Carrier as recorded: ℤ (ℕ variables cast to ℤ)" in f
    for bad in ("Polynomial ℤ", "R with CommRing", "R with [Comm Ring]", "x"):  # 'x' clashes with a variable
        with pytest.raises(ValueError):
            lean_emit.ring_binders(inst("lincomb", dict(d, ring=bad)))
    # a hypothesis with a variable on one side needs no ascription
    D = inst("lincomb", DECK_LINCOMB)
    assert "(h2 : x = y)" in lean_emit.emit_lincomb(D, [1, 0, 1, -1], "deck")  # c = 1, -2


def test_lean_emit_every_math_instance():
    """Every real math instance with a reference witness emits a theorem whose binders parse
    (no 'with [', no notes in parentheses) and whose numeral-only equations are ascribed."""
    paths = sorted(glob.glob(os.path.join(ROOT, "datasets", "qtl-math", "instances", "*.json")))
    if not paths:
        pytest.skip("math dataset not built")
    emitted = 0
    for p in paths:
        I = core.load(p)
        w = (I.get("reference") or {}).get("witness")
        if w is None:
            continue
        src = lean_emit.emit_lincomb(I, w, lean_emit.lean_ident(I["id"]))
        head, rest = src.split(" :\n    ", 1)
        assert "with [" not in src and "(ℕ" not in src, (p, src)
        _, carrier, _ = lean_emit.ring_binders(I)
        # variables are bound in one group of the carrier type
        if I["data"]["vars"]:
            assert f"({' '.join(I['data']['vars'])} : {carrier})" in head, (p, head)
        d = I["data"]
        for h in d["hyps"]:
            text = lean_emit.equation_text(h["lhs"], h["rhs"], d["vars"], carrier)
            assert f"({h['name']} : {text})" in head
            if not lean_emit._has_var(h["lhs"]) and not lean_emit._has_var(h["rhs"]):
                assert text.startswith("(") and f" : {carrier}) = " in text, (p, text)
        goal = lean_emit.equation_text(d["goal"]["lhs"], d["goal"]["rhs"], d["vars"], carrier)
        assert rest.startswith(goal + " := by\n  linear_combination (exp := ")
        emitted += 1
    assert emitted >= 10


# --------------------------------------------------------------------------- CLI and bench
def _cli(*args, stdin=None):
    return subprocess.run([sys.executable, "-m", "qflux.cli", *args], cwd=ROOT, input=stdin,
                          capture_output=True, text=True, timeout=120)


def test_cli_smoke(tmp_path):
    I = three_colourable(9)
    p = tmp_path / "tiny.json"
    p.write_text(json.dumps(I))
    r = _cli("solve", str(p), "--sweeps", "200", "--seed", "1")
    assert r.returncode == 0, r.stderr
    lines = r.stdout.strip().splitlines()
    assert lines[0].startswith(f"QFlux · 9 fluxon loops · {len(I['data']['edges'])} overlaps · quantum phase slips")
    assert lines[1].startswith("try 1 · ") and "phase slips (" in lines[1] and "% tunnelled)" in lines[1]
    assert lines[-1].startswith("→ ✓ clash weight 0 ≤ budget 0") and lines[-1].endswith("· checked")
    r = _cli("solve", str(p), "--sweeps", "200", "--json", "--physics", "thermal",
             "--device", "trapped=0.1 flux_noise=0.3 readout=0.1 spares=4 reads=5")
    out = json.loads(r.stdout)
    assert out["physics"] == "thermal" and out["check"]["valid"] == (r.returncode == 0)
    assert out["energy"] == core.compile_beg(I).energy(out["trits"])
    r = _cli("witness", "-", "--sweeps", "200", stdin=json.dumps(I))
    assert r.returncode == 0 and core.check(I, json.loads(r.stdout))["valid"]
    w = r.stdout.strip()
    r = _cli("lean", str(p), "--witness", w, "--name", "foo")
    assert r.returncode == 0 and "theorem foo : ∃ c : List Int, QFlux.noClashWithin 9 [" in r.stdout
    assert r.stdout.startswith("import QFlux.Basic") and f"⟨{w}, by decide⟩" in r.stdout
    r = _cli("lean", str(p), "--witness", json.dumps([0] * 9))
    assert r.returncode == 1 and "fails core.check" in r.stderr
    r = _cli("compile", str(p))
    assert r.returncode == 0 and "9 trits" in r.stdout
    r = _cli("solve", str(p), "--sweeps", "60", "--protocol", "end", "--json")
    out = json.loads(r.stdout)
    assert out["schedule"]["protocol"] == "end" and all(t["checker_calls"] <= 1 for t in out["tries"])


def test_cli_bad_input_is_one_error_line(tmp_path):
    """Bad input gives `error: ...` on stderr and exit code 2, never a traceback."""
    I = three_colourable(9)
    p = tmp_path / "tiny.json"
    p.write_text(json.dumps(I))
    K4 = inst("noClashWithin", {"n": 4, "edges": [[i, j, 1] for i in range(4) for j in range(i + 1, 4)], "budget": 0},
              "test/k4")
    K4["reference"] = {"method": "exhaustive", "feasible": False, "optimal": True, "value": 2}
    q = tmp_path / "k4.json"
    q.write_text(json.dumps(K4))
    cases = [
        (("lean", str(q), "--witness", "reference"), "proves the instance infeasible"),
        (("lean", str(p), "--witness", "nonsense"), "--witness must be a JSON list"),
        (("lean", str(p), "--witness", "[0.5, 1]"), "--witness must be a JSON list of trits"),
        (("solve", str(p), "--device", "bogus=1"), "unknown device option 'bogus'"),
        (("solve", str(p), "--device", "reads=0"), "reads >= 1"),
        (("solve", str(p), "--device", "reads=2.7"), "must be an integer"),
        (("solve", str(tmp_path / "missing.json")), "No such file"),
        (("witness", str(tmp_path)), "error:"),
    ]
    for args, msg in cases:
        r = _cli(*args)
        assert r.returncode == 2, (args, r.stdout, r.stderr)
        assert r.stderr.startswith("error: ") and msg in r.stderr and "Traceback" not in r.stderr, (args, r.stderr)
    r = _cli("solve", "-", stdin=json.dumps({"schema": core.SCHEMA, "template": "noClashWithin", "data": {"n": 3}}))
    assert r.returncode == 2 and r.stderr.startswith("error: ") and "edges" in r.stderr and "Traceback" not in r.stderr


def test_bench_skips_missing_and_runs(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    res = bench.run(root=str(empty), out_dir=str(tmp_path / "out0"), quiet=True)
    assert res["rows"] == [] and set(res["settings"]["datasets_skipped"]) == {
        "qtl-energy", "qtl-finance", "qtl-math", "qtl-telecom"}
    d = tmp_path / "root" / "datasets" / "qtl-telecom" / "instances"
    d.mkdir(parents=True)
    I = three_colourable(9)
    I["reference"] = {"method": "planted", "feasible": True, "optimal": True, "value": 0,
                      "witness": [i % 3 - 1 for i in range(9)]}
    (d / "tiny.json").write_text(json.dumps(I))
    bad = json.loads(json.dumps(I))
    bad["data"]["budget"] = 0
    bad["id"] = "test/k4"
    bad["data"] = {"n": 4, "edges": [[i, j, 1] for i in range(4) for j in range(i + 1, 4)], "budget": 0}
    bad["reference"] = {"method": "exhaustive", "feasible": False, "optimal": True, "value": 2}
    (d / "k4.json").write_text(json.dumps(bad))
    res = bench.run(root=str(tmp_path / "root"), out_dir=str(tmp_path / "out"), sweeps=100, restarts=2, quiet=True)
    st = {(r["id"], r["physics"], r["protocol"]): r["status"] for r in res["rows"]}
    assert len(st) == 8  # 2 instances x 2 physics x 2 protocols
    for proto in ("deck", "end"):
        assert st[("test/t", "tunnelling", proto)] == "solved" and st[("test/k4", "thermal", proto)] == "infeasible"
    for r in res["rows"]:
        assert r["checker_calls"] >= 1 and r["tries"] == r["restarts"] + 1
        assert r["tuning_set"] == []  # a telecom file not named *-opt / *-best: held out
        if r["protocol"] == "end":
            assert r["checker_calls"] <= r["tries"] and r["sweeps"] == 100 * r["tries"]
    assert (tmp_path / "out" / "results.json").exists() and (tmp_path / "out" / "results.md").exists()
    md = (tmp_path / "out" / "results.md").read_text()
    assert "| qtl-telecom | tunnelling | deck | 2 | 1 | 1 | 0 | 1/1 | 1 (1) | 0 |" in md
    assert "| qtl-telecom | thermal | end | 2 | 1 |" in md
    assert "**Tuning disclosure.**" in md and "seeds 0, 1, 2" in md and "uses seed 7" in md
    assert "read-out every 3 sweeps" in md and "checker calls" in md
    js = json.loads((tmp_path / "out" / "results.json").read_text())
    assert js["settings"]["snapshot"]["count"] == 2 and len(js["settings"]["snapshot"]["digest"]) == 64
    assert "tuned on" in js["settings"]["tuning_disclosure"]
    assert bench.tuning_set("qtl-finance", "x/sp500-n16-a-tol0.json", {"reference": {"feasible": True}}) == ["beta", "pair"]
    assert bench.tuning_set("qtl-telecom", "x/uji-b0-n24-loose.json", {"reference": {"feasible": True}}) == []
    assert bench.tuning_set("qtl-telecom", "x/uji-b0-n24-opt.json", {"reference": {"feasible": False}}) == []


def test_bench_tuning_jobs_follow_the_recorded_selection(tmp_path):
    """--tune builds its runs from the selection rule recorded in the engine docstrings."""
    d = tmp_path / "root" / "datasets" / "qtl-telecom" / "instances"
    d.mkdir(parents=True)
    I = three_colourable(9)
    I["reference"] = {"method": "planted", "feasible": True, "optimal": True, "value": 0}
    for name in ("uji-x-n9-opt", "uji-x-n9-loose"):
        (d / f"{name}.json").write_text(json.dumps(I))
    jobs, sweeps = bench.tuning_jobs(bench.discover(str(tmp_path / "root")))
    assert {k: len(v) for k, v in sweeps["beta0"].items()} == {"0.2/8": 3, "1/8": 3, "4/8": 3}
    assert {k: len(v) for k, v in sweeps["telecom_combos"].items()} == {"4/8": 3, "8/8": 3, "4/4": 3, "4/20": 3}
    assert all(j[0].endswith("-opt.json") for j in jobs) and len(jobs) == 9 + 9  # 4/8 is shared
    r = bench.tune_one(jobs[0])
    assert r["valid"] and (engine.BETA0_FACTOR, engine.BETA1_FACTOR) == (4.0, 8.0)  # restored
