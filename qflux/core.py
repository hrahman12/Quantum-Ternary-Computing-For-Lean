"""Quantum Ternary Computing for Lean: the shared core.

A *trit* is the number of flux quanta held by one superconducting loop, n in {-1, 0, +1}.
A problem is an *instance* (JSON, schema "qtl.instance/v1", see SPEC.md) of one of four
*templates*. For each template this module gives:

  * check_<template>(instance, trits) -> dict   exact integer/rational checker. Mirrors the
                                                Lean definitions in lean/QFlux/Basic.lean. This
                                                is the only judge of an answer; the engine is
                                                never trusted.
  * compile_<template>(instance) -> BEG         the Blume-Emery-Griffiths energy whose zero /
                                                minimum encodes the template, with INTEGER
                                                coefficients:
        E(n) = c0 + sum_i delta_i n_i^2 + sum_i h_i n_i
                  + sum_{i<j} J_ij n_i n_j + sum_{i<j} K_ij n_i^2 n_j^2

Everything here is exact (Python int / Fraction). The engine converts the BEG to floats.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from fractions import Fraction
from itertools import combinations
from typing import Iterable, Sequence

TRITS = (-1, 0, 1)
SCHEMA = "qtl.instance/v1"
TEMPLATES = ("noClashWithin", "balancedWithin", "hedgedWithin", "lincomb")


# --------------------------------------------------------------------------- the BEG model
@dataclass
class BEG:
    """Integer Blume-Emery-Griffiths model on n trits. J and K are keyed by (i, j), i < j."""

    n: int
    c0: int = 0
    delta: list = field(default_factory=list)
    h: list = field(default_factory=list)
    J: dict = field(default_factory=dict)
    K: dict = field(default_factory=dict)
    note: str = ""

    def __post_init__(self):
        if not self.delta:
            self.delta = [0] * self.n
        if not self.h:
            self.h = [0] * self.n

    def add_J(self, i: int, j: int, v: int) -> None:
        if i == j:  # n_i * n_i = n_i^2 for a trit
            self.delta[i] += v
            return
        a, b = (i, j) if i < j else (j, i)
        self.J[(a, b)] = self.J.get((a, b), 0) + v

    def add_K(self, i: int, j: int, v: int) -> None:
        if i == j:  # n_i^2 n_i^2 = n_i^2 for a trit
            self.delta[i] += v
            return
        a, b = (i, j) if i < j else (j, i)
        self.K[(a, b)] = self.K.get((a, b), 0) + v

    def energy(self, n: Sequence[int]) -> int:
        assert len(n) == self.n and all(x in TRITS for x in n)
        e = self.c0
        for i, x in enumerate(n):
            e += self.delta[i] * x * x + self.h[i] * x
        for (i, j), v in self.J.items():
            e += v * n[i] * n[j]
        for (i, j), v in self.K.items():
            e += v * n[i] * n[i] * n[j] * n[j]
        return e

    def to_json(self) -> dict:
        return {
            "schema": "qtl.beg/v1",
            "n": self.n,
            "c0": self.c0,
            "delta": self.delta,
            "h": self.h,
            "J": [[i, j, v] for (i, j), v in sorted(self.J.items()) if v],
            "K": [[i, j, v] for (i, j), v in sorted(self.K.items()) if v],
            "note": self.note,
        }

    @staticmethod
    def from_json(d: dict) -> "BEG":
        b = BEG(d["n"], d["c0"], list(d["delta"]), list(d["h"]))
        for i, j, v in d["J"]:
            b.add_J(i, j, v)
        for i, j, v in d["K"]:
            b.add_K(i, j, v)
        b.note = d.get("note", "")
        return b


def _add_square_of_linear(beg: BEG, coef: Sequence[int], const: int, weight: int, squared_trits: bool) -> None:
    """Add weight * (const + sum_i coef_i * t_i)^2 to `beg`, where t_i = n_i (squared_trits=False)
    or t_i = n_i^2 (squared_trits=True). Uses n^2 * n^2 = n^2 and n * n = n^2 for trits."""
    nz = [(i, a) for i, a in enumerate(coef) if a]
    beg.c0 += weight * const * const
    for i, a in nz:
        # const * a * t_i, twice
        if squared_trits:
            beg.delta[i] += weight * 2 * const * a
        else:
            beg.h[i] += weight * 2 * const * a
        # a^2 * t_i^2 = a^2 * n_i^2 in both cases
        beg.delta[i] += weight * a * a
    for (i, a), (j, b) in combinations(nz, 2):
        if squared_trits:
            beg.add_K(i, j, weight * 2 * a * b)
        else:
            beg.add_J(i, j, weight * 2 * a * b)


# --------------------------------------------------------------------------- noClashWithin
def clash_weight(edges: Iterable[Sequence[int]], c: Sequence[int]) -> tuple[int, int]:
    """(total weight, number) of edges whose two ends hold the same trit."""
    w = k = 0
    for i, j, wt in edges:
        if c[i] == c[j]:
            w += wt
            k += 1
    return w, k


def check_noClashWithin(inst: dict, c: Sequence[int]) -> dict:
    d = inst["data"]
    ok_shape = len(c) == d["n"] and all(x in TRITS for x in c)
    if not ok_shape:
        return {"valid": False, "reason": "wrong length or non-trit", "metric": None}
    w, k = clash_weight(d["edges"], c)
    return {"valid": w <= d["budget"], "metric": w, "clashing_edges": k, "budget": d["budget"]}


def compile_noClashWithin(inst: dict) -> BEG:
    """2*[a = b] = 2 - 2a^2 - 2b^2 + ab + 3a^2b^2 on trits (Lean: potts_on_fluxons).
    So E = 2 * clash weight exactly."""
    d = inst["data"]
    beg = BEG(d["n"], note="E = 2 * clash weight")
    for i, j, w in d["edges"]:
        beg.c0 += 2 * w
        beg.delta[i] -= 2 * w
        beg.delta[j] -= 2 * w
        beg.add_J(i, j, w)
        beg.add_K(i, j, 3 * w)
    return beg


# --------------------------------------------------------------------------- balancedWithin
def phase_loads(loads: Sequence[Sequence[int]], p: Sequence[int]) -> list[list[int]]:
    """loads[i][t] (integer watts), p[i] in {-1:A, 0:B, +1:C} -> [[A_t], [B_t], [C_t]]."""
    T = len(loads[0])
    out = [[0] * T for _ in range(3)]
    for row, x in zip(loads, p):
        k = x + 1
        for t in range(T):
            out[k][t] += row[t]
    return out


def check_balancedWithin(inst: dict, p: Sequence[int]) -> dict:
    d = inst["data"]
    if len(p) != len(d["loads"]) or any(x not in TRITS for x in p):
        return {"valid": False, "reason": "wrong length or non-trit", "metric": None}
    A, B, C = phase_loads(d["loads"], p)
    imb = [max(a, b, c) - min(a, b, c) for a, b, c in zip(A, B, C)]
    worst = max(imb)
    return {"valid": worst <= d["tol"], "metric": worst, "tol": d["tol"], "worst_t": imb.index(worst)}


def compile_balancedWithin(inst: dict) -> BEG:
    """Per time step t: x_t = C_t - A_t = sum w n, y_t = A_t + C_t = sum w n^2, W_t = total.
    All three phases equal  <=>  x_t = 0 and 3 y_t - 2 W_t = 0. E = sum_t x_t^2 + (3y_t - 2W_t)^2."""
    d = inst["data"]
    loads = d["loads"]
    n, T = len(loads), len(loads[0])
    beg = BEG(n, note="E = sum_t (C_t - A_t)^2 + (3(A_t + C_t) - 2W_t)^2; zero iff exactly balanced")
    for t in range(T):
        w = [loads[i][t] for i in range(n)]
        W = sum(w)
        _add_square_of_linear(beg, w, 0, 1, squared_trits=False)
        _add_square_of_linear(beg, [3 * a for a in w], -2 * W, 1, squared_trits=True)
    return beg


# --------------------------------------------------------------------------- hedgedWithin
def check_hedgedWithin(inst: dict, s: Sequence[int]) -> dict:
    d = inst["data"]
    N = len(d["factors"][0]["coef"])
    if len(s) != N or any(x not in TRITS for x in s):
        return {"valid": False, "reason": "wrong length or non-trit", "metric": None}
    exps, ok = {}, True
    for f in d["factors"]:
        e = sum(a * x for a, x in zip(f["coef"], s))
        exps[f["name"]] = e
        ok &= abs(e) <= f["tol"]
    active = sum(1 for x in s if x)
    ok &= active >= d["k"]
    worst = max(abs(e) / max(f["tol"], 1) for e, f in zip(exps.values(), d["factors"]))
    return {"valid": ok, "metric": worst, "exposures": exps, "active": active, "k": d["k"]}


def compile_hedgedWithin(inst: dict) -> BEG:
    """E = sum_f lambda_f (sum_i F_fi s_i)^2 + mu (sum_i s_i^2 - k)^2 with integer weights
    (lambda_f from the instance, default 1; mu from data.mu, default chosen to keep the
    open-count term comparable to one unit of the largest factor)."""
    d = inst["data"]
    N = len(d["factors"][0]["coef"])
    beg = BEG(N, note="E = sum_f lam_f * exposure_f^2 + mu * (active - k)^2")
    for f in d["factors"]:
        _add_square_of_linear(beg, f["coef"], 0, f.get("lambda", 1), squared_trits=False)
    mu = d.get("mu", 1)
    _add_square_of_linear(beg, [1] * N, -d["k"], mu, squared_trits=True)
    return beg


# --------------------------------------------------------------------------- lincomb (math)
# A polynomial is a list of terms [num, den, {"x": 2, "y": 1}] (rational coefficient num/den).
def _poly(terms) -> dict:
    out: dict = {}
    for num, den, mono in terms:
        key = tuple(sorted((v, e) for v, e in mono.items() if e))
        out[key] = out.get(key, Fraction(0)) + Fraction(num, den)
    return {k: v for k, v in out.items() if v}


def _padd(a: dict, b: dict, s=1) -> dict:
    out = dict(a)
    for k, v in b.items():
        out[k] = out.get(k, Fraction(0)) + s * v
    return {k: v for k, v in out.items() if v}


def _pmul(a: dict, b: dict) -> dict:
    out: dict = {}
    for ka, va in a.items():
        for kb, vb in b.items():
            m: dict = dict(ka)
            for v, e in kb:
                m[v] = m.get(v, 0) + e
            key = tuple(sorted(m.items()))
            out[key] = out.get(key, Fraction(0)) + va * vb
    return {k: v for k, v in out.items() if v}


def _ppow(a: dict, e: int) -> dict:
    out = {(): Fraction(1)}
    for _ in range(e):
        out = _pmul(out, a)
    return out


def lincomb_coefficients(inst: dict, trits: Sequence[int]) -> list[list[int]]:
    """Decode trits into integer coefficients: one balanced-ternary number with `digits` trits
    per (hypothesis, multiplier) pair, least significant digit first."""
    d = inst["data"]
    D, M = d["digits"], len(d["multipliers"])
    coeffs, k = [], 0
    for _h in d["hyps"]:
        row = []
        for _m in range(M):
            row.append(sum(trits[k + q] * 3 ** q for q in range(D)))
            k += D
        coeffs.append(row)
    return coeffs


def lincomb_residual(inst: dict, coeffs: Sequence[Sequence[int]]) -> dict:
    """(goal.lhs - goal.rhs)^exp - sum_j c_j (hyp_j.lhs - hyp_j.rhs), as a polynomial."""
    d = inst["data"]
    g = _ppow(_padd(_poly(d["goal"]["lhs"]), _poly(d["goal"]["rhs"]), -1), d.get("exp", 1))
    r = g
    for hyp, row in zip(d["hyps"], coeffs):
        hp = _padd(_poly(hyp["lhs"]), _poly(hyp["rhs"]), -1)
        for c, mono in zip(row, d["multipliers"]):
            if c:
                r = _padd(r, _pmul(_poly([[c, 1, mono]]), hp), -1)
    return r


def check_lincomb(inst: dict, trits: Sequence[int]) -> dict:
    d = inst["data"]
    need = len(d["hyps"]) * len(d["multipliers"]) * d["digits"]
    if len(trits) != need or any(x not in TRITS for x in trits):
        return {"valid": False, "reason": "wrong length or non-trit", "metric": None}
    coeffs = lincomb_coefficients(inst, trits)
    r = lincomb_residual(inst, coeffs)
    return {"valid": not r, "metric": len(r), "coefficients": coeffs, "residual_terms": len(r)}


def compile_lincomb(inst: dict) -> BEG:
    """E = D^2 * sum_monomials (residual coefficient)^2, where every residual coefficient is affine
    in the trits and D clears all denominators. Zero iff the certificate is exact."""
    d = inst["data"]
    H, M, Dg = len(d["hyps"]), len(d["multipliers"]), d["digits"]
    n = H * M * Dg
    base = _ppow(_padd(_poly(d["goal"]["lhs"]), _poly(d["goal"]["rhs"]), -1), d.get("exp", 1))
    # contribution of trit v to the residual: -(3^q) * mono * hyp_j
    contrib = []
    for j, hyp in enumerate(d["hyps"]):
        hp = _padd(_poly(hyp["lhs"]), _poly(hyp["rhs"]), -1)
        for mono in d["multipliers"]:
            mp = _pmul(_poly([[1, 1, mono]]), hp)
            for q in range(Dg):
                contrib.append({k: -(3 ** q) * v for k, v in mp.items()})
    monos = set(base)
    for c in contrib:
        monos |= set(c)
    den = 1
    for poly in [base] + contrib:
        for v in poly.values():
            den = den * v.denominator // _gcd(den, v.denominator)
    beg = BEG(n, note="E = den^2 * sum_m residual_m^2; zero iff exact certificate")
    for m in sorted(monos):
        coef = [int(c.get(m, 0) * den) for c in contrib]
        _add_square_of_linear(beg, coef, int(base.get(m, 0) * den), 1, squared_trits=False)
    return beg


def _gcd(a: int, b: int) -> int:
    while b:
        a, b = b, a % b
    return abs(a)


# --------------------------------------------------------------------------- dispatch
CHECK = {
    "noClashWithin": check_noClashWithin,
    "balancedWithin": check_balancedWithin,
    "hedgedWithin": check_hedgedWithin,
    "lincomb": check_lincomb,
}
COMPILE = {
    "noClashWithin": compile_noClashWithin,
    "balancedWithin": compile_balancedWithin,
    "hedgedWithin": compile_hedgedWithin,
    "lincomb": compile_lincomb,
}


def n_trits(inst: dict) -> int:
    d = inst["data"]
    t = inst["template"]
    if t == "noClashWithin":
        return d["n"]
    if t == "balancedWithin":
        return len(d["loads"])
    if t == "hedgedWithin":
        return len(d["factors"][0]["coef"])
    return len(d["hyps"]) * len(d["multipliers"]) * d["digits"]


def check(inst: dict, trits: Sequence[int]) -> dict:
    return CHECK[inst["template"]](inst, trits)


def compile_beg(inst: dict) -> BEG:
    return COMPILE[inst["template"]](inst)


def load(path: str) -> dict:
    with open(path) as f:
        inst = json.load(f)
    assert inst.get("schema") == SCHEMA, f"{path}: not a {SCHEMA} instance"
    assert inst["template"] in TEMPLATES
    return inst
