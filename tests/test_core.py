"""The compiled BEG energy equals its definition for every trit assignment (brute force),
and zero energy <=> the exact checker accepts (with zero tolerance)."""
import itertools
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from qflux import core  # noqa: E402

ALL = lambda n: itertools.product((-1, 0, 1), repeat=n)  # noqa: E731


def inst(template, data):
    return {"schema": core.SCHEMA, "id": "t", "template": template, "data": data}


def test_potts_identity():
    for a in (-1, 0, 1):
        for b in (-1, 0, 1):
            assert (2 if a == b else 0) == 2 - 2 * a * a - 2 * b * b + a * b + 3 * a * a * b * b


def test_noclash_energy_is_twice_clash_weight():
    rng = random.Random(1)
    for _ in range(20):
        n = rng.randint(2, 7)
        edges = [[i, j, rng.randint(1, 5)] for i in range(n) for j in range(i + 1, n) if rng.random() < 0.5]
        I = inst("noClashWithin", {"n": n, "edges": edges, "budget": 0})
        beg = core.compile_beg(I)
        for c in ALL(n):
            w, _ = core.clash_weight(edges, c)
            assert beg.energy(c) == 2 * w
            assert (beg.energy(c) == 0) == core.check(I, c)["valid"]


def test_balanced_energy_definition_and_zero():
    rng = random.Random(2)
    for _ in range(15):
        n, T = rng.randint(2, 7), rng.randint(1, 3)
        loads = [[rng.randint(1, 9) for _ in range(T)] for _ in range(n)]
        I = inst("balancedWithin", {"loads": loads, "tol": 0})
        beg = core.compile_beg(I)
        for p in ALL(n):
            A, B, C = core.phase_loads(loads, p)
            e = sum((c - a) ** 2 + (3 * (a + c) - 2 * (a + b + c)) ** 2 for a, b, c in zip(A, B, C))
            assert beg.energy(p) == e
            assert (e == 0) == core.check(I, p)["valid"]


def test_hedged_energy_definition():
    rng = random.Random(3)
    for _ in range(15):
        n = rng.randint(2, 7)
        f1 = [1] * n
        f2 = [rng.randint(-9, 9) for _ in range(n)]
        k = rng.randint(0, n)
        I = inst("hedgedWithin", {"factors": [{"name": "d", "coef": f1, "tol": 0}, {"name": "b", "coef": f2, "tol": 0, "lambda": 2}], "k": k, "mu": 3})
        beg = core.compile_beg(I)
        for s in ALL(n):
            e = sum(s) ** 2 + 2 * sum(a * x for a, x in zip(f2, s)) ** 2 + 3 * (sum(x * x for x in s) - k) ** 2
            assert beg.energy(s) == e
            exact = sum(s) == 0 and sum(a * x for a, x in zip(f2, s)) == 0 and sum(x * x for x in s) == k
            assert (e == 0) == exact


def test_lincomb_deck_example():
    # x*y + 2x = 1, x = y  |-  x*y = -2y + 1 ; certificate h1 - 2*h2
    d = {
        "vars": ["x", "y"],
        "hyps": [
            {"name": "h1", "lhs": [[1, 1, {"x": 1, "y": 1}], [2, 1, {"x": 1}]], "rhs": [[1, 1, {}]]},
            {"name": "h2", "lhs": [[1, 1, {"x": 1}]], "rhs": [[1, 1, {"y": 1}]]},
        ],
        "goal": {"lhs": [[1, 1, {"x": 1, "y": 1}]], "rhs": [[-2, 1, {"y": 1}], [1, 1, {}]]},
        "exp": 1,
        "multipliers": [{}],
        "digits": 2,
    }
    I = inst("lincomb", d)
    beg = core.compile_beg(I)
    zeros = [t for t in ALL(4) if beg.energy(t) == 0]
    assert zeros, "no zero-energy certificate found"
    for t in ALL(4):
        assert (beg.energy(t) == 0) == core.check(I, t)["valid"]
    coeffs = core.lincomb_coefficients(I, zeros[0])
    assert coeffs == [[1], [-2]]


def test_beg_json_roundtrip():
    I = inst("noClashWithin", {"n": 3, "edges": [[0, 1, 2], [1, 2, 1]], "budget": 0})
    b = core.compile_beg(I)
    b2 = core.BEG.from_json(b.to_json())
    for c in ALL(3):
        assert b.energy(c) == b2.energy(c)
