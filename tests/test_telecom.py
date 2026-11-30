"""qtl-telecom dataset package (UJIIndoorLoc Wi-Fi fingerprints -> channel-plan instances).

Checks, mostly independently of build.py: every instance against the schema and the exact checker,
budget ladders, edges re-derived from data/cohearing_pairs.csv with the stated weight rule,
stats.json / croissant.json / README.md against the committed files, provenance hashes against raw/
(when present), and the exact solver against brute force (when a C compiler is present)."""
import csv
import glob
import hashlib
import io
import itertools
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from collections import defaultdict

import numpy as np
import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
from qflux import core  # noqa: E402

DS = os.path.join(ROOT, "datasets", "qtl-telecom")
INST_FILES = sorted(glob.glob(os.path.join(DS, "instances", "*.json")))
THETA, M_MIN, W_MAX = -75, 5, 5
RUNG_ORDER = ["loose", "near", "opt", "best", "infeasible"]
TRITS = {"-1": "channel 1", "0": "channel 6", "1": "channel 11"}


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def jload(rel):
    with open(os.path.join(DS, rel), encoding="utf-8") as f:
        return json.load(f)


def read_csv(rel):
    with open(os.path.join(DS, rel), newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def weight_rule(c):
    """w = min(5, 1 + floor(log2(c / 5))) for c >= 5 (exact, integer arithmetic)."""
    if c < M_MIN:
        return 0
    w = 1
    while w < W_MAX and c >= M_MIN * 2 ** w:
        w += 1
    assert w == min(W_MAX, 1 + math.floor(math.log2(c / M_MIN)))
    return w


def min_mono_pairs(s):
    q, r = divmod(s, 3)
    return sum(a * (a - 1) // 2 for a in [q + 1] * r + [q] * (3 - r))


STATS = jload("stats.json")
INSTANCES = {os.path.basename(p): core.load(p) for p in INST_FILES}
PAIRS = {(r["wap_a"], r["wap_b"]): r for r in read_csv("data/cohearing_pairs.csv")}


# --------------------------------------------------------------------------- layout
def test_package_layout():
    for rel in ["README.md", "croissant.json", "provenance.json", "build.py", "stats.json", "solver/rds3.c",
                "data/waps.csv", "data/cohearing_pairs.csv", "data/fingerprint_counts.csv", "data/families.csv",
                "data/instances_index.csv"]:
        assert os.path.isfile(os.path.join(DS, rel)), rel
    assert len(INST_FILES) >= 40
    total = sum(os.path.getsize(p) for p in glob.glob(os.path.join(DS, "data", "*")))
    total += sum(os.path.getsize(p) for p in INST_FILES)
    assert total < 20 * 1024 * 1024


# --------------------------------------------------------------------------- instances
@pytest.mark.parametrize("fn", sorted(INSTANCES))
def test_instance_schema_and_witness(fn):
    inst = INSTANCES[fn]
    assert inst["schema"] == core.SCHEMA
    assert inst["template"] == "noClashWithin" and inst["domain"] == "telecom"
    assert inst["id"] == "telecom/" + fn[:-5]
    assert inst["trit_meaning"] == TRITS
    d = inst["data"]
    n, edges, B = d["n"], d["edges"], d["budget"]
    assert 12 <= core.n_trits(inst) == n <= 64
    assert isinstance(B, int) and not isinstance(B, bool) and B >= 0
    seen = set()
    for i, j, w in edges:
        assert all(isinstance(v, int) and not isinstance(v, bool) for v in (i, j, w))
        assert 0 <= i < j < n and 1 <= w <= W_MAX
        assert (i, j) not in seen
        seen.add((i, j))
    assert len(inst["nodes"]) == n and [x["i"] for x in inst["nodes"]] == list(range(n))
    assert len({x["wap"] for x in inst["nodes"]}) == n
    prov = inst["provenance"]
    assert prov["dataset"] == "qtl-telecom" and prov["licence"] == "CC-BY-4.0"
    assert prov["rung"] in RUNG_ORDER and fn == f"{prov['family']}-{prov['rung']}.json"
    ref = inst["reference"]
    V, LB = ref["value"], ref["lower_bound"]
    assert isinstance(V, int) and isinstance(LB, int) and 0 <= LB <= V
    if ref["optimal"]:
        assert LB == V
    if ref["feasible"]:
        res = core.check(inst, ref["witness"])
        assert res["valid"], res
        assert res["metric"] == V <= B
        assert ref["status"] == ("OPTIMAL" if ref["optimal"] else "FEASIBLE")
        assert "proof" not in ref
    else:
        assert "witness" not in ref and ref["status"] == "INFEASIBLE" and ref["proof"]
        assert ref["optimal"] and B == V - 1 < LB
    # baselines are reproducible with the exact checker and never beat the reference
    rr = ref["baselines"]["round_robin"]
    assert rr["witness"] == [(i % 3) - 1 for i in range(n)]
    assert core.check(inst, rr["witness"])["metric"] == rr["metric"] >= V
    gr = ref["baselines"]["greedy"]
    assert core.check(inst, gr["witness"])["metric"] == gr["metric"] >= V
    # CP-SAT cross-check is consistent with the reference
    cc = ref["crosscheck"]
    assert cc["value"] >= V and cc["bound"] <= V
    # the BEG compiler encodes 2 x clash weight exactly (spot check on the reference witness)
    if ref["feasible"]:
        beg = core.compile_beg(inst)
        assert beg.energy(ref["witness"]) == 2 * V


@pytest.mark.parametrize("fn", sorted(INSTANCES))
def test_edges_rederived_from_pairs_table(fn):
    """data.edges must equal the stated rule applied to data/cohearing_pairs.csv (co_75 counts)."""
    inst = INSTANCES[fn]
    waps = [x["wap"] for x in inst["nodes"]]
    num = {w: int(w[3:]) for w in waps}
    expect = []
    for i in range(len(waps)):
        for j in range(i + 1, len(waps)):
            a, b = sorted((waps[i], waps[j]), key=lambda w: num[w])
            row = PAIRS.get((a, b))
            c = int(row["co_75"]) if row else 0
            w = weight_rule(c)
            if row:
                assert int(row["weight_75_m5"]) == w
            if w:
                expect.append([i, j, w])
    assert inst["data"]["edges"] == expect


@pytest.mark.parametrize("fn", sorted(INSTANCES))
def test_graph_facts(fn):
    inst = INSTANCES[fn]
    d, g = inst["data"], inst["graph"]
    n, edges = d["n"], d["edges"]
    W = {(i, j): w for i, j, w in edges}
    assert g["nodes"] == n and g["edges"] == len(edges) and g["total_weight"] == sum(W.values())
    deg = [0] * n
    for i, j, _ in edges:
        deg[i] += 1
        deg[j] += 1
    assert g["max_degree"] == max(deg)
    cl = g["max_clique"]
    assert len(cl) == g["max_clique_size"] >= 4
    assert all((a, b) in W for a, b in itertools.combinations(cl, 2)), "max_clique is not a clique"
    assert g["clique_min_same_channel_pairs"] == min_mono_pairs(len(cl))
    # a clique of s APs forces at least f(s) same-channel pairs: value >= sum of the f(s) lightest
    ws = sorted(W[(a, b)] for a, b in itertools.combinations(cl, 2))
    assert inst["reference"]["value"] >= sum(ws[:min_mono_pairs(len(cl))]) > 0


def test_ladders():
    fams = defaultdict(dict)
    for inst in INSTANCES.values():
        fams[inst["provenance"]["family"]][inst["provenance"]["rung"]] = inst
    assert len(fams) == STATS["instances"]["families"] >= 20
    n_opt = 0
    for fam, rungs in fams.items():
        top = "opt" if "opt" in rungs else "best"
        assert top in rungs and not ("opt" in rungs and "best" in rungs), fam
        base = rungs[top]
        V = base["reference"]["value"]
        assert base["data"]["budget"] == V
        for r in rungs.values():  # same graph and reference throughout the ladder
            assert r["data"]["edges"] == base["data"]["edges"] and r["data"]["n"] == base["data"]["n"]
            assert r["nodes"] == base["nodes"]
            assert r["reference"]["value"] == V
            assert r["reference"]["lower_bound"] == base["reference"]["lower_bound"]
            assert r["reference"]["optimal"] == (top == "opt")
            if r["reference"]["feasible"]:
                assert r["reference"]["witness"] == base["reference"]["witness"]
        budgets = [rungs[r]["data"]["budget"] for r in RUNG_ORDER if r in rungs]
        assert budgets == sorted(budgets, reverse=True) and len(set(budgets)) == len(budgets), (fam, budgets)
        if top == "opt":
            n_opt += 1
            assert "infeasible" in rungs and rungs["infeasible"]["data"]["budget"] == V - 1
        else:
            assert "infeasible" not in rungs
        if "loose" in rungs:
            assert rungs["loose"]["data"]["budget"] == base["reference"]["baselines"]["round_robin"]["metric"]
        if "near" in rungs:
            assert rungs["near"]["data"]["budget"] == V + (V + 9) // 10
    assert n_opt == STATS["instances"]["families_proven_optimal"] > 0


def test_optimal_witnesses_are_locally_optimal():
    """Necessary condition for optimality: no single AP can switch channel and lower the weight."""
    for inst in INSTANCES.values():
        ref = inst["reference"]
        if not (ref["optimal"] and ref["feasible"]):
            continue
        c = list(ref["witness"])
        base = core.check(inst, c)["metric"]
        for i in range(len(c)):
            for t in (-1, 0, 1):
                if t != c[i]:
                    c2 = c[:i] + [t] + c[i + 1:]
                    assert core.check(inst, c2)["metric"] >= base


# --------------------------------------------------------------------------- stats / tables
def test_stats_match_instances():
    ins = STATS["instances"]
    assert ins["count"] == len(INSTANCES)
    assert {os.path.basename(s["file"]) for s in ins["list"]} == set(INSTANCES)
    assert ins["feasible"] == sum(1 for i in INSTANCES.values() if i["reference"]["feasible"])
    assert ins["infeasible"] == ins["count"] - ins["feasible"]
    for s in ins["list"]:
        inst = INSTANCES[os.path.basename(s["file"])]
        r = inst["reference"]
        assert s["id"] == inst["id"] and s["N"] == inst["data"]["n"] and s["budget"] == inst["data"]["budget"]
        assert s["edges"] == len(inst["data"]["edges"])
        assert (s["feasible"], s["status"], s["optimal"], s["value"], s["lower_bound"], s["method"]) == \
               (r["feasible"], r["status"], r["optimal"], r["value"], r["lower_bound"], r["method"])
        assert s["seconds"] == r["seconds"]
    assert ins["n_min"] == min(i["data"]["n"] for i in INSTANCES.values())
    assert ins["n_max"] == max(i["data"]["n"] for i in INSTANCES.values())
    fams = {f["family"]: f for f in STATS["families"]}
    for inst in INSTANCES.values():
        f = fams[inst["provenance"]["family"]]
        assert f["value"] == inst["reference"]["value"] and f["lower_bound"] == inst["reference"]["lower_bound"]
        assert f["waps"] == [x["wap"] for x in inst["nodes"]] and f["N"] == inst["data"]["n"]
        assert f["graph"] == inst["graph"]
        if inst["reference"]["feasible"]:
            assert f["witness"] == inst["reference"]["witness"]
    assert ins["families_proven_optimal"] == sum(1 for f in fams.values() if f["optimal"])


def test_index_and_family_tables():
    idx = read_csv("data/instances_index.csv")
    assert len(idx) == len(INSTANCES)
    for r in idx:
        inst = INSTANCES[os.path.basename(r["file"])]
        assert r["id"] == inst["id"] and int(r["budget"]) == inst["data"]["budget"]
        assert int(r["value"]) == inst["reference"]["value"] and int(r["feasible"]) == inst["reference"]["feasible"]
    fam = {r["family"]: r for r in read_csv("data/families.csv")}
    for f in STATS["families"]:
        r = fam[f["family"]]
        assert int(r["value"]) == f["value"] and int(r["lower_bound"]) == f["lower_bound"]
        assert r["waps"].split() == f["waps"] and int(r["edges"]) == f["graph"]["edges"]


def test_global_graph_and_sensitivity_from_pairs_table():
    rows = list(PAIRS.values())
    gg = STATS["global_graph"]
    w = [int(r["weight_75_m5"]) for r in rows]
    assert gg["edges"] == sum(1 for x in w if x)
    assert gg["weight_histogram"] == [sum(1 for x in w if x == k) for k in range(1, W_MAX + 1)]
    assert gg["total_weight"] == sum(w)
    for r in rows:
        a, b, c75 = int(r["co_80"]), int(r["co_75"]), int(r["co_70"])
        assert int(r["co_any"]) >= a >= b >= c75 >= 0 and a >= 1   # nested thresholds
        assert int(r["weight_75_m5"]) == weight_rule(b)
    for s in STATS["sensitivity"]:
        col = {-70: "co_70", -75: "co_75", -80: "co_80"}[s["theta_dbm"]]
        e = [r for r in rows if int(r[col]) >= s["m"]]
        assert s["edges"] == len(e)
        assert s["nodes_with_edges"] == len({r["wap_a"] for r in e} | {r["wap_b"] for r in e})
    edges = {(s["theta_dbm"], s["m"]): s["edges"] for s in STATS["sensitivity"]}
    assert edges[(-70, 5)] < edges[(-75, 5)] < edges[(-80, 5)]
    waps = read_csv("data/waps.csv")
    assert len(waps) == 520 == STATS["source"]["waps"]
    deg = defaultdict(int)
    for r in rows:
        if int(r["weight_75_m5"]):
            deg[r["wap_a"]] += 1
            deg[r["wap_b"]] += 1
    assert all(int(r["degree_75_m5"]) == deg[r["wap"]] for r in waps)
    assert gg["max_degree"] == max(deg.values())


def test_fingerprint_counts():
    fc = read_csv("data/fingerprint_counts.csv")
    src = STATS["source"]
    assert sum(int(r["train_rows_raw"]) for r in fc) == src["training_rows"] == 19937
    assert sum(int(r["validation_rows"]) for r in fc) == src["validation_rows"] == 1111
    assert sum(int(r["train_duplicates_removed"]) for r in fc) == src["training_duplicates_removed"]
    assert sum(int(r["fingerprints"]) for r in fc) == src["fingerprints_used"]
    assert len(fc) == src["building_floors"]


# --------------------------------------------------------------------------- provenance / croissant / card
def test_provenance_hashes_match_raw_when_present():
    prov = jload("provenance.json")
    assert prov["dataset"] == "qtl-telecom" and len(prov["sources"]) >= 1
    checked = 0
    for s in prov["sources"]:
        for k in ("url", "sha256", "bytes", "retrieved", "licence", "notes", "file"):
            assert k in s, (s.get("key"), k)
        assert s["retrieved"] == "2026-11-30" and len(s["sha256"]) == 64
        p = os.path.join(DS, s["file"])
        if os.path.exists(p):
            assert os.path.getsize(p) == s["bytes"] and sha256(p) == s["sha256"], s["file"]
            checked += 1
    if not checked:
        pytest.skip("raw/ not present (git-ignored); run build.py to download")


def test_croissant():
    cr = jload("croissant.json")
    ctx = cr["@context"]
    for k in ("sc", "cr", "dct"):
        assert k in ctx
    assert cr["@type"] == "sc:Dataset" and cr["name"] == "qtl-telecom"
    assert cr["license"] == "https://creativecommons.org/licenses/by/4.0/"
    for k in ("description", "url", "citeAs", "distribution", "recordSet"):
        assert cr[k]
    ids = {}
    for d in cr["distribution"]:
        ids[d["@id"]] = d
        if d["@type"] == "cr:FileObject":
            p = os.path.join(DS, d["contentUrl"])
            assert os.path.isfile(p) and sha256(p) == d["sha256"], d["contentUrl"]
            assert d["encodingFormat"] in ("text/csv", "application/json")
        else:
            assert d["@type"] == "cr:FileSet" and glob.glob(os.path.join(DS, d["includes"]))
    for rs in cr["recordSet"]:
        assert rs["@type"] == "cr:RecordSet"
        files = {f["source"]["fileObject"]["@id"] for f in rs["field"]}
        assert len(files) == 1
        fo = ids[files.pop()]
        with open(os.path.join(DS, fo["contentUrl"]), encoding="utf-8") as f:
            header = f.readline().strip().split(",")
        assert [f["name"] for f in rs["field"]] == header
        for f in rs["field"]:
            assert f["@type"] == "cr:Field" and f["dataType"] in ("sc:Text", "sc:Integer", "sc:Float", "sc:Boolean")
            assert f["@id"] == f"{rs['@id']}/{f['name']}" and f["source"]["extract"]["column"] == f["name"]


def test_readme_card():
    with open(os.path.join(DS, "README.md"), encoding="utf-8") as f:
        text = f.read()
    assert text.startswith("---\n")
    fm = text.split("---\n", 2)[1]
    for k in ("pretty_name:", "license: cc-by-4.0", "source_datasets:", "size_categories:", "task_categories:",
              "tags:", "configs:"):
        assert k in fm, k
    for sec in ("## Summary", "## Sources and licences", "## Collection", "## Processing", "## Schema",
                "## Instances", "## Known limitations and biases", "## Intended use", "## Citation"):
        assert sec in text, sec
    assert "@misc{ujiindoorloc_310" in text and "@inproceedings{" in text
    assert f"**{STATS['instances']['count']} instances**" in text
    for inst in INSTANCES.values():
        assert f"`{inst['id'].split('/', 1)[1]}`" in text


# --------------------------------------------------------------------------- raw data (optional)
def test_selection_and_counts_from_raw_when_present():
    """Recompute strong-hearing counts, the WAP ranking and co_75 counts from the raw zip."""
    zp = os.path.join(DS, "raw", "ujiindoorloc.zip")
    if not os.path.exists(zp):
        pytest.skip("raw/ujiindoorloc.zip not present")
    import pandas as pd
    with zipfile.ZipFile(zp) as z:
        tr = pd.read_csv(io.BytesIO(z.read("UJIndoorLoc/trainingData.csv")))
        va = pd.read_csv(io.BytesIO(z.read("UJIndoorLoc/validationData.csv")))
    tr = tr[~tr.duplicated()]
    va = va[~va.duplicated()]
    df = pd.concat([tr, va], ignore_index=True)
    assert len(df) == STATS["source"]["fingerprints_used"]
    waps = [c for c in df.columns if c.startswith("WAP")]
    R = df[waps].to_numpy()
    S = (R != 100) & (R >= THETA)
    Bld, Flr = df["BUILDINGID"].to_numpy(), df["FLOOR"].to_numpy()
    for f in STATS["families"]:
        scope = (Bld == f["building"]) if f["floor"] is None else ((Bld == f["building"]) & (Flr == f["floor"]))
        cnt = S[scope].sum(0)
        order = sorted(range(520), key=lambda k: (-cnt[k], k))[:f["N"]]
        assert [waps[k] for k in order] == f["waps"], f["family"]
        assert f["fingerprints_in_scope"] == int(scope.sum())
    for (a, b), r in itertools.islice(PAIRS.items(), 0, None, 97):
        i, j = waps.index(a), waps.index(b)
        assert int(r["co_75"]) == int((S[:, i] & S[:, j]).sum())


# --------------------------------------------------------------------------- exact solver (optional)
def _compile_rds():
    cc = os.environ.get("CC") or shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
    if not cc:
        pytest.skip("no C compiler")
    tmp = tempfile.mkdtemp(prefix="test-rds3-")
    exe = os.path.join(tmp, "rds3")
    subprocess.run([cc, "-O2", "-o", exe, os.path.join(DS, "solver", "rds3.c")], check=True)
    return tmp, exe


def _run(exe, W, budget, mode):
    n = len(W)
    inp = f"{n} {budget} {mode}\n" + "\n".join(" ".join(map(str, r)) for r in W) + "\n"
    out = subprocess.run([exe], input=inp, capture_output=True, text=True, check=True).stdout.split("\n")
    st, val, lb, nodes, sf = out[0].split()
    return st, int(val), int(lb), [int(x) for x in out[1].split()]


def _matrix(inst):
    n = inst["data"]["n"]
    W = [[0] * n for _ in range(n)]
    for i, j, w in inst["data"]["edges"]:
        W[i][j] = W[j][i] = w
    return W


def test_exact_solver_against_brute_force():
    tmp, exe = _compile_rds()
    try:
        insts = [i for i in INSTANCES.values() if i["provenance"]["rung"] in ("opt", "best")][::4]
        for inst in insts:
            W = _matrix(inst)
            for k in (8, 11):
                sub = np.array([r[:k] for r in W[:k]])
                allc = np.array(list(itertools.product(range(3), repeat=k - 1)), dtype=np.int8)
                allc = np.hstack([np.zeros((len(allc), 1), dtype=np.int8), allc])
                tot = np.zeros(len(allc), dtype=np.int64)
                for i in range(k):
                    for j in range(i + 1, k):
                        if sub[i, j]:
                            tot += sub[i, j] * (allc[:, i] == allc[:, j])
                for mode in (0, 1, 2):
                    st, val, lb, col = _run(exe, sub.tolist(), 10 ** 9, mode)
                    assert st == "OPTIMAL" and val == lb == int(tot.min())
        # re-prove the cheapest proven family optimum from scratch
        fams = [f for f in STATS["families"] if f["optimal"] and f["method"] == "russian-doll"]
        f = min(fams, key=lambda f: f["rds_attempts"][-1]["nodes"])
        if f["rds_attempts"][-1]["nodes"] <= 50_000_000:
            inst = next(i for i in INSTANCES.values() if i["provenance"]["family"] == f["family"])
            mode = {"decreasing weighted degree": 0, "greedy max weight to the prefix": 1,
                    "greedy max weight to the suffix": 2}[f["rds_attempts"][-1]["order"]]
            st, val, lb, col = _run(exe, _matrix(inst), 10 ** 9, mode)
            assert st == "OPTIMAL" and val == f["value"]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
