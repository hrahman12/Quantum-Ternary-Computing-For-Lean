#!/usr/bin/env python3
"""Build the qtl-math dataset end to end.

    python3 build.py            download (sha256-verified) -> extract -> solve -> write everything
    python3 build.py --check    rebuild in memory and compare with the committed files byte for
                                byte; exit 1 on any difference (nothing is written)
    python3 build.py --render   re-render README.md and croissant.json from the committed
                                stats.json, provenance.json and data/ (no raw data needed)

Inputs (raw/, git-ignored): Lean source files of Mathlib4 at pinned commits, fetched from
raw.githubusercontent.com and checked against the sha256 in SOURCES (also written to
provenance.json). Outputs: data/*.csv, data/source_certificates.jsonl, instances/*.json (schema
qtl.instance/v1), stats.json, provenance.json, croissant.json, LICENSE-mathlib.txt (a byte copy of
Mathlib's LICENSE) and README.md (rendered from card_template.md).

Determinism: the extractor is pure Python, polynomials are exact (Fraction), CP-SAT runs with
one worker, random_seed=0 and a deterministic time limit, JSON keys are sorted. The only
machine-dependent number is wall-clock time (SPEC section 3 asks for `reference.seconds`):
it is carried over from the committed instance file when a re-run reproduces the same solver
result, so a re-run over the committed package is byte-identical. A build from an empty package
(or with --fresh-timing) differs only in `seconds` and in the files that quote it or hash it.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import re
import statistics
import sys
import time
import urllib.request
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]  # quantum-lean/
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))
from qflux import core  # noqa: E402
import extract as X  # noqa: E402

RAW = HERE / "raw"
DATA = HERE / "data"
INST = HERE / "instances"
DATASET = "qtl-math"
RETRIEVED = "2026-11-30"
REPO_URL = "https://github.com/hrahman12/EE143-Silicon-Qubits"
REPO_BRANCH = "claude/cool-ramanujan-0gube4"  # the branch this package is developed on (no `main` branch exists)
DATASET_URL = f"{REPO_URL}/tree/{REPO_BRANCH}/quantum-lean/datasets/qtl-math"
LICENSE_COPY = "LICENSE-mathlib.txt"  # committed byte copy of Mathlib's LICENSE (Apache-2.0 section 4(a))

MATHLIB_REPO = "leanprover-community/mathlib4"
HEAD = "5780ca6d312a579165324de76d459a0a57651f4f"  # master, 2026-11-30T17:39:57Z (#46780)
HEAD_DATE = "2026-11-30T17:39:57+00:00"
V4230 = "37df177aaa770670452312393d4e84aaad56e7b6"  # tag v4.23.0, last stable release with MathlibTest/polyrith.lean
TAG_NOTE = ("v4.23.0 is the last stable release that contains MathlibTest/polyrith.lean; the pre-release v4.24.0-rc1 "
            "has a byte-identical copy. On 2026-11-30 the file returned HTTP 404 from raw.githubusercontent.com at "
            "v4.24.0-rc2, v4.24.0, v4.25.0, v4.26.0, v4.27.0, v4.28.0, v4.29.0 and master.")


def raw_url(commit, path):
    return f"https://raw.githubusercontent.com/{MATHLIB_REPO}/{commit}/{path}"


def blob_url(commit, path, a=None, b=None):
    u = f"https://github.com/{MATHLIB_REPO}/blob/{commit}/{path}"
    if a:
        u += f"#L{a}" + (f"-L{b}" if b and b != a else "")
    return u


# --- sources: every input file, pinned by commit and sha256 ----------------------------------
SOURCES = [
    {"id": "lct", "role": "data", "commit": HEAD, "path": "MathlibTest/Tactic/LinearCombination.lean",
     "sha256": "", "bytes": 20354, "mode": "lean4",
     "notes": "Mathlib's test file for the linear_combination tactic (532 lines). Every top-level example is scanned."},
    {"id": "lcdoc", "role": "data", "commit": HEAD, "path": "Mathlib/Tactic/LinearCombination.lean",
     "sha256": "", "bytes": 14630, "mode": "docstring",
     "anchor": "The `linear_combination` tactic attempts",
     "notes": "Implementation of linear_combination. Only the 'Example usage' code block of the tactic docstring is scanned."},
    {"id": "polyrith", "role": "data", "commit": V4230, "path": "MathlibTest/polyrith.lean",
     "sha256": "", "bytes": 26853, "mode": "polyrith_test",
     "stop_marker": "We comment the following tests",
     "notes": "Archived test file of the polyrith tactic at tag v4.23.0. " + TAG_NOTE + " In Mathlib 4 the file is entirely commented out (a Lean 3 port). Its `test_polyrith` blocks record, for each goal, a Sage reply (`sage_out`) and the final output string 'linear_combination ...' that polyrith's post-processing of that reply was expected to produce (`expected_out`); those expected outputs are the certificates used here. Only the part before the line 'We comment the following tests ...' holds recorded outputs; the rest repeats the goals with bare `polyrith` calls and is not scanned."},
    {"id": "grobner", "role": "data", "commit": HEAD, "path": "MathlibTest/Tactic/Grind/Grobner.lean",
     "sha256": "", "bytes": 4425, "mode": "lean4",
     "notes": "Current home of the polyrith goal shapes: 'This test file is adapted from the test file for polyrith, but uses the grobner tactic instead.' Scanned for completeness; grobner gives no certificate, so no example becomes an instance."},
    {"id": "timeout", "role": "data", "commit": HEAD, "path": "MathlibTest/TacticTimeout.lean",
     "sha256": "", "bytes": 3035, "mode": "goal_only",
     "notes": "Contains `theorem linear_combination_with_10_terms` (10 linear hypotheses over Int), proved in the file by nlinarith under a timeout check. The file gives no certificate; the reference certificate is CP-SAT's (certificate_source 'cp-sat')."},
    {"id": "polyrith-tactic", "role": "evidence", "commit": HEAD, "path": "Mathlib/Tactic/Polyrith.lean",
     "sha256": "", "bytes": 2139,
     "notes": "Documents that polyrith 'relied on an external Sage server which has been shut down' and now throws an error; its docstring describes the 'Try this: linear_combination ...' suggestion format."},
    {"id": "license", "role": "evidence", "commit": HEAD, "path": "LICENSE",
     "sha256": "", "bytes": 11357,
     "notes": "Apache License, Version 2.0, January 2004 (Mathlib's licence; source files say 'Released under Apache 2.0 license as described in the file LICENSE'). build.py copies it byte for byte to LICENSE-mathlib.txt, which is committed with the package. Mathlib has no NOTICE file at this commit (HTTP 404 on 2026-11-30)."},
    {"id": "citation", "role": "evidence", "commit": HEAD, "path": "CITATION.md",
     "sha256": "", "bytes": 677,
     "notes": "Mathlib's own citation request and BibTeX entry (quoted verbatim in the card)."},
]

SRC = {s["id"]: s for s in SOURCES}

# --- instance construction rules (quoted in the card) ----------------------------------------
MAX_TRITS = 64
MAX_DIGITS = 5  # coefficient range searched by CP-SAT for solver-certified goals: |c| <= 121
CPSAT_DET_LIMIT = 30.0
COUNT_CAP = 1000  # certificates counted up to this many
INFEASIBLE_MIN_TRITS = 12  # an infeasible rung is added only when the tightest feasible rung has >= 12 trits
TRIT_MEANING = {"-1": "balanced-ternary digit -1", "0": "balanced-ternary digit 0", "1": "balanced-ternary digit +1"}
FIELD_TAG = {"ℝ": "R"}  # the schema's `field`: R for real goals, Q otherwise (integer certificates hold in every commutative ring)
SOURCE_ORDER = ["lct", "lcdoc", "polyrith", "timeout", "grobner"]
CERT_SOURCE = {"lct": "mathlib", "lcdoc": "mathlib", "polyrith": "polyrith-recorded", "timeout": "cp-sat"}


# =========================================================================== utilities
def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def jdump(obj) -> bytes:
    return (json.dumps(obj, indent=1, sort_keys=True, ensure_ascii=False) + "\n").encode()


def csv_bytes(header, rows) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(header)
    for r in rows:
        w.writerow(r)
    return buf.getvalue().encode()


def raw_file(s) -> Path:
    return RAW / s["commit"][:12] / s["path"]


def load_provenance_hashes() -> dict:
    p = HERE / "provenance.json"
    if not p.exists():
        return {}
    return {s["id"]: (s["sha256"], s["bytes"]) for s in json.loads(p.read_text())["sources"]}


def download(verbose=True) -> dict:
    """Fetch every source into raw/ (if missing) and verify sha256 + size against provenance.json.
    Returns {id: text}."""
    known = load_provenance_hashes()
    out = {}
    for s in SOURCES:
        path = raw_file(s)
        url = raw_url(s["commit"], s["path"])
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            if verbose:
                print(f"  fetch {url}")
            with urllib.request.urlopen(url, timeout=120) as r:
                body = r.read()
            path.write_bytes(body)
        body = path.read_bytes()
        got = sha256_bytes(body)
        want = known.get(s["id"], (None, None))[0]
        if want and got != want:
            raise SystemExit(f"sha256 mismatch for {s['id']} ({path}): {got} != {want}")
        if len(body) != s["bytes"]:
            raise SystemExit(f"size mismatch for {s['id']}: {len(body)} != {s['bytes']}")
        s["sha256"] = got
        out[s["id"]] = body.decode("utf-8")
        s["copyright"] = copyright_line(out[s["id"]])
    return out


def copyright_line(text: str):
    """The `Copyright (c) ...` line of a Mathlib file header (first 10 lines), or None."""
    for ln in text.split("\n")[:10]:
        if ln.startswith("Copyright (c)"):
            return ln.strip()
    return None


# =========================================================================== scan
def scan(texts: dict) -> list[dict]:
    """Analyse every declaration of every data source. Returns records in source order."""
    recs = []
    for s in SOURCES:
        if s["role"] != "data":
            continue
        src = texts[s["id"]]
        mode = s["mode"]
        if mode == "docstring":
            blk, first = X.docstring_code_block(src, s["anchor"])
            decls = X.find_declarations(blk)
            for d in decls:
                d["line_start"] += first - 1
                d["line_end"] += first - 1
            style = "lean4"
        elif mode == "polyrith_test":
            code, _stop = X.uncomment_lean3_region(src, s["stop_marker"])
            decls = X.find_declarations(code)
            style = "polyrith_test"
        else:
            decls = X.find_declarations(src)
            style = mode
        for d in decls:
            r = X.analyse(d, style)
            r["source_id"] = s["id"]
            r["file"] = s["path"]
            r["commit"] = s["commit"]
            if mode == "goal_only" and r["status"] == "goal_only" and r.get("proof_kind") == "linear_combination":
                r["status"], r["reason"], r["reason_detail"] = "skip", "parse", "unexpected certificate"
            recs.append(r)
    return recs


def canon(p: dict, ren: dict) -> tuple:
    return tuple(sorted((tuple(sorted((ren[v], e) for v, e in m)), str(c)) for m, c in p.items()))


def problem_key(r) -> tuple:
    """Identity of a problem up to renaming variables (declaration order) and hypotheses."""
    ren = {v: f"v{i}" for i, v in enumerate(r["vars"])}
    g = canon(X.P_add(r["goal"]["lhs"], r["goal"]["rhs"], -1), ren)
    hs = tuple(sorted(canon(X.P_add(h["lhs"], h["rhs"], -1), ren) for h in r["hyps"]))
    return (r["exp"], g, hs)


def assign_families(recs):
    first = {}
    for r in recs:
        if r["status"] not in ("ok", "goal_only"):
            continue
        r["family"] = f"{r['source_id']}-l{r['line_start']:03d}"
        k = problem_key(r)
        if k in first:
            r["duplicate_of"] = first[k]["family"]
            r["status"] = "duplicate"
        else:
            first[k] = r
    return [r for r in recs if r["status"] in ("ok", "goal_only")]


# =========================================================================== polynomials <-> JSON
def poly_json(p: dict) -> list:
    """{monomial: Fraction} -> [[num, den, {var: exp}], ...] sorted (graded, then lexicographic)."""
    items = sorted(p.items(), key=lambda kv: (-sum(e for _, e in kv[0]), kv[0]))
    return [[c.numerator, c.denominator, {v: e for v, e in m}] for m, c in items]


def mono_key(mono: dict, order: list) -> tuple:
    return (sum(mono.values()), tuple(-mono.get(v, 0) for v in order))


def monomials_upto(vs: list, deg: int) -> list[dict]:
    out = [{}]
    frontier = [{}]
    for _ in range(deg):
        nxt = []
        for m in frontier:
            last = max((vs.index(v) for v in m), default=0)
            for i in range(last, len(vs)):
                mm = dict(m)
                mm[vs[i]] = mm.get(vs[i], 0) + 1
                nxt.append(mm)
        out += nxt
        frontier = nxt
    return sorted(out, key=lambda m: mono_key(m, vs))


def mtuple(m: dict) -> tuple:
    return tuple(sorted((v, e) for v, e in m.items() if e))


def digits_for(maxabs: int) -> int:
    d = 1
    while (3 ** d - 1) // 2 < maxabs:
        d += 1
    return d


def bt_encode(c: int, D: int) -> list[int]:
    out = []
    for _ in range(D):
        r = c % 3
        if r == 2:
            r = -1
        out.append(r)
        c = (c - r) // 3
    assert c == 0, "coefficient does not fit"
    return out


def encode(coeffs, D) -> list[int]:
    return [t for row in coeffs for c in row for t in bt_encode(c, D)]


def choose_multipliers(r, needed: list[dict], D: int, H: int):
    """All monomials of degree <= max(1, certificate degree) in the goal's (and the certificate's)
    variables, in graded order; if that exceeds MAX_TRITS, the needed ones plus the first decoys."""
    gvars = set()
    for side in (r["goal"]["lhs"], r["goal"]["rhs"]):
        for m in side:
            gvars |= {v for v, _ in m}
    for m in needed:
        gvars |= set(m)
    vs = [v for v in r["vars"] if v in gvars]
    deg = max([1] + [sum(m.values()) for m in needed])
    allm = monomials_upto(vs, deg)
    mmax = MAX_TRITS // (H * D)
    need_t = {mtuple(m) for m in needed}
    if len(need_t) > mmax:
        return None, vs, deg
    if len(allm) <= mmax:
        sel = allm
    else:
        dec = [m for m in allm if mtuple(m) not in need_t]
        keep = need_t | {mtuple(m) for m in dec[:mmax - len(need_t)]}
        sel = [m for m in allm if mtuple(m) in keep]
    return sel, vs, deg


# =========================================================================== CP-SAT reference
def solver_name():
    from ortools import __version__
    return f"OR-Tools CP-SAT {__version__} (num_workers=1, random_seed=0, max_deterministic_time={CPSAT_DET_LIMIT:g} per call)"


def linear_system(data):
    """Residual(μ) = L*base[μ] - sum_k c_k * A[k][μ], all integers. k runs over (hyp, multiplier)."""
    base = core._ppow(core._padd(core._poly(data["goal"]["lhs"]), core._poly(data["goal"]["rhs"]), -1), data.get("exp", 1))
    contrib = []
    for hyp in data["hyps"]:
        hp = core._padd(core._poly(hyp["lhs"]), core._poly(hyp["rhs"]), -1)
        for mono in data["multipliers"]:
            contrib.append(core._pmul(core._poly([[1, 1, mono]]), hp))
    monos = set(base)
    for c in contrib:
        monos |= set(c)
    L = 1
    for p in [base] + contrib:
        for v in p.values():
            L = L * v.denominator // core._gcd(L, v.denominator)
    monos = sorted(monos)
    b = [int(base.get(m, 0) * L) for m in monos]
    A = [[int(c.get(m, 0) * L) for m in monos] for c in contrib]
    return monos, b, A, L


def cpsat(data, bound: int, objective: str):
    """objective: 'linf' (min max|c|, s.t. residual = 0), 'count' (enumerate certificates),
    'terms' (min number of non-zero residual monomials), 'energy' (min sum residual^2 = BEG energy).
    Returns dict(status, value, coeffs, seconds, det_time)."""
    from ortools.sat.python import cp_model

    monos, b, A, L = linear_system(data)
    K = len(A)
    m = cp_model.CpModel()
    c = [m.NewIntVar(-bound, bound, f"c{k}") for k in range(K)]
    res = []
    for i in range(len(monos)):
        ub = abs(b[i]) + bound * sum(abs(A[k][i]) for k in range(K))
        r = m.NewIntVar(-ub, ub, f"r{i}")
        m.Add(r == b[i] - sum(A[k][i] * c[k] for k in range(K) if A[k][i]))
        res.append((r, ub))
    if objective in ("linf", "count"):
        for r, _ in res:
            m.Add(r == 0)
    if objective == "linf":
        t = m.NewIntVar(0, bound, "t")
        for x in c:
            m.Add(x <= t)
            m.Add(-x <= t)
        m.Minimize(t)
    elif objective == "terms":
        zs = []
        for i, (r, _) in enumerate(res):
            z = m.NewBoolVar(f"z{i}")
            m.Add(r == 0).OnlyEnforceIf(z.Not())
            zs.append(z)
        m.Minimize(sum(zs))
    elif objective == "energy":
        sq = []
        for i, (r, ub) in enumerate(res):
            s = m.NewIntVar(0, ub * ub, f"s{i}")
            m.AddMultiplicationEquality(s, [r, r])
            sq.append(s)
        m.Minimize(sum(sq))
    sol = cp_model.CpSolver()
    sol.parameters.num_workers = 1
    sol.parameters.random_seed = 0
    sol.parameters.max_deterministic_time = CPSAT_DET_LIMIT
    out = {}
    t0 = time.perf_counter()
    if objective == "count":
        sol.parameters.enumerate_all_solutions = True

        class CB(cp_model.CpSolverSolutionCallback):
            def __init__(self):
                super().__init__()
                self.n = 0

            def on_solution_callback(self):
                self.n += 1
                if self.n >= COUNT_CAP:
                    self.StopSearch()

        cb = CB()
        st = sol.Solve(m, cb)
        out["value"] = cb.n
        out["capped"] = cb.n >= COUNT_CAP
    else:
        st = sol.Solve(m)
    out["seconds"] = time.perf_counter() - t0
    out["status"] = sol.StatusName(st)
    out["det_time"] = round(sol.deterministic_time, 3)
    if objective != "count" and st in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        out["value"] = int(round(sol.ObjectiveValue()))
        out["bound"] = int(round(sol.BestObjectiveBound()))
        out["coeffs"] = [sol.Value(x) for x in c]
    return out


def reshape(flat, H, M):
    return [flat[j * M:(j + 1) * M] for j in range(H)]


# =========================================================================== instances
def lean_certificate(data, coeffs) -> str:
    """Render integer coefficients as a linear_combination call (what Lean would run). When the
    variables are ℕ cast into the equation's ring (data.ring says so), they are written `↑v`, as
    the Mathlib source does (`(↑b + 1) * h₁ + ↑r * h₂`)."""
    cast = "ℕ variables cast to" in data.get("ring", "")
    parts = []
    for hyp, row in zip(data["hyps"], coeffs):
        p = {tuple((("↑" + v) if cast else v, e) for v, e in mtuple(mono)): Fraction(cc)
             for mono, cc in zip(data["multipliers"], row) if cc}
        if not p:
            continue
        if len(p) == 1:  # one term: no parentheses (c * m * h, m * h, -h, ...)
            (mono, k), = p.items()
            body = X.mono_str(mono) if mono else ""
            mag = abs(k)
            factors = ([str(mag)] if mag != 1 or not body else []) + ([body] if body else [])
            term = ("-" if k < 0 else "") + (" * ".join(factors + [hyp["name"]]) if not (mag == 1 and not body)
                                             else hyp["name"])
        else:
            term = f"({X.poly_str(p)}) * {hyp['name']}"
        parts.append(term)
    s = " + ".join(parts) if parts else ""
    s = s.replace("+ -", "- ")
    e = data.get("exp", 1)
    head = "linear_combination" + (f" (exp := {e})" if e != 1 else "")
    return (head + " " + s).strip()


def family_data(r, multipliers, D):
    hyps = [{"name": h["name"], "lhs": poly_json(h["lhs"]), "rhs": poly_json(h["rhs"])} for h in r["hyps"]]
    return {
        "vars": r["vars"],
        "field": FIELD_TAG.get(r["carrier"], "Q"),
        "ring": r["ring"],
        "hyps": hyps,
        "goal": {"lhs": poly_json(r["goal"]["lhs"]), "rhs": poly_json(r["goal"]["rhs"])},
        "exp": r["exp"],
        "multipliers": [{v: e for v, e in sorted(m.items(), key=lambda kv: r["vars"].index(kv[0]))} for m in multipliers],
        "digits": D,
    }


def cert_matrix(r, multipliers):
    idx = {mtuple(m): i for i, m in enumerate(multipliers)}
    rows = []
    for h in r["hyps"]:
        row = [0] * len(multipliers)
        for mono, cval in r["certificate"].get(h["name"], {}).items():
            assert cval.denominator == 1
            row[idx[mono]] = int(cval)
        rows.append(row)
    return rows


def build_family(r, prev: dict):
    """All rungs of one family -> list of instance dicts."""
    H = len(r["hyps"])
    fam = r["family"]
    src = r["source_id"]
    cert_source = CERT_SOURCE[src]
    if r["certificate"] is not None:
        needed = sorted({mono for p in r["certificate"].values() for mono in p}, key=lambda t: t)
        needed = [dict(m) for m in needed]
        maxabs = max([abs(int(v)) for p in r["certificate"].values() for v in p.values()] + [0])
        Dm = digits_for(maxabs)
        mults, gvars, deg = choose_multipliers(r, needed, Dm, H)
        if mults is None:
            raise X.Skip("too_many_trits", fam)
        mcoeffs = cert_matrix(r, mults)
        data = family_data(r, mults, Dm)
        # independent re-check of the parsed certificate before anything else
        w = encode(mcoeffs, Dm)
        chk = core.check_lincomb({"data": data}, w)
        assert chk["valid"], f"{fam}: Mathlib certificate fails core.check_lincomb ({chk})"
        lin = cpsat(data, (3 ** Dm - 1) // 2, "linf")
    else:
        # goal-only: CP-SAT looks for a certificate over degree-<=1 multipliers, widening digits
        lin = None
        for D in range(1, MAX_DIGITS + 1):
            mults, gvars, deg = choose_multipliers(r, [], D, H)
            data = family_data(r, mults, D)
            lin = cpsat(data, (3 ** D - 1) // 2, "linf")
            if lin["status"] == "OPTIMAL":
                break
        assert lin["status"] == "OPTIMAL", f"{fam}: no certificate found"
        Dm, mcoeffs = None, None
    M = len(mults)
    assert lin["status"] == "OPTIMAL" and lin["value"] == lin["bound"]
    lstar = lin["value"]
    Dstar = digits_for(lstar)
    opt_coeffs = reshape(lin["coeffs"], H, M)
    rungs = []
    if Dm is not None:
        rungs.append(("mathlib", Dm, mcoeffs, cert_source))
        if Dstar < Dm:
            rungs.append(("opt", Dstar, opt_coeffs, "cp-sat"))
    else:
        rungs.append(("opt", Dstar, opt_coeffs, "cp-sat"))
    main_trits = H * M * rungs[-1][1]
    if Dstar >= 2 and main_trits >= INFEASIBLE_MIN_TRITS:
        rungs.append(("infeasible", Dstar - 1, None, None))
    out = []
    for rung, D, coeffs, wsrc in rungs:
        data = family_data(r, mults, D)
        B = (3 ** D - 1) // 2
        inst = {
            "schema": core.SCHEMA,
            "id": f"math/{fam}-{rung}",
            "template": "lincomb",
            "domain": "math",
            "trit_meaning": TRIT_MEANING,
            "units": {"coefficients": "integers, one balanced-ternary number of `digits` trits per (hypothesis, multiplier), least significant digit first"},
            "data": data,
        }
        n = core.n_trits(inst)
        assert n <= MAX_TRITS
        ref = {"method": "cp-sat", "solver": solver_name(), "digits_bound": B,
               "min_max_coef": lstar, "min_digits": Dstar}
        cnt = cpsat(data, B, "count")
        ref["n_certificates"] = cnt["value"]
        ref["n_certificates_capped"] = cnt["capped"]
        if coeffs is not None:
            w = encode(coeffs, D)
            chk = core.check_lincomb(inst, w)
            assert chk["valid"] and chk["coefficients"] == coeffs, (fam, rung, chk)
            energy = core.compile_beg(inst).energy(w)
            assert energy == 0
            feas = cpsat(data, B, "linf")
            assert feas["status"] == "OPTIMAL" and feas["value"] == lstar, (fam, rung, feas)
            ref.update({
                "feasible": True, "status": "OPTIMAL", "optimal": True, "value": 0, "lower_bound": 0,
                "witness": w, "witness_source": wsrc, "coefficients": coeffs,
                "max_coef": max([abs(x) for row in coeffs for x in row] + [0]),
                "energy": energy, "lean_certificate": lean_certificate(data, coeffs),
                "seconds": round(feas["seconds"], 3), "deterministic_time": feas["det_time"],
                "notes": (f"value = number of non-zero residual monomials of the witness (0: exact certificate). "
                          f"The witness is {'Mathlib' if wsrc == 'mathlib' else ('polyrith' if wsrc == 'polyrith-recorded' else 'CP-SAT')}'s certificate; "
                          f"CP-SAT proved that the smallest possible max |coefficient| with these multipliers is {lstar} "
                          f"({Dstar} digit{'s' if Dstar > 1 else ''}), and counted "
                          f"{cnt['value']}{'+' if cnt['capped'] else ''} certificate(s) within |c| <= {B}."),
            })
        else:
            feas = cpsat(data, B, "linf")
            assert feas["status"] == "INFEASIBLE", (fam, feas)
            terms = cpsat(data, B, "terms")
            en = cpsat(data, B, "energy")
            assert terms["status"] == "OPTIMAL" and en["status"] == "OPTIMAL", (fam, terms, en)
            # the optimisers' assignments are real trit vectors: re-evaluate them with core
            wt = encode(reshape(terms["coeffs"], H, M), D)
            we = encode(reshape(en["coeffs"], H, M), D)
            assert core.check_lincomb(inst, wt)["metric"] == terms["value"] >= 1
            assert core.compile_beg(inst).energy(we) == en["value"] > 0
            ref.update({
                "feasible": False, "status": "INFEASIBLE", "optimal": True,
                "value": terms["value"], "lower_bound": terms["value"], "min_energy": en["value"],
                "proof": f"CP-SAT returned INFEASIBLE for: exists integers c[j][m] in [-{B}, {B}] with (goal)^exp = sum c[j][m] * m * hyp_j",
                "seconds": round(feas["seconds"] + terms["seconds"] + en["seconds"], 3),
                "deterministic_time": round(feas["det_time"] + terms["det_time"] + en["det_time"], 3),
                "notes": (f"No certificate has all coefficients within +-{B} ({D} digit{'s' if D > 1 else ''}): "
                          f"the smallest achievable max |coefficient| is {lstar}. value = lower_bound = the minimum number "
                          f"of non-zero residual monomials over all trit assignments; min_energy = the minimum compiled BEG "
                          f"energy (both proven optimal by CP-SAT)."),
            })
        lean_cert = r.get("certificate_line")
        prov = {
            "dataset": DATASET, "family": fam, "rung": rung, "source": "Mathlib4",
            "source_id": src, "file": r["file"], "commit": r["commit"],
            "lines": [r["line_start"], r["line_end"]],
            "url": blob_url(r["commit"], r["file"], r["line_start"], r["line_end"]),
            "lean_source": r["lean_source"],
            "goal_text": r["goal_text"],
            "hyps_text": [h["text"] for h in r["hyps"]],
            "mathlib_certificate": lean_cert,
            "certificate_source": cert_source,
            "ring": r["ring"], "flags": r["flags"],
            "duplicates": r.get("dups", []),
            "licence": "Apache-2.0",
            "licence_file": LICENSE_COPY,
            "copyright": SRC[src].get("copyright"),
            "multiplier_rule": (f"all monomials of degree <= {deg} in the goal's and certificate's variables "
                                f"({', '.join(gvars) if gvars else 'none'}), graded order; capped at {MAX_TRITS} trits "
                                f"by keeping the certificate's monomials and the first decoys"),
            "digits_rule": {"mathlib": "fewest digits that hold the source certificate",
                            "opt": "fewest digits that hold any certificate (CP-SAT min max |c|)",
                            "infeasible": "one digit fewer than the proven minimum"}[rung],
        }
        if src == "polyrith":
            prov["note"] = ("Expected polyrith output (`expected_out` of a Lean 3 `test_polyrith` call, computed by "
                            "polyrith from a recorded Sage reply) in the archived, commented-out polyrith test at Mathlib "
                            "tag v4.23.0; lean_source is that test block with the leading `--` comment markers removed.")
        if src == "timeout":
            prov["note"] = ("The source proves this theorem with nlinarith (under check_timeouts) and gives no "
                            "certificate; the reference certificate is CP-SAT's.")
        inst["provenance"] = prov
        inst["reference"] = ref
        hyp_names = ", ".join(h["name"] for h in r["hyps"])
        inst["title"] = (f"{r['goal_text']} from {hyp_names} over {r['ring']}"
                         + (f", exp {r['exp']}" if r['exp'] != 1 else "")
                         + f" ({r['file'].split('/')[-1]}:{r['line_start']}); {rung}: {D} digit{'s' if D > 1 else ''}, "
                         + f"{n} trits" + ("" if ref["feasible"] else ", proven infeasible"))
        keep_timing(inst, prev)
        out.append(inst)
    return out


def source_certificate_record(r) -> dict:
    """Encode ONE declaration's own certificate against its OWN hypotheses and goal (its own variable
    and hypothesis names) and require `core.check_lincomb` to accept it. Used for every declaration
    with a source certificate: family representatives and duplicates alike. Multipliers are exactly
    the monomials the certificate uses (graded order; the constant monomial when it uses none), and
    digits the fewest that hold its largest coefficient."""
    needed = sorted({mono for p in r["certificate"].values() for mono in p}, key=lambda t: mono_key(dict(t), r["vars"]))
    mults = [dict(t) for t in needed] or [{}]
    maxabs = max([abs(int(v)) for p in r["certificate"].values() for v in p.values()] + [0])
    D = digits_for(maxabs)
    data = family_data(r, mults, D)
    coeffs = cert_matrix(r, mults)
    w = encode(coeffs, D)
    chk = core.check_lincomb({"data": data}, w)
    who = f"{r['source_id']}:{r['line_start']}"
    assert chk["valid"] and chk["metric"] == 0 and chk["coefficients"] == coeffs, \
        f"{who}: source certificate fails core.check_lincomb ({chk})"
    status = {"ok": "instance", "duplicate": "duplicate"}[r["status"]]
    return {
        "declaration": f"{r['source_id']}-l{r['line_start']:03d}", "source_id": r["source_id"], "file": r["file"],
        "commit": r["commit"], "lines": [r["line_start"], r["line_end"]],
        "url": blob_url(r["commit"], r["file"], r["line_start"], r["line_end"]),
        "status": status, "family": r["family"] if status == "instance" else r["duplicate_of"],
        "certificate_source": CERT_SOURCE[r["source_id"]], "mathlib_certificate": r["certificate_line"],
        "goal_text": r["goal_text"], "hyps_text": [h["text"] for h in r["hyps"]], "flags": r["flags"],
        "data": data, "witness": w, "coefficients": coeffs,
        "check": {"checker": "qflux.core.check_lincomb", "valid": chk["valid"], "metric": chk["metric"]},
    }


def jsonl_bytes(rows) -> bytes:
    return "".join(json.dumps(x, sort_keys=True, ensure_ascii=False) + "\n" for x in rows).encode()


def keep_timing(inst, prev):
    old = prev.get(inst["id"])
    if not old:
        return
    a = {k: v for k, v in inst["reference"].items() if k not in ("seconds",)}
    b = {k: v for k, v in old["reference"].items() if k not in ("seconds",)}
    if a == b and inst["data"] == old["data"]:
        inst["reference"]["seconds"] = old["reference"]["seconds"]


# =========================================================================== tables + stats
DECL_HEADER = ["source_id", "file", "line_start", "line_end", "kind", "name", "proof_kind", "status", "reason",
               "family", "duplicate_of", "ring", "n_hyps", "exp", "goal", "certificate"]


def decl_rows(recs):
    rows = []
    for r in recs:
        rows.append([r["source_id"], r["file"], r["line_start"], r["line_end"], r.get("kind", ""), r.get("name", ""),
                     r.get("proof_kind", ""),
                     {"ok": "instance", "goal_only": "instance", "duplicate": "duplicate", "skip": "skipped"}[r["status"]],
                     r.get("reason", ""), r.get("family", "") if r["status"] != "duplicate" else "",
                     r.get("duplicate_of", ""), r.get("ring", ""), len(r["hyps"]) if "hyps" in r else "",
                     r.get("exp", "") if "hyps" in r else "", r.get("goal_text", ""), r.get("certificate_line") or ""])
    return rows


def cert_rows(insts):
    rows = []
    for inst in insts:
        ref = inst["reference"]
        if not ref["feasible"]:
            continue
        d = inst["data"]
        for j, (hyp, row) in enumerate(zip(d["hyps"], ref["coefficients"])):
            for mono, c in zip(d["multipliers"], row):
                if c:
                    rows.append([inst["id"], ref["witness_source"], j, hyp["name"], X.mono_str(mtuple(mono)), c])
    return rows


INDEX_HEADER = ["id", "file", "sha256", "family", "rung", "source_id", "ring", "n_trits", "n_hyps", "n_multipliers",
                "digits", "exp", "feasible", "status", "max_coef", "min_max_coef", "n_certificates", "value", "min_energy"]


def index_rows(insts, files):
    rows = []
    for inst in insts:
        d, ref, p = inst["data"], inst["reference"], inst["provenance"]
        fn = f"instances/{inst['id'].split('/', 1)[1]}.json"
        rows.append([inst["id"], fn, sha256_bytes(files[fn]), p["family"], p["rung"], p["source_id"], d["ring"],
                     core.n_trits(inst), len(d["hyps"]), len(d["multipliers"]), d["digits"], d["exp"],
                     int(ref["feasible"]), ref["status"], ref.get("max_coef", ""), ref["min_max_coef"],
                     str(ref["n_certificates"]) + ("+" if ref["n_certificates_capped"] else ""), ref["value"],
                     ref.get("min_energy", 0)])
    return rows


def make_stats(recs, insts, src_certs):
    from collections import Counter, OrderedDict

    per = OrderedDict()
    for s in SOURCES:
        if s["role"] != "data":
            continue
        rs = [r for r in recs if r["source_id"] == s["id"]]
        per[s["id"]] = {
            "file": s["path"], "commit": s["commit"],
            "declarations": len(rs),
            "with_certificate": sum(1 for r in rs if r["status"] in ("ok", "duplicate") and r.get("certificate") is not None),
            "goal_only": sum(1 for r in rs if r["status"] == "goal_only"),
            "families": sum(1 for r in rs if r["status"] in ("ok", "goal_only")),
            "duplicates": sum(1 for r in rs if r["status"] == "duplicate"),
            "skipped": sum(1 for r in rs if r["status"] == "skip"),
            "skip_reasons": dict(sorted(Counter(r["reason"] for r in rs if r["status"] == "skip").items())),
        }
    reasons = Counter(r["reason"] for r in recs if r["status"] == "skip")
    trits = [core.n_trits(i) for i in insts]
    rung_counts = Counter(i["provenance"]["rung"] for i in insts)
    fams = OrderedDict()
    for inst in insts:
        p, d, ref = inst["provenance"], inst["data"], inst["reference"]
        f = fams.setdefault(p["family"], {
            "source_id": p["source_id"], "lines": p["lines"], "ring": d["ring"], "n_hyps": len(d["hyps"]),
            "n_multipliers": len(d["multipliers"]), "exp": d["exp"], "certificate_source": p["certificate_source"],
            "min_max_coef": ref["min_max_coef"], "min_digits": ref["min_digits"], "rungs": {},
            "duplicates": len(p["duplicates"]),
        })
        f["rungs"][p["rung"]] = {"digits": d["digits"], "n_trits": core.n_trits(inst), "feasible": ref["feasible"]}
    rows = []
    for inst in insts:
        d, ref, p = inst["data"], inst["reference"], inst["provenance"]
        rows.append({
            "id": inst["id"], "family": p["family"], "rung": p["rung"], "source_id": p["source_id"],
            "file": p["file"], "line": p["lines"][0], "ring": d["ring"], "goal": p["goal_text"],
            "n_trits": core.n_trits(inst), "n_hyps": len(d["hyps"]), "n_multipliers": len(d["multipliers"]),
            "digits": d["digits"], "exp": d["exp"], "feasible": ref["feasible"], "status": ref["status"],
            "optimal": ref["optimal"], "value": ref["value"], "lower_bound": ref["lower_bound"],
            "max_coef": ref.get("max_coef"), "min_max_coef": ref["min_max_coef"],
            "n_certificates": ref["n_certificates"], "n_certificates_capped": ref["n_certificates_capped"],
            "min_energy": ref.get("min_energy", 0), "seconds": ref["seconds"],
            "witness_source": ref.get("witness_source"), "certificate_source": p["certificate_source"],
            "lean_certificate": ref.get("lean_certificate"), "mathlib_certificate": p["mathlib_certificate"],
        })
    stats = {
        "dataset": DATASET, "retrieved": RETRIEVED,
        "mathlib": {"repo": MATHLIB_REPO, "head_commit": HEAD, "head_date": HEAD_DATE, "v4_23_0_commit": V4230},
        "sources": per,
        "counts": {
            "declarations": len(recs),
            "with_certificate": sum(v["with_certificate"] for v in per.values()),
            "goal_only": sum(v["goal_only"] for v in per.values()),
            "families": len(fams),
            "duplicates": sum(v["duplicates"] for v in per.values()),
            "skipped": sum(v["skipped"] for v in per.values()),
            "instances": len(insts),
            "feasible": sum(1 for i in insts if i["reference"]["feasible"]),
            "infeasible": sum(1 for i in insts if not i["reference"]["feasible"]),
            "rungs": dict(sorted(rung_counts.items())),
            "families_by_certificate_source": dict(sorted(Counter(f["certificate_source"] for f in fams.values()).items())),
            "mathlib_not_minimal": sum(1 for i in insts if i["provenance"]["rung"] == "opt" and "mathlib" in fams[i["provenance"]["family"]]["rungs"]),
            "families_with_unique_certificate": sum(
                1 for i in insts if i["reference"]["feasible"] and i["reference"]["n_certificates"] == 1
                and i["provenance"]["rung"] == ("opt" if i["provenance"]["certificate_source"] == "cp-sat" else "mathlib")),
        },
        "source_certificates": {
            "file": "data/source_certificates.jsonl", "checker": "qflux.core.check_lincomb",
            "checked": len(src_certs), "valid": sum(1 for x in src_certs if x["check"]["valid"]),
            "by_status": dict(sorted(Counter(x["status"] for x in src_certs).items())),
            "by_certificate_source": dict(sorted(Counter(x["certificate_source"] for x in src_certs).items())),
            "by_certificate_source_and_status": {
                k: dict(sorted(Counter(x["status"] for x in src_certs if x["certificate_source"] == k).items()))
                for k in sorted({x["certificate_source"] for x in src_certs})},
        },
        "skip_reasons": {k: {"count": reasons[k], "meaning": X.REASONS[k],
                             "by_source": dict(Counter(r["source_id"] for r in recs
                                                       if r["status"] == "skip" and r["reason"] == k))}
                         for k in sorted(reasons)},
        "trits": {"min": min(trits), "max": max(trits), "median": statistics.median(trits), "total": sum(trits)},
        "families": fams,
        "instances": rows,
        "solver": solver_name(),
    }
    return stats


# =========================================================================== provenance, croissant, card
def provenance_obj():
    srcs = []
    for s in SOURCES:
        srcs.append({
            "id": s["id"], "role": s["role"], "file": str(raw_file(s).relative_to(HERE)),
            "url": raw_url(s["commit"], s["path"]), "repository_path": s["path"], "commit": s["commit"],
            "sha256": s["sha256"], "bytes": s["bytes"], "retrieved": RETRIEVED,
            "licence": "Apache-2.0" if s["id"] != "license" else "n/a (licence text)",
            "licence_evidence": (f"{LICENSE_COPY} (committed byte copy of Mathlib's LICENSE at {HEAD[:12]}, "
                                 f"Apache License, Version 2.0, sha256 {SRC['license']['sha256']})"),
            "copyright": s.get("copyright"),
            "notes": s["notes"],
        })
    return {
        "dataset": DATASET, "retrieved": RETRIEVED,
        "notes": ("All inputs are files of the Mathlib4 repository (github.com/leanprover-community/mathlib4, Apache-2.0) "
                  f"at two pinned commits: master {HEAD} ({HEAD_DATE}, obtained on {RETRIEVED} with "
                  "'git clone --depth 1 --filter=blob:none --sparse' and a sparse checkout of MathlibTest and "
                  "Mathlib/Tactic/{Polyrith,LinearCombination}*), and tag v4.23.0 = "
                  f"{V4230}. " + TAG_NOTE + " build.py fetches each file from raw.githubusercontent.com at "
                  "its pinned commit into raw/<commit[:12]>/<path> (git-ignored) and stops on any sha256 or size mismatch. "
                  f"Mathlib's LICENSE is copied byte for byte to {LICENSE_COPY}, which is committed with the package."),
        "sources": srcs,
    }


CTX = {
    "@language": "en", "@vocab": "https://schema.org/", "sc": "https://schema.org/",
    "cr": "http://mlcommons.org/croissant/", "dct": "http://purl.org/dc/terms/",
    "rai": "http://mlcommons.org/croissant/RAI/",
    "citeAs": "cr:citeAs", "column": "cr:column", "conformsTo": "dct:conformsTo",
    "equivalentProperty": "cr:equivalentProperty",
    "data": {"@id": "cr:data", "@type": "@json"}, "dataType": {"@id": "cr:dataType", "@type": "@vocab"},
    "examples": {"@id": "cr:examples", "@type": "@json"}, "extract": "cr:extract", "field": "cr:field",
    "fileObject": "cr:fileObject", "fileProperty": "cr:fileProperty", "fileSet": "cr:fileSet",
    "format": "cr:format", "includes": "cr:includes", "isLiveDataset": "cr:isLiveDataset",
    "jsonPath": "cr:jsonPath", "key": "cr:key", "md5": "cr:md5", "parentField": "cr:parentField",
    "path": "cr:path", "recordSet": "cr:recordSet", "references": "cr:references", "regex": "cr:regex",
    "repeated": "cr:repeated", "replace": "cr:replace", "samplingRate": "cr:samplingRate",
    "separator": "cr:separator", "source": "cr:source", "subField": "cr:subField", "transform": "cr:transform",
}

CSV_FILES = [
    ("declarations", "data/declarations.csv", "Every top-level example/theorem scanned in the Mathlib source files, with its status (instance / duplicate / skipped) and the reason for skipping."),
    ("certificates", "data/certificates.csv", "The integer certificate of every feasible instance, one row per non-zero coefficient (instance, hypothesis, multiplier monomial, coefficient)."),
    ("instances-index", "data/instances_index.csv", "One row per instance file: size, digits, feasibility, solver results and the file's sha256."),
]
FIELD_DOCS = {
    "declarations": {
        "source_id": ("sc:Text", "Source file key (lct, lcdoc, polyrith, timeout, grobner)."),
        "file": ("sc:Text", "Path in the Mathlib4 repository."),
        "line_start": ("sc:Integer", "First line of the declaration (1-based)."),
        "line_end": ("sc:Integer", "Last line of the declaration."),
        "kind": ("sc:Text", "example / theorem."),
        "proof_kind": ("sc:Text", "linear_combination, polyrith_test, grobner, nlinarith or other."),
        "status": ("sc:Text", "instance, duplicate or skipped."),
        "reason": ("sc:Text", "Skip reason key (see the card)."),
        "family": ("sc:Text", "Instance family id when status = instance."),
        "duplicate_of": ("sc:Text", "Family this declaration duplicates (same polynomials up to renaming)."),
        "ring": ("sc:Text", "Carrier type as stated in Lean."),
        "goal": ("sc:Text", "Goal as written in the source."),
        "certificate": ("sc:Text", "The source's linear_combination call(s)."),
    },
    "certificates": {
        "id": ("sc:Text", "Instance id."),
        "witness_source": ("sc:Text", "mathlib, polyrith-recorded or cp-sat."),
        "hyp_index": ("sc:Integer", "0-based hypothesis position."),
        "hyp": ("sc:Text", "Hypothesis name."),
        "multiplier": ("sc:Text", "Multiplier monomial."),
        "coefficient": ("sc:Integer", "Integer coefficient."),
    },
    "instances-index": {
        "id": ("sc:Text", "Instance id."),
        "file": ("sc:Text", "Instance file path."),
        "sha256": ("sc:Text", "sha256 of the instance file."),
        "family": ("sc:Text", "Family id: <source>-l<line>."),
        "rung": ("sc:Text", "mathlib, opt or infeasible."),
        "n_trits": ("sc:Integer", "hyps x multipliers x digits."),
        "digits": ("sc:Integer", "Balanced-ternary digits per coefficient."),
        "exp": ("sc:Integer", "Goal exponent (linear_combination (exp := n))."),
        "feasible": ("sc:Integer", "1 if an exact certificate fits the digit budget."),
        "status": ("sc:Text", "CP-SAT status deciding the rung."),
        "min_max_coef": ("sc:Integer", "Smallest achievable max |coefficient| (CP-SAT, proven)."),
        "value": ("sc:Integer", "Minimum number of non-zero residual monomials (0 when feasible)."),
        "min_energy": ("sc:Integer", "Minimum compiled BEG energy (0 when feasible)."),
    },
}
SRC_CERT_FIELDS = [
    ("declaration", "sc:Text", "$.declaration", "Declaration id: <source>-l<line>."),
    ("status", "sc:Text", "$.status", "instance (family representative) or duplicate."),
    ("family", "sc:Text", "$.family", "Family this declaration belongs to."),
    ("certificate_source", "sc:Text", "$.certificate_source", "mathlib or polyrith-recorded."),
    ("mathlib_certificate", "sc:Text", "$.mathlib_certificate", "The source's linear_combination call(s)."),
    ("digits", "sc:Integer", "$.data.digits", "Balanced-ternary digits per coefficient."),
    ("valid", "sc:Boolean", "$.check.valid", "qflux.core.check_lincomb accepted the encoded certificate."),
]
INST_FIELDS = [
    ("id", "sc:Text", "$.id"), ("title", "sc:Text", "$.title"), ("exp", "sc:Integer", "$.data.exp"),
    ("digits", "sc:Integer", "$.data.digits"), ("ring", "sc:Text", "$.data.ring"),
    ("feasible", "sc:Boolean", "$.reference.feasible"), ("lean_source", "sc:Text", "$.provenance.lean_source"),
    ("mathlib_certificate", "sc:Text", "$.provenance.mathlib_certificate"),
    ("certificate_source", "sc:Text", "$.provenance.certificate_source"),
    ("status", "sc:Text", "$.reference.status"), ("min_max_coef", "sc:Integer", "$.reference.min_max_coef"),
]


def croissant_obj(stats, files):
    prov = provenance_obj()
    dist = []
    for s in prov["sources"]:
        if s["role"] != "data":
            continue
        dist.append({"@type": "cr:FileObject", "@id": "src-" + s["id"], "name": "src-" + s["id"],
                     "description": s["notes"], "contentUrl": s["url"], "contentSize": f"{s['bytes']} B",
                     "encodingFormat": "text/plain", "sha256": s["sha256"]})
    for fid, rel, desc in CSV_FILES:
        dist.append({"@type": "cr:FileObject", "@id": "file-" + fid, "name": rel, "description": desc, "contentUrl": rel,
                     "contentSize": f"{len(files[rel])} B", "encodingFormat": "text/csv",
                     "sha256": sha256_bytes(files[rel])})
    rel = "data/source_certificates.jsonl"
    dist.append({"@type": "cr:FileObject", "@id": "file-source-certificates", "name": rel,
                 "description": ("Every source certificate (family representatives and duplicates), encoded against its "
                                 "own declaration's hypotheses and goal, with the core.check_lincomb result."),
                 "contentUrl": rel, "contentSize": f"{len(files[rel])} B", "encodingFormat": "application/jsonlines",
                 "sha256": sha256_bytes(files[rel])})
    dist.append({"@type": "cr:FileObject", "@id": "file-license-mathlib", "name": LICENSE_COPY,
                 "description": "Byte copy of Mathlib's LICENSE (Apache License, Version 2.0) at the pinned commit.",
                 "contentUrl": LICENSE_COPY, "contentSize": f"{len(files[LICENSE_COPY])} B",
                 "encodingFormat": "text/plain", "sha256": sha256_bytes(files[LICENSE_COPY])})
    dist.append({"@type": "cr:FileSet", "@id": "instance-files", "name": "instances",
                 "description": "qtl.instance/v1 JSON files (template lincomb).", "encodingFormat": "application/json",
                 "includes": "instances/*.json"})
    rsets = []
    for fid, rel, desc in CSV_FILES:
        header = files[rel].decode().split("\n", 1)[0].split(",")
        flds = []
        for col, (dt, d) in FIELD_DOCS[fid].items():
            assert col in header, (rel, col)
            flds.append({"@type": "cr:Field", "@id": f"{fid}/{col}", "name": col, "description": d, "dataType": dt,
                         "source": {"fileObject": {"@id": "file-" + fid}, "extract": {"column": col}}})
        rsets.append({"@type": "cr:RecordSet", "@id": fid, "name": fid, "description": desc, "field": flds})
    rsets.append({"@type": "cr:RecordSet", "@id": "source-certificates", "name": "source-certificates",
                  "description": "One record per declaration with a source certificate (data/source_certificates.jsonl).",
                  "field": [{"@type": "cr:Field", "@id": f"source-certificates/{n}", "name": n, "description": d,
                             "dataType": dt, "source": {"fileObject": {"@id": "file-source-certificates"},
                                                        "extract": {"jsonPath": jp}}}
                            for n, dt, jp, d in SRC_CERT_FIELDS]})
    rsets.append({"@type": "cr:RecordSet", "@id": "instances", "name": "instances",
                  "description": "One record per instance file.",
                  "field": [{"@type": "cr:Field", "@id": f"instances/{n}", "name": n, "dataType": dt,
                             "source": {"fileSet": {"@id": "instance-files"}, "extract": {"jsonPath": jp}}}
                            for n, dt, jp in INST_FIELDS]})
    c = stats["counts"]
    return {
        "@context": CTX, "@type": "sc:Dataset", "conformsTo": "http://mlcommons.org/croissant/1.0",
        "name": "qtl-math",
        "alternateName": "QTL Math: linear-combination certificate instances from Mathlib's own tests",
        "description": (f"Exact polynomial-certificate search instances (Quantum Ternary Computing for Lean, template lincomb: "
                         f"trits are balanced-ternary digits of the integer coefficients c in (goal)^exp = sum c * m * hyp). "
                         f"{c['families']} distinct goals from {c['declarations']} declarations scanned in Mathlib4's "
                         f"linear_combination / polyrith tests; {c['instances']} instances on a digit-budget ladder from "
                         f"the source certificate to the CP-SAT-proven minimum and one proven-infeasible rung."),
        "license": "https://www.apache.org/licenses/LICENSE-2.0",
        "url": DATASET_URL, "version": "1.0.0", "datePublished": RETRIEVED,
        "creator": {"@type": "sc:Organization", "name": "Quantum LEAN project"},
        "citeAs": cite_as(),
        "isBasedOn": [raw_url(s["commit"], s["path"]) for s in SOURCES if s["role"] == "data"],
        "keywords": ["lean4", "mathlib", "linear_combination", "polyrith", "polynomial identity", "certificate",
                     "ternary", "cp-sat", "quantum-lean"],
        "distribution": dist, "recordSet": rsets,
    }


def mathlib_bibtex() -> str:
    """The BibTeX entry of Mathlib's CITATION.md at HEAD, verbatim (from raw/ or, without raw/, the card)."""
    path = raw_file(SRC["citation"])
    text = path.read_text() if path.exists() else (HERE / "README.md").read_text()
    return re.search(r"```bibtex\n(.*?)```", text, re.S).group(1).rstrip("\n")


def cite_as() -> str:
    """BibTeX: this package (@misc), then the original source exactly as Mathlib asks to be cited."""
    pkg = ("@misc{qtl_math,\n"
           "  title  = {{QTL Math}: linear-combination certificate instances from {Mathlib}'s own tests},\n"
           "  author = {{Quantum LEAN project}},\n"
           f"  year   = {{{RETRIEVED[:4]}}},\n"
           f"  url    = {{{DATASET_URL}}},\n"
           f"  note   = {{Dataset package built {RETRIEVED} from leanprover-community/mathlib4 at commits {HEAD[:12]} "
           f"and {V4230[:12]} (tag v4.23.0), Apache-2.0}}\n"
           "}")
    return pkg + "\n\n" + mathlib_bibtex()


def render_card(stats, prov):
    tpl = (HERE / "card_template.md").read_text()
    c = stats["counts"]
    sc = stats["source_certificates"]
    sub = {
        "N_DECL": c["declarations"], "N_CERT": c["with_certificate"], "N_FAM": c["families"],
        "N_DUP": c["duplicates"], "N_SKIP": c["skipped"], "N_INST": c["instances"], "N_FEAS": c["feasible"],
        "N_INFEAS": c["infeasible"], "TRITS_MIN": stats["trits"]["min"], "TRITS_MAX": stats["trits"]["max"],
        "TRITS_MED": fmt_num(stats["trits"]["median"]), "HEAD": HEAD, "HEAD12": HEAD[:12], "HEAD_DATE": HEAD_DATE,
        "V4230": V4230, "V423012": V4230[:12], "SOLVER": stats["solver"], "RETRIEVED": RETRIEVED,
        "N_MATHLIB_FAM": c["families_by_certificate_source"].get("mathlib", 0),
        "N_POLY_FAM": c["families_by_certificate_source"].get("polyrith-recorded", 0),
        "N_CPSAT_FAM": c["families_by_certificate_source"].get("cp-sat", 0),
        "N_RUNG_MATHLIB": c["rungs"].get("mathlib", 0), "N_RUNG_OPT": c["rungs"].get("opt", 0),
        "N_RUNG_INF": c["rungs"].get("infeasible", 0), "N_NOTMIN": c["mathlib_not_minimal"],
        "MAX_TRITS": MAX_TRITS, "COUNT_CAP": COUNT_CAP, "INF_MIN": INFEASIBLE_MIN_TRITS,
        "N_FILES": len(prov["sources"]),
        "N_DATA_FILES": sum(1 for x in prov["sources"] if x["role"] == "data"),
        "N_SRC_FAM": c["families_by_certificate_source"].get("mathlib", 0)
        + c["families_by_certificate_source"].get("polyrith-recorded", 0),
        "MAX_SECONDS": max(r["seconds"] for r in stats["instances"]),
        "N_CHECKED": sc["checked"], "N_CHECKED_DUP": sc["by_status"].get("duplicate", 0),
        "N_CHECKED_FAM": sc["by_status"].get("instance", 0),
        "N_POLY_CERT": sum(sc["by_certificate_source_and_status"].get("polyrith-recorded", {}).values()),
        "N_POLY_DUP": sc["by_certificate_source_and_status"].get("polyrith-recorded", {}).get("duplicate", 0),
        "REPO_BRANCH": REPO_BRANCH, "LICENSE_COPY": LICENSE_COPY,
        "LICENSE_SHA": next(x["sha256"] for x in prov["sources"] if x["id"] == "license"),
        "COPYRIGHT_LINES": copyright_lines(prov), "TAG_NOTE": TAG_NOTE,
        "SOURCES_TABLE": sources_table(stats, prov), "SKIP_TABLE": skip_table(stats),
        "INSTANCES_TABLE": instances_table(stats),
    }
    out = tpl
    for k, v in sub.items():
        out = out.replace("{{" + k + "}}", str(v))
    left = re.findall(r"\{\{[A-Z0-9_]+\}\}", out)
    assert not left, left
    return out.encode()


def fmt_num(x):
    return str(int(x)) if float(x).is_integer() else str(x)


def sources_table(stats, prov):
    lines = ["| key | file (commit) | declarations | with certificate | families | duplicates | skipped | sha256 (first 12) |",
             "|---|---|---|---|---|---|---|---|"]
    sh = {s["id"]: s["sha256"] for s in prov["sources"]}
    for k in [x["id"] for x in SOURCES if x["role"] == "data"]:
        v = stats["sources"][k]
        lines.append(f"| `{k}` | [`{v['file']}`]({blob_url(v['commit'], v['file'])}) (`{v['commit'][:12]}`) | "
                     f"{v['declarations']} | {v['with_certificate'] + v['goal_only']}{' (goal only)' if v['goal_only'] else ''} | "
                     f"{v['families']} | {v['duplicates']} | {v['skipped']} | `{sh[k][:12]}` |")
    return "\n".join(lines)


def skip_table(stats):
    order = [x["id"] for x in SOURCES if x["role"] == "data"]
    lines = ["| reason | declarations | by source | meaning |", "|---|---|---|---|"]
    for k, v in stats["skip_reasons"].items():
        by = ", ".join(f"`{s}` {v['by_source'][s]}" for s in order if s in v["by_source"])
        lines.append(f"| `{k}` | {v['count']} | {by} | {v['meaning']} |")
    return "\n".join(lines)


def copyright_lines(prov):
    """Markdown list of the copyright notices in the source file headers, quoted verbatim."""
    out = []
    for x in prov["sources"]:
        note = f"\"{x['copyright']}\"" if x.get("copyright") else "no copyright header (covered by the repository LICENSE)"
        if x["id"] in ("license", "citation"):
            continue
        out.append(f"- `{x['repository_path']}` (`{x['commit'][:12]}`): {note}")
    return "\n".join(out)


def md_escape(s):
    return (s or "").replace("|", "\\|")


def instances_table(stats):
    lines = ["| id | goal (as in source) | ring | exp | hyps × mults × digits = trits | feasible | min max\\|c\\| | certificates in box | witness / proof | seconds |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for r in stats["instances"]:
        w = (f"`{md_escape(r['lean_certificate'])}` ({r['witness_source']})" if r["feasible"]
             else f"INFEASIBLE; min residual terms {r['value']}, min energy {r['min_energy']}")
        lines.append(f"| `{r['id']}` | `{md_escape(r['goal'])}` | {md_escape(r['ring'])} | {r['exp']} | "
                     f"{r['n_hyps']} × {r['n_multipliers']} × {r['digits']} = {r['n_trits']} | "
                     f"{'yes' if r['feasible'] else 'no'} | {r['min_max_coef']} | "
                     f"{r['n_certificates']}{'+' if r['n_certificates_capped'] else ''} | {w} | {r['seconds']} |")
    return "\n".join(lines)


# =========================================================================== main
def load_prev() -> dict:
    prev = {}
    if INST.exists():
        for p in sorted(INST.glob("*.json")):
            d = json.loads(p.read_text())
            prev[d["id"]] = d
    return prev


def build(fresh_timing=False, verbose=True) -> dict:
    texts = download(verbose)
    recs = scan(texts)
    fams = assign_families(recs)
    # attach duplicates to their family
    byfam = {r["family"]: r for r in fams}
    for r in recs:
        if r["status"] == "duplicate":
            byfam[r["duplicate_of"]].setdefault("dups", []).append({
                "source_id": r["source_id"], "file": r["file"], "commit": r["commit"],
                "lines": [r["line_start"], r["line_end"]], "mathlib_certificate": r.get("certificate_line"),
                "goal": r.get("goal_text"), "ring": r.get("ring")})
    prev = {} if fresh_timing else load_prev()
    insts = []
    for r in fams:
        try:
            insts += build_family(r, prev)
        except X.Skip as e:
            r["status"], r["reason"], r["reason_detail"] = "skip", e.code, e.detail
        if verbose:
            print(f"  {r['family']}: {r['status']}")
    # every source certificate (families and duplicates), each against its own declaration
    src_certs = [source_certificate_record(r) for r in recs
                 if r["status"] in ("ok", "duplicate") and r.get("certificate") is not None]
    files = {}
    for inst in insts:
        files[f"instances/{inst['id'].split('/', 1)[1]}.json"] = jdump(inst)
    files["data/source_certificates.jsonl"] = jsonl_bytes(src_certs)
    files[LICENSE_COPY] = raw_file(SRC["license"]).read_bytes()
    files["data/declarations.csv"] = csv_bytes(DECL_HEADER, decl_rows(recs))
    files["data/certificates.csv"] = csv_bytes(["id", "witness_source", "hyp_index", "hyp", "multiplier", "coefficient"],
                                               cert_rows(insts))
    files["data/instances_index.csv"] = csv_bytes(INDEX_HEADER, index_rows(insts, files))
    stats = make_stats(recs, insts, src_certs)
    assert stats["counts"]["with_certificate"] == len(src_certs) == stats["source_certificates"]["valid"]
    files["stats.json"] = jdump(stats)
    prov = provenance_obj()
    files["provenance.json"] = jdump(prov)
    files["croissant.json"] = jdump(croissant_obj(stats, files))
    files["README.md"] = render_card(stats, prov)
    return files


def render_only() -> dict:
    """README.md and croissant.json from the committed stats.json, provenance.json and data/."""
    stats = json.loads((HERE / "stats.json").read_text())
    prov = json.loads((HERE / "provenance.json").read_text())
    for s in SOURCES:
        s["sha256"] = next(p["sha256"] for p in prov["sources"] if p["id"] == s["id"])
        s["copyright"] = next(p.get("copyright") for p in prov["sources"] if p["id"] == s["id"])
    files = {rel: (HERE / rel).read_bytes()
             for rel in [x[1] for x in CSV_FILES] + ["data/source_certificates.jsonl", LICENSE_COPY]}
    return {"README.md": render_card(stats, prov), "croissant.json": jdump(croissant_obj(stats, files))}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--render", action="store_true")
    ap.add_argument("--fresh-timing", action="store_true")
    a = ap.parse_args()
    if a.render:
        for rel, b in render_only().items():
            (HERE / rel).write_bytes(b)
        return
    files = build(fresh_timing=a.fresh_timing)
    if a.check:
        bad = []
        for rel, b in files.items():
            p = HERE / rel
            if not p.exists() or p.read_bytes() != b:
                bad.append(rel)
        extra = {str(p.relative_to(HERE)) for p in INST.glob("*.json")} - set(files)
        bad += sorted(extra)
        print("OK: byte-identical" if not bad else f"DIFFERENT: {bad}")
        sys.exit(1 if bad else 0)
    DATA.mkdir(exist_ok=True)
    INST.mkdir(exist_ok=True)
    for p in INST.glob("*.json"):
        if f"instances/{p.name}" not in files:
            p.unlink()
    for rel, b in files.items():
        (HERE / rel).write_bytes(b)
    print(f"wrote {len(files)} files")


if __name__ == "__main__":
    main()
