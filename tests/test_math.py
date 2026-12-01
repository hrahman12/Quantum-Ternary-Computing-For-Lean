"""qtl-math dataset package: every instance validates against the schema and the exact checker,
the witnesses are the certificates written in the Lean source, the ladders and the proven
infeasibility hold (cross-checked by exhaustive search where small), provenance hashes match
raw/ (when present), and stats / tables / croissant / card agree with the committed files."""
import csv
import glob
import hashlib
import importlib.util
import json
import os
import re
import sys
from collections import Counter, defaultdict
from fractions import Fraction

import pytest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
from qflux import core  # noqa: E402

DS = os.path.join(ROOT, "datasets", "qtl-math")
INST_FILES = sorted(glob.glob(os.path.join(DS, "instances", "*.json")))
RUNGS = ("mathlib", "opt", "infeasible")
CERT_SOURCES = ("mathlib", "polyrith-recorded", "cp-sat")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def jload(rel):
    with open(os.path.join(DS, rel)) as f:
        return json.load(f)


def read_csv(rel):
    with open(os.path.join(DS, rel), newline="") as f:
        return list(csv.DictReader(f))


def instances():
    return {os.path.basename(p): core.load(p) for p in INST_FILES}


_BUILD = None


def load_build():
    global _BUILD
    if _BUILD is None:
        spec = importlib.util.spec_from_file_location("qtl_math_build", os.path.join(DS, "build.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _BUILD = mod
    return _BUILD


def raw_present():
    prov = jload("provenance.json")
    return all(os.path.exists(os.path.join(DS, s["file"])) for s in prov["sources"])


def is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def check_poly(p):
    assert isinstance(p, list)
    for t in p:
        num, den, mono = t
        assert is_int(num) and is_int(den) and den > 0 and num != 0
        assert all(isinstance(v, str) and is_int(e) and e > 0 for v, e in mono.items())


# --------------------------------------------------------------------------- layout
def test_package_layout():
    for rel in ["README.md", "card_template.md", "croissant.json", "provenance.json", "build.py", "extract.py",
                "stats.json", "data/declarations.csv", "data/certificates.csv", "data/instances_index.csv",
                "data/source_certificates.jsonl", "LICENSE-mathlib.txt"]:
        assert os.path.isfile(os.path.join(DS, rel)), rel
    assert 15 <= len(INST_FILES) <= 64
    total = sum(os.path.getsize(p) for p in glob.glob(os.path.join(DS, "data", "*")))
    total += sum(os.path.getsize(p) for p in INST_FILES)
    assert total < 20 * 1024 * 1024


# --------------------------------------------------------------------------- instances
@pytest.mark.parametrize("path", INST_FILES, ids=[os.path.basename(p) for p in INST_FILES])
def test_instance_schema_and_witness(path):
    inst = core.load(path)
    assert inst["schema"] == core.SCHEMA and inst["template"] == "lincomb" and inst["domain"] == "math"
    assert inst["id"] == "math/" + os.path.basename(path)[:-5]
    assert set(inst["trit_meaning"]) == {"-1", "0", "1"}
    d = inst["data"]
    for k in ("vars", "field", "ring", "hyps", "goal", "exp", "multipliers", "digits"):
        assert k in d, k
    assert d["field"] in ("Q", "R") and (d["field"] == "R") == (d["ring"] == "ℝ")
    assert is_int(d["exp"]) and d["exp"] >= 1 and is_int(d["digits"]) and d["digits"] >= 1
    assert len(d["hyps"]) >= 1 and len({h["name"] for h in d["hyps"]}) == len(d["hyps"])
    for h in d["hyps"]:
        check_poly(h["lhs"]), check_poly(h["rhs"])
    check_poly(d["goal"]["lhs"]), check_poly(d["goal"]["rhs"])
    allvars = set(d["vars"])
    for m in d["multipliers"]:
        assert set(m) <= allvars and all(is_int(e) and e > 0 for e in m.values())
    assert len({tuple(sorted(m.items())) for m in d["multipliers"]}) == len(d["multipliers"])
    n = core.n_trits(inst)
    assert 1 <= n <= 64 and n == len(d["hyps"]) * len(d["multipliers"]) * d["digits"]
    prov, ref = inst["provenance"], inst["reference"]
    assert prov["dataset"] == "qtl-math" and prov["rung"] in RUNGS and prov["licence"] == "Apache-2.0"
    assert prov["licence_file"] == "LICENSE-mathlib.txt" and os.path.isfile(os.path.join(DS, prov["licence_file"]))
    assert prov["copyright"] is None or prov["copyright"].startswith("Copyright (c) ")
    assert prov["certificate_source"] in CERT_SOURCES
    assert prov["lean_source"].lstrip().startswith(("example", "theorem"))
    assert prov["goal_text"] in " ".join(prov["lean_source"].split())
    assert prov["commit"] in prov["url"] and f"#L{prov['lines'][0]}" in prov["url"]
    if prov["certificate_source"] == "cp-sat":
        assert prov["mathlib_certificate"] is None
    else:
        assert prov["mathlib_certificate"].startswith("linear_combination")
    assert prov["family"] + "-" + prov["rung"] == inst["id"].split("/", 1)[1]
    B = (3 ** d["digits"] - 1) // 2
    assert ref["method"] == "cp-sat" and ref["digits_bound"] == B and ref["optimal"] is True
    assert is_int(ref["min_max_coef"]) and ref["min_digits"] >= 1
    assert is_int(ref["value"]) and ref["lower_bound"] == ref["value"]
    if ref["feasible"]:
        w = ref["witness"]
        res = core.check(inst, w)
        assert res["valid"] and res["metric"] == 0 == ref["value"], res
        assert res["coefficients"] == ref["coefficients"]
        assert ref["max_coef"] == max(abs(c) for row in ref["coefficients"] for c in row)
        assert ref["min_max_coef"] <= ref["max_coef"] <= B
        assert core.compile_beg(inst).energy(w) == 0 == ref["energy"]
        assert ref["status"] == "OPTIMAL" and ref["n_certificates"] >= 1
        assert ref["lean_certificate"] == load_build().lean_certificate(d, ref["coefficients"])
        exp_prefix = "linear_combination" + (f" (exp := {d['exp']})" if d["exp"] != 1 else "")
        assert ref["lean_certificate"].startswith(exp_prefix)
        if prov["rung"] == "mathlib":
            assert ref["witness_source"] == prov["certificate_source"] != "cp-sat"
        else:
            assert ref["witness_source"] == "cp-sat" and ref["max_coef"] == ref["min_max_coef"]
    else:
        assert "witness" not in ref and "coefficients" not in ref
        assert ref["status"] == "INFEASIBLE" and "proof" in ref
        assert B < ref["min_max_coef"]  # the digit budget is below the proven minimum
        assert ref["value"] >= 1 and ref["min_energy"] > 0 and ref["n_certificates"] == 0


def _render_lincomb_text(text, d):
    """Parse a source certificate line (possibly several '; '-separated steps) with extract.py."""
    build = load_build()
    X = build.X
    ctx = {"vars": {v: "x" for v in d["vars"]}, "field": d["ring"] in ("ℚ", "ℝ", "ℂ") or "Field" in d["ring"],
           "flags": set()}
    names = {h["name"] for h in d["hyps"]}
    total = {}
    for step in text.split("; "):
        call = X.parse_lc_call(step)
        if not call["term"]:
            continue
        hmap, _const = X.to_lincomb(X.parse_term(call["term"]), ctx, names)
        for k, v in hmap.items():
            total[k] = X.P_add(total.get(k, {}), v)
    return total, X.parse_lc_call(text.split("; ")[0])["exp"]


def test_witness_is_the_source_certificate():
    """Re-parse the certificate text stored in the instance and compare it with the decoded witness:
    the witness of every `mathlib` rung is exactly what the Lean source wrote."""
    n = 0
    for inst in instances().values():
        prov, ref, d = inst["provenance"], inst["reference"], inst["data"]
        if prov["rung"] != "mathlib":
            continue
        total, exp = _render_lincomb_text(prov["mathlib_certificate"], d)
        assert exp == d["exp"]
        for hyp, row in zip(d["hyps"], ref["coefficients"]):
            got = {}
            for mono, c in zip(d["multipliers"], row):
                if c:
                    got[tuple(sorted(mono.items()))] = Fraction(c)
            assert got == total.get(hyp["name"], {}), (inst["id"], hyp["name"])
        n += 1
    assert n == jload("stats.json")["counts"]["rungs"]["mathlib"]


def read_jsonl(rel):
    with open(os.path.join(DS, rel), encoding="utf-8") as f:
        return [json.loads(ln) for ln in f if ln.strip()]


def _canon_problem(d):
    """(exp, goal, multiset of hyps) as lhs - rhs, variables renamed in declaration order."""
    ren = {v: f"v{i}" for i, v in enumerate(d["vars"])}

    def diff(lhs, rhs):
        acc = defaultdict(Fraction)
        for sign, side in ((1, lhs), (-1, rhs)):
            for num, den, mono in side:
                acc[tuple(sorted((ren[v], e) for v, e in mono.items()))] += sign * Fraction(num, den)
        return tuple(sorted((m, str(c)) for m, c in acc.items() if c))

    return (d["exp"], diff(d["goal"]["lhs"], d["goal"]["rhs"]),
            tuple(sorted(diff(h["lhs"], h["rhs"]) for h in d["hyps"])))


def test_every_source_certificate_passes_check_lincomb():
    """Every declaration with a source certificate (family representatives AND duplicates) has its
    own certificate encoded against its own hypotheses and goal; core.check_lincomb accepts each,
    the decoded coefficients are what the source text says, and each duplicate states the same
    problem as its family (same polynomials up to renaming variables in declaration order)."""
    recs = read_jsonl("data/source_certificates.jsonl")
    stats = jload("stats.json")
    sc = stats["source_certificates"]
    assert len(recs) == sc["checked"] == sc["valid"] == stats["counts"]["with_certificate"]
    assert dict(Counter(r["status"] for r in recs)) == sc["by_status"]
    assert sc["by_status"]["duplicate"] == stats["counts"]["duplicates"]
    by_decl = {}
    for r in recs:
        d = r["data"]
        res = core.check_lincomb({"data": d}, r["witness"])
        assert res["valid"] and res["metric"] == 0 and res["coefficients"] == r["coefficients"], r["declaration"]
        assert r["check"] == {"checker": "qflux.core.check_lincomb", "valid": True, "metric": 0}
        assert len(r["witness"]) == len(d["hyps"]) * len(d["multipliers"]) * d["digits"]
        assert r["certificate_source"] in ("mathlib", "polyrith-recorded")
        total, exp = _render_lincomb_text(r["mathlib_certificate"], d)
        assert exp == d["exp"]
        for hyp, row in zip(d["hyps"], r["coefficients"]):
            got = {tuple(sorted(m.items())): Fraction(c) for m, c in zip(d["multipliers"], row) if c}
            assert got == total.get(hyp["name"], {}), (r["declaration"], hyp["name"])
        by_decl[r["declaration"]] = r
    # one record per instance/duplicate row of declarations.csv that carries a certificate
    rows = read_csv("data/declarations.csv")
    want = {f"{x['source_id']}-l{int(x['line_start']):03d}": x for x in rows
            if x["status"] in ("instance", "duplicate") and x["certificate"]}
    assert set(by_decl) == set(want)
    for k, x in want.items():
        r = by_decl[k]
        assert r["status"] == x["status"] and r["mathlib_certificate"] == x["certificate"]
        assert r["family"] == (x["family"] if x["status"] == "instance" else x["duplicate_of"])
    # duplicates restate their family's problem; family representatives match the instances
    fam_inst = {i["provenance"]["family"]: i for i in instances().values()}
    for r in recs:
        if r["status"] == "duplicate":
            rep_rec = by_decl[r["family"]]
            assert _canon_problem(r["data"]) == _canon_problem(rep_rec["data"]), r["declaration"]
        else:
            inst = fam_inst[r["family"]]
            for k in ("vars", "hyps", "goal", "exp", "ring", "field"):
                assert inst["data"][k] == r["data"][k], (r["declaration"], k)
    n_poly = sum(1 for r in recs if r["certificate_source"] == "polyrith-recorded")
    assert n_poly == sum(sc["by_certificate_source_and_status"]["polyrith-recorded"].values())


# --------------------------------------------------------------------------- extractor rules
def _analyse_snippet(src):
    X = load_build().X
    decls = X.find_declarations(src)
    assert len(decls) == 1
    return X.analyse(decls[0])


def test_extractor_negative_tests_single_line_error_docstring():
    rec = _analyse_snippet("/-- error: 'linear_combination' supports only linear operations -/\n#guard_msgs in\n"
                           "example {x y : ℤ} (h : x = y) : x ^ 2 = y ^ 2 := by linear_combination h * h\n")
    assert rec["status"] == "skip" and rec["reason"] == "expected_failure"
    rec = _analyse_snippet("/--\nerror: unsolved goals\n-/\n#guard_msgs in\n"
                           "example {x y : ℤ} (h : x = y) : x = y := by linear_combination h\n")
    assert rec["reason"] == "expected_failure"
    # a warning is not a negative test
    rec = _analyse_snippet("/--\nwarning: this constant has no effect\n-/\n#guard_msgs in\n"
                           "example {x y : ℤ} (h : x = y) : x = y := by linear_combination h + 3\n")
    assert rec["status"] == "ok" and rec["certificate"] == {"h": {(): Fraction(1)}}


def test_extractor_final_ring_nf_step_is_decided_exactly():
    closing = ("example (a b c d : ℚ) (h1 : a = 4) (h2 : 3 = b) (h3 : c * 3 = d) (h4 : -d = a) :\n"
               "    6 - 3 * c + 3 * a + 3 * d = 2 * b - d + 12 - 3 * a := by\n"
               "  linear_combination (norm := ring_nf) 2 * h2\n  linear_combination (norm := ring_nf) -h3\n"
               "  linear_combination (norm := ring_nf) 3 * h1\n  linear_combination (norm := ring_nf) -3 * h4\n")
    rec = _analyse_snippet(closing)
    assert rec["status"] == "ok" and "closed_by_ring_nf" in rec["flags"]
    assert {k: v[()] for k, v in rec["certificate"].items()} == {"h1": 3, "h2": 2, "h3": -1, "h4": -3}
    open_goal = ("example (x y : ℤ) (h1 : x * y + 2 * x = 1) (h2 : x = y) :\n    x * y = -2 * y + 1 := by\n"
                 "  linear_combination (norm := ring_nf) -2 * h2\n")
    rec = _analyse_snippet(open_goal)
    assert rec["status"] == "skip" and rec["reason"] == "incomplete"
    rational = ("example (a b : ℝ) (ha : 2 * a = 4) (hab : 2 * b = a - b) : b = 2 / 3 := by\n"
                "  linear_combination (norm := ring_nf) 1 / 6 * ha + 1 / 3 * hab\n")
    assert _analyse_snippet(rational)["reason"] == "rational_certificate"


def test_extractor_carrier_from_ascriptions():
    cast = ("example {r s a b : ℕ} (h₁ : (r : ℤ) = a + 1) (h₂ : (s : ℤ) = b + 1) :\n"
            "    r * s = (a + 1 : ℤ) * (b + 1) := by\n  linear_combination (↑b + 1) * h₁ + ↑r * h₂\n")
    rec = _analyse_snippet(cast)
    assert rec["status"] == "ok" and rec["carrier"] == "ℤ" and not rec["is_field"]
    assert {"cast_atoms", "nat_variables_cast"} <= set(rec["flags"])
    nat = "example (a b : ℕ) (h1 : a = b + 2) (h2 : b = 1) : a = 3 := by\n  linear_combination h1 + h2\n"
    assert _analyse_snippet(nat)["reason"] == "semiring_nat"
    # one equation without an ascription stays in ℕ
    mixed = ("example {r a : ℕ} (h₁ : (r : ℤ) = a + 1) (h₂ : r = a) :\n    (r : ℤ) = a + 1 := by\n"
             "  linear_combination h₁\n")
    assert _analyse_snippet(mixed)["reason"] == "semiring_nat"
    # an ascription to ℕ inside an equation (truncated subtraction) is rejected
    trunc = ("example {r a : ℕ} (h₁ : (r : ℤ) = ((a - 1 : ℕ) : ℤ)) : (r : ℤ) = ((a - 1 : ℕ) : ℤ) := by\n"
             "  linear_combination h₁\n")
    assert _analyse_snippet(trunc)["reason"] == "semiring_nat"


def test_extractor_no_hypotheses_vs_proof_term():
    axiom = "example (a b : ℚ) : a + b ^ 3 = 0 := by linear_combination bad a + b * bad (b * b)\n"
    assert _analyse_snippet(axiom)["reason"] == "proof_term"
    ident = "example (x : ℤ) : x ^ 2 = x ^ 2 := by linear_combination x ^ 2\n"
    assert _analyse_snippet(ident)["reason"] == "no_hypotheses"
    assert _analyse_snippet("example (x : ℤ) : x ^ 2 = x ^ 2 := by linear_combination\n")["reason"] == "no_hypotheses"


def test_labels_of_reviewed_declarations():
    """Labels checked by hand against the Lean source (see the card): these pin the extractor rules."""
    rows = {(r["source_id"], int(r["line_start"])): r for r in read_csv("data/declarations.csv")}
    expect = {
        ("lct", 235): ("skipped", "rational_certificate", ""),
        ("lct", 277): ("duplicate", "", "lct-l093"),
        ("lct", 483): ("instance", "", ""),
        ("lcdoc", 253): ("skipped", "incomplete", ""),
        ("lct", 350): ("skipped", "expected_failure", ""),
        ("lct", 354): ("skipped", "expected_failure", ""),
        ("lct", 445): ("skipped", "expected_failure", ""),
        ("lct", 454): ("skipped", "expected_failure", ""),
        ("timeout", 56): ("skipped", "expected_failure", ""),
        ("lct", 107): ("skipped", "proof_term", ""),
        ("polyrith", 305): ("skipped", "proof_term", ""),
        ("lct", 258): ("skipped", "no_hypotheses", ""),
        ("lct", 346): ("skipped", "no_hypotheses", ""),
    }
    for k, (st, reason, dup) in expect.items():
        r = rows[k]
        assert (r["status"], r["reason"], r["duplicate_of"]) == (st, reason, dup), k
    assert rows[("lct", 483)]["family"] == "lct-l483"
    # skip-reason meanings match the rows they describe
    stats = jload("stats.json")
    assert set(stats["skip_reasons"]["no_certificate"]["by_source"]) == {"grobner"}
    assert "nlinarith" not in stats["skip_reasons"]["no_certificate"]["meaning"]
    assert stats["skip_reasons"]["incomplete"]["count"] == 1


def test_ladders():
    fams = defaultdict(dict)
    for inst in instances().values():
        fams[inst["provenance"]["family"]][inst["provenance"]["rung"]] = inst
    stats = jload("stats.json")
    assert set(fams) == set(stats["families"])
    for fam, rungs in fams.items():
        feas = [r for r in rungs.values() if r["reference"]["feasible"]]
        assert feas, fam
        src = next(iter(rungs.values()))["provenance"]["certificate_source"]
        assert ("mathlib" in rungs) == (src != "cp-sat"), fam
        base = feas[0]
        lstar = base["reference"]["min_max_coef"]
        dstar = base["reference"]["min_digits"]
        assert (3 ** dstar - 1) // 2 >= lstar and (dstar == 1 or (3 ** (dstar - 1) - 1) // 2 < lstar)
        for r in rungs.values():  # one problem, one multiplier list, different digit budgets
            for k in ("vars", "hyps", "goal", "exp", "multipliers", "ring", "field"):
                assert r["data"][k] == base["data"][k], (fam, k)
            assert r["reference"]["min_max_coef"] == lstar and r["reference"]["min_digits"] == dstar
            assert r["provenance"]["lean_source"] == base["provenance"]["lean_source"]
        if "mathlib" in rungs:
            assert rungs["mathlib"]["data"]["digits"] >= dstar
            assert ("opt" in rungs) == (rungs["mathlib"]["data"]["digits"] > dstar)
        if "opt" in rungs:
            assert rungs["opt"]["data"]["digits"] == dstar
        if "infeasible" in rungs:
            assert rungs["infeasible"]["data"]["digits"] == dstar - 1
            tight = rungs.get("opt") or rungs["mathlib"]
            assert core.n_trits(tight) >= load_build().INFEASIBLE_MIN_TRITS
            # the tight rung's witness, truncated by one digit, no longer encodes a certificate
        else:
            tight = rungs.get("opt") or rungs["mathlib"]
            assert dstar == 1 or core.n_trits(tight) < load_build().INFEASIBLE_MIN_TRITS


# --------------------------------------------------------------------------- exhaustive cross-checks
def _beg_arrays(inst):
    import numpy as np

    beg = core.compile_beg(inst)
    n = beg.n
    J = np.zeros((n, n), dtype=np.int64)
    K = np.zeros((n, n), dtype=np.int64)
    for (i, j), v in beg.J.items():
        J[i, j] += v
    for (i, j), v in beg.K.items():
        K[i, j] += v
    return beg, np.asarray(beg.delta, dtype=np.int64), np.asarray(beg.h, dtype=np.int64), J, K


def _all_energies(inst, chunk=1 << 20):
    """Yield the compiled BEG energy of every trit vector (3^n of them), in chunks."""
    import numpy as np

    beg, delta, h, J, K = _beg_arrays(inst)
    n = beg.n
    total = 3 ** n
    for start in range(0, total, chunk):
        idx = np.arange(start, min(total, start + chunk), dtype=np.int64)
        T = np.empty((len(idx), n), dtype=np.int64)
        x = idx.copy()
        for k in range(n):
            T[:, k] = x % 3 - 1
            x //= 3
        T2 = T * T
        E = beg.c0 + T2 @ delta + T @ h + np.einsum("ij,ij->i", T @ J, T) + np.einsum("ij,ij->i", T2 @ K, T2)
        yield T, E


def test_infeasible_rungs_by_exhaustive_search():
    """Independent of CP-SAT: every infeasible rung with <= 15 trits has no zero-energy trit vector
    (zero energy <=> valid, tests/test_core.py), and its minimum energy is the recorded one."""
    pytest.importorskip("numpy")
    checked = 0
    for inst in instances().values():
        ref = inst["reference"]
        if ref["feasible"] or core.n_trits(inst) > 15:
            continue
        emin = min(int(E.min()) for _, E in _all_energies(inst))
        assert emin == ref["min_energy"] > 0, inst["id"]
        checked += 1
    assert checked >= 4


def test_certificate_counts_by_exhaustive_search():
    """Independent of CP-SAT: for feasible instances with <= 12 trits, the number of zero-energy
    trit vectors equals the recorded certificate count, and each one passes the exact checker."""
    pytest.importorskip("numpy")
    checked = 0
    for inst in instances().values():
        ref = inst["reference"]
        if not ref["feasible"] or core.n_trits(inst) > 12 or ref["n_certificates_capped"]:
            continue
        zeros = []
        for T, E in _all_energies(inst):
            zeros += [list(map(int, t)) for t in T[E == 0]]
        assert len(zeros) == ref["n_certificates"], inst["id"]
        assert ref["witness"] in zeros
        assert all(core.check(inst, z)["valid"] for z in zeros)
        checked += 1
    assert checked >= 20


# --------------------------------------------------------------------------- provenance
def test_provenance_hashes():
    prov = jload("provenance.json")
    assert prov["dataset"] == "qtl-math" and prov["retrieved"] == "2026-11-30"
    ids = set()
    for s in prov["sources"]:
        for k in ("id", "role", "file", "url", "sha256", "bytes", "retrieved", "licence", "notes", "commit",
                  "repository_path"):
            assert k in s, (s.get("id"), k)
        assert re.fullmatch(r"[0-9a-f]{64}", s["sha256"]) and re.fullmatch(r"[0-9a-f]{40}", s["commit"])
        assert s["retrieved"] == "2026-11-30" and s["role"] in ("data", "evidence") and s["id"] not in ids
        assert s["url"] == f"https://raw.githubusercontent.com/leanprover-community/mathlib4/{s['commit']}/{s['repository_path']}"
        ids.add(s["id"])
    assert {"lct", "lcdoc", "polyrith", "grobner", "timeout", "license", "citation"} <= ids
    lic = next(s for s in prov["sources"] if s["id"] == "license")
    copy = os.path.join(DS, "LICENSE-mathlib.txt")
    assert sha256(copy) == lic["sha256"] and os.path.getsize(copy) == lic["bytes"]
    with open(copy, encoding="utf-8") as f:
        assert "Apache License" in f.read(200)
    for s in prov["sources"]:
        assert s["licence_evidence"].startswith("LICENSE-mathlib.txt ") and lic["sha256"] in s["licence_evidence"]
        assert "copyright" in s and (s["copyright"] is None or s["copyright"].startswith("Copyright (c) "))
    present = [s for s in prov["sources"] if os.path.exists(os.path.join(DS, s["file"]))]
    if not present:
        pytest.skip("raw/ not downloaded (run build.py)")
    for s in present:
        p = os.path.join(DS, s["file"])
        assert os.path.getsize(p) == s["bytes"], s["id"]
        assert sha256(p) == s["sha256"], s["id"]


def test_lean_source_matches_raw_files():
    if not raw_present():
        pytest.skip("raw/ not downloaded (run build.py)")
    prov = {s["id"]: s for s in jload("provenance.json")["sources"]}
    for inst in instances().values():
        p = inst["provenance"]
        with open(os.path.join(DS, prov[p["source_id"]]["file"]), encoding="utf-8") as f:
            lines = f.read().split("\n")
        a, b = p["lines"]
        orig = lines[a - 1:b]
        if p["source_id"] == "polyrith":  # commented-out Lean 3 test: strip the '-- ' prefix
            orig = [ln[3:] if ln.startswith("-- ") else ln[2:] for ln in orig]
        assert "\n".join(orig).rstrip() == p["lean_source"], inst["id"]
        if p["mathlib_certificate"]:
            src = "".join("\n".join(orig).split())
            X = load_build().X
            for step in p["mathlib_certificate"].split("; "):
                term = X.parse_lc_call(step)["term"]
                assert "".join(term.split()) in src, (inst["id"], step)


def test_full_rebuild_is_byte_identical():
    """With raw/ present, build.py reproduces every committed file byte for byte (CP-SAT included)."""
    if not raw_present():
        pytest.skip("raw/ not downloaded (run build.py)")
    build = load_build()
    files = build.build(verbose=False)
    for rel, b in files.items():
        with open(os.path.join(DS, rel), "rb") as f:
            assert f.read() == b, rel
    committed = {os.path.relpath(p, DS) for p in INST_FILES}
    assert committed == {k for k in files if k.startswith("instances/")}


# --------------------------------------------------------------------------- stats / tables
def test_stats_agree_with_instances():
    stats = jload("stats.json")
    insts = {i["id"]: i for i in instances().values()}
    rows = {r["id"]: r for r in stats["instances"]}
    assert set(rows) == set(insts)
    c = stats["counts"]
    assert c["instances"] == len(insts)
    assert c["infeasible"] == sum(1 for i in insts.values() if not i["reference"]["feasible"])
    assert c["feasible"] == len(insts) - c["infeasible"]
    assert c["rungs"] == dict(Counter(i["provenance"]["rung"] for i in insts.values()))
    assert c["families"] == len({i["provenance"]["family"] for i in insts.values()}) == len(stats["families"])
    trits = sorted(core.n_trits(i) for i in insts.values())
    assert stats["trits"]["min"] == trits[0] and stats["trits"]["max"] == trits[-1]
    assert stats["trits"]["total"] == sum(trits)
    for iid, inst in insts.items():
        r, ref, d, p = rows[iid], inst["reference"], inst["data"], inst["provenance"]
        assert r["n_trits"] == core.n_trits(inst) and r["digits"] == d["digits"] and r["exp"] == d["exp"]
        assert r["n_hyps"] == len(d["hyps"]) and r["n_multipliers"] == len(d["multipliers"])
        assert r["feasible"] == ref["feasible"] and r["status"] == ref["status"] and r["value"] == ref["value"]
        assert r["min_max_coef"] == ref["min_max_coef"] and r["seconds"] == ref["seconds"]
        assert r["n_certificates"] == ref["n_certificates"]
        assert r["lean_certificate"] == ref.get("lean_certificate")
        assert r["mathlib_certificate"] == p["mathlib_certificate"] and r["goal"] == p["goal_text"]
        f = stats["families"][p["family"]]
        assert f["rungs"][p["rung"]] == {"digits": d["digits"], "n_trits": core.n_trits(inst), "feasible": ref["feasible"]}
        assert f["duplicates"] == len(p["duplicates"]) and f["certificate_source"] == p["certificate_source"]
    by_src = Counter(f["certificate_source"] for f in stats["families"].values())
    assert c["families_by_certificate_source"] == dict(by_src)


def test_declarations_table():
    stats = jload("stats.json")
    rows = read_csv("data/declarations.csv")
    assert len(rows) == stats["counts"]["declarations"]
    fams = set(stats["families"])
    inst_rows = [r for r in rows if r["status"] == "instance"]
    assert {r["family"] for r in inst_rows} == fams and len(inst_rows) == len(fams)
    dups = [r for r in rows if r["status"] == "duplicate"]
    assert len(dups) == stats["counts"]["duplicates"] and all(r["duplicate_of"] in fams for r in dups)
    skipped = [r for r in rows if r["status"] == "skipped"]
    assert len(skipped) == stats["counts"]["skipped"]
    assert dict(Counter(r["reason"] for r in skipped)) == {k: v["count"] for k, v in stats["skip_reasons"].items()}
    assert len(inst_rows) + len(dups) + len(skipped) == len(rows)
    for sid, s in stats["sources"].items():
        rs = [r for r in rows if r["source_id"] == sid]
        assert len(rs) == s["declarations"] and sum(r["status"] == "skipped" for r in rs) == s["skipped"]
    # every duplicate is listed in its family's provenance
    insts = instances().values()
    listed = Counter()
    for inst in insts:
        if inst["provenance"]["rung"] in ("mathlib",) or inst["provenance"]["certificate_source"] == "cp-sat":
            for dd in inst["provenance"]["duplicates"]:
                listed[(dd["source_id"], dd["lines"][0])] += 1
    assert listed == Counter((r["source_id"], int(r["line_start"])) for r in dups)


def test_certificates_and_index_tables():
    insts = {i["id"]: i for i in instances().values()}
    cert = read_csv("data/certificates.csv")
    expect = Counter()
    for iid, inst in insts.items():
        ref = inst["reference"]
        if ref["feasible"]:
            for j, row in enumerate(ref["coefficients"]):
                for mono, c in zip(inst["data"]["multipliers"], row):
                    if c:
                        expect[(iid, j, c)] += 1
    assert Counter((r["id"], int(r["hyp_index"]), int(r["coefficient"])) for r in cert) == expect
    idx = read_csv("data/instances_index.csv")
    assert len(idx) == len(INST_FILES)
    for r in idx:
        p = os.path.join(DS, r["file"])
        assert sha256(p) == r["sha256"], r["file"]
        inst = core.load(p)
        assert inst["id"] == r["id"] and int(r["n_trits"]) == core.n_trits(inst)
        assert int(r["feasible"]) == int(inst["reference"]["feasible"])


# --------------------------------------------------------------------------- croissant / card
def test_croissant():
    cro = jload("croissant.json")
    ctx = cro["@context"]
    for k in ("sc", "cr", "dct"):
        assert k in ctx
    assert cro["@type"] == "sc:Dataset" and cro["conformsTo"] == "http://mlcommons.org/croissant/1.0"
    for k in ("name", "description", "license", "url", "citeAs", "distribution", "recordSet"):
        assert cro[k], k
    all_ids = [d["@id"] for d in cro["distribution"]] + [r["@id"] for r in cro["recordSet"]]
    all_ids += [f["@id"] for r in cro["recordSet"] for f in r["field"]]
    assert len(all_ids) == len(set(all_ids)), "duplicate @id"
    prov = {s["url"]: s for s in jload("provenance.json")["sources"]}
    dist_ids = {d["@id"] for d in cro["distribution"]}
    headers, jsonl, n_local = {}, {}, 0
    for d in cro["distribution"]:
        if d["@type"] == "cr:FileSet":
            assert glob.glob(os.path.join(DS, d["includes"]))
            continue
        assert d["@type"] == "cr:FileObject"
        for k in ("contentUrl", "sha256", "encodingFormat"):
            assert d[k], (d["@id"], k)
        if d["contentUrl"].startswith("http"):
            s = prov[d["contentUrl"]]
            assert s["sha256"] == d["sha256"] and d["contentSize"] == f"{s['bytes']} B"
        else:
            n_local += 1
            p = os.path.join(DS, d["contentUrl"])
            assert sha256(p) == d["sha256"], d["contentUrl"]
            assert d["contentSize"] == f"{os.path.getsize(p)} B"
            if d["encodingFormat"] == "text/csv":
                with open(p, newline="") as f:
                    headers[d["@id"]] = next(csv.reader(f))
            elif d["encodingFormat"] == "application/jsonlines":
                jsonl[d["@id"]] = read_jsonl(d["contentUrl"])
            else:
                assert d["encodingFormat"] == "text/plain" and d["contentUrl"] == "LICENSE-mathlib.txt"
    assert n_local == 5 and len(headers) == 3 and len(jsonl) == 1
    for rs in cro["recordSet"]:
        assert rs["@type"] == "cr:RecordSet"
        for fld in rs["field"]:
            assert fld["@type"] == "cr:Field" and fld["dataType"].startswith("sc:")
            src = fld["source"]
            if "fileObject" in src and fid_is_jsonl(src, jsonl):
                fid = src["fileObject"]["@id"]
                path = src["extract"]["jsonPath"][2:].split(".")
                for rec in jsonl[fid]:  # the json path resolves in every record
                    v = rec
                    for k in path:
                        v = v[k]
            elif "fileObject" in src:
                fid = src["fileObject"]["@id"]
                assert fid in dist_ids and src["extract"]["column"] in headers[fid]
            else:
                assert src["fileSet"]["@id"] in dist_ids and src["extract"]["jsonPath"].startswith("$.")
                # the json path resolves in every instance file
                path = src["extract"]["jsonPath"][2:].split(".")
                for inst in instances().values():
                    v = inst
                    for k in path:
                        v = v[k]


def fid_is_jsonl(src, jsonl):
    return src["fileObject"]["@id"] in jsonl


def test_croissant_url_and_cite_as():
    cro = jload("croissant.json")
    build = load_build()
    assert cro["url"] == build.DATASET_URL and "/tree/main/" not in cro["url"]
    assert cro["url"].startswith("https://github.com/hrahman12/EE143-Silicon-Qubits/tree/claude/")
    assert cro["citeAs"].startswith("@misc{qtl_math,") and cro["url"] in cro["citeAs"]
    assert "@inproceedings{mathlib2020" in cro["citeAs"] and "10.1145/3372885.3373824" in cro["citeAs"]


def test_card_and_rendering_reproducible():
    with open(os.path.join(DS, "README.md"), encoding="utf-8") as f:
        card = f.read()
    m = re.match(r"---\n(.*?)\n---\n", card, re.S)
    assert m
    fm = m.group(1)
    for k in ("pretty_name:", "license:", "source_datasets:", "size_categories:", "task_categories:", "tags:", "configs:"):
        assert re.search(r"^" + re.escape(k), fm, re.M), k
    assert "- apache-2.0" in fm
    for sec in ("Summary", "Sources and licences", "Collection", "Processing", "Schema", "Instances",
                "Known limitations and biases", "Intended use", "Citation"):
        assert re.search(r"^## " + re.escape(sec) + r"\s*$", card, re.M), sec
    for p in INST_FILES:
        assert f"`{core.load(p)['id']}`" in card
    assert "@inproceedings{mathlib2020" in card and "10.1145/3372885.3373824" in card
    # licence and copyright notices travel with the quoted text
    assert "LICENSE-mathlib.txt" in card
    for s in jload("provenance.json")["sources"]:
        if s.get("copyright"):
            assert f'"{s["copyright"]}"' in card, s["id"]
    assert "v4.24.0-rc1" in card and "SageMathCell web service" not in card
    assert "re-checks every one exactly" not in card
    # the BibTeX block is copied verbatim from Mathlib's CITATION.md (when raw/ is present)
    prov = {s["id"]: s for s in jload("provenance.json")["sources"]}
    cit = os.path.join(DS, prov["citation"]["file"])
    if os.path.exists(cit):
        with open(cit, encoding="utf-8") as f:
            bib = re.search(r"```bibtex\n(.*?)```", f.read(), re.S).group(1)
        assert bib in card
    build = load_build()
    files = build.render_only()
    for rel in ("README.md", "croissant.json"):
        with open(os.path.join(DS, rel), "rb") as f:
            assert f.read() == files[rel], rel
