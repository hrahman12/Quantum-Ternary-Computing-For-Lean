#!/usr/bin/env python3
"""Build the qtl-telecom dataset end to end.

    python3 build.py              download (sha256-verified) -> process -> solve -> write everything
    python3 build.py --check      rebuild in memory and compare with the committed files byte for
                                  byte; exit 1 on any difference (nothing is written)
    python3 build.py --retime     like the default, but store the newly measured wall-clock seconds
    python3 build.py --render     re-render README.md and croissant.json from the committed stats.json and
                                  data/ files (no raw data, no solving)

Source: UCI UJIIndoorLoc (Wi-Fi fingerprints of 520 access points in three Universitat Jaume I
buildings). Each instance asks for a 2.4 GHz channel plan for N access points: trit -1 / 0 / +1 =
channel 1 / 6 / 11, valid when the total weight of interfering pairs on the same channel is at most
the budget B (template noClashWithin, see SPEC.md and qflux/core.py).

Pipeline (every step deterministic):
  1. raw/ujiindoorloc.zip and raw/uci_api_dataset_310.json, verified against provenance.json.
  2. Fingerprints = training rows with exact duplicate rows removed + validation rows.
  3. A WAP is *strongly heard* in a fingerprint when its RSSI is >= THETA dBm (+100 = not heard).
     Co-hearing count c_ij = number of fingerprints in which WAPs i and j are both strongly heard.
     Interference edge {i, j} when c_ij >= M_MIN, weight w = min(5, 1 + floor(log2(c_ij / M_MIN))).
  4. Families: for every building (N = 24, 30, 40, 60) and every building floor (N = 24), the N WAPs
     strongly heard in the most fingerprints of that scope (ties: lower WAP number); the edges are
     the global interference edges among them.
  5. Reference solver: exact Russian-doll branch and bound (solver/rds3.c, compiled here with the
     system C compiler; three static vertex orders tried in turn with a fixed node budget). When no
     order finishes: a fixed-seed tabu search for upper bounds, and a lower bound that is the largest
     of (a) the Russian-doll suffix optimum plus a recursive bound on the prefix, (b) the CP-SAT
     bound and (c) a block-partition bound (the vertex order cut into contiguous blocks, each block
     solved exactly; edges inside different blocks are disjoint, so the sum of the block optima is
     at most the optimum). OR-Tools CP-SAT (deterministic: interleave_search, random_seed 0,
     deterministic time limit) runs on every family HINTED with the best plan known, so its value is
     not independent evidence; only its bound (asserted never above the reference value) is.
  6. Budget ladder per family: loose (round-robin plan), near (minimum, or best known, + 10 %,
     rounded up), opt (the proven minimum, or best known when not proven) and, when the minimum is
     proven, infeasible (minimum - 1; no witness).

Re-running reproduces every committed file byte for byte ON THE SAME SOFTWARE STACK: the versions
recorded in stats.json "software" (python, numpy, pandas, networkx, ortools) and any C compiler
(rds3.c uses no floating point and no clocks). Other versions change stats.json "software" and,
through it, croissant.json and README.md; a different networkx may return a different (equally
maximum) clique and a different ortools a different CP-SAT bound. Wall-clock time
(reference.seconds and the *seconds fields of stats.json) is machine-dependent; it is carried over
from the committed files whenever the solver results (status, value, bound, witness, node counts)
are reproduced. Pass --retime to store the new measurements instead.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from collections import OrderedDict
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]  # quantum-lean/
sys.path.insert(0, str(ROOT))
from qflux import core  # noqa: E402

RAW = HERE / "raw"
DATASET = "qtl-telecom"
RETRIEVED = "2026-11-30"
REPO = "https://github.com/hrahman12/EE143-Silicon-Qubits"   # = `git remote get-url origin` (checked by the test)
REPO_URL = f"{REPO}/tree/main/quantum-lean/datasets/{DATASET}"

SOURCES = [
    OrderedDict([
        ("key", "ujiindoorloc"),
        ("role", "data"),
        ("file", "raw/ujiindoorloc.zip"),
        ("url", "https://archive.ics.uci.edu/static/public/310/ujiindoorloc.zip"),
        ("sha256", "893512b82dfd7a7c345d84195b1c8019fbca0fa0d7820ce491ce5aa45ec3782f"),
        ("bytes", 1463759),
        ("retrieved", RETRIEVED),
        ("licence", "CC-BY-4.0"),
        ("licence_evidence",
         "UCI dataset page https://archive.ics.uci.edu/dataset/310/ujiindoorloc (retrieved 2026-11-30), "
         "section 'License': 'This dataset is licensed under a Creative Commons Attribution 4.0 "
         "International (CC BY 4.0) license.' The page is rendered dynamically (its bytes differ between "
         "fetches), so the sentence is quoted here instead of hashing the page."),
        ("notes",
         "UJIIndoorLoc as distributed by the UCI Machine Learning Repository (dataset 310, DOI "
         "10.24432/C5MS59). The zip holds UJIndoorLoc/trainingData.csv (19,937 rows) and "
         "UJIndoorLoc/validationData.csv (1,111 rows), 529 columns each: WAP001..WAP520 RSSI in dBm "
         "(-104..0, +100 = not detected), LONGITUDE, LATITUDE, FLOOR, BUILDINGID, SPACEID, "
         "RELATIVEPOSITION, USERID, PHONEID, TIMESTAMP."),
    ]),
    OrderedDict([
        ("key", "uci-metadata"),
        ("role", "evidence"),
        ("file", "raw/uci_api_dataset_310.json"),
        ("url", "https://archive.ics.uci.edu/api/dataset?id=310"),
        ("sha256", "c0c5115769cc9281993864c39ef5ac5f57d7b2e781d67320234690e940713a36"),
        ("bytes", 64628),
        ("retrieved", RETRIEVED),
        ("licence", "not stated (UCI repository metadata, used here as evidence only; the dataset it "
                    "describes is CC BY 4.0, see source ujiindoorloc)"),
        ("notes",
         "UCI repository metadata for dataset 310: creators, DOI 10.24432/C5MS59, variable description "
         "(RSSI range and the +100 'not detected' code, floor 0..4, building 0..2), the user/phone "
         "tables and the 'citation' field (Torres-Sospedra et al., IPIN 2014) quoted in the card. "
         "It has no licence field; the licence comes from the dataset page (see ujiindoorloc)."),
    ]),
]

# ----------------------------------------------------------------------------- the stated rules
THETA = -75                     # dBm: "strongly heard"
THETAS = (-70, -75, -80)        # sensitivity grid
M_MIN = 5                       # minimum co-hearing fingerprints for an interference edge
M_GRID = (1, 5, 10)             # sensitivity grid for m
W_MAX = 5                       # weight buckets 1..5
BUILDING_SIZES = (24, 30, 40, 60)
FLOOR_SIZE = 24
NOT_HEARD = 100

# ----------------------------------------------------------------------------- solver settings
RDS_MODES = (1, 2, 0)           # static vertex orders tried in turn (see solver/rds3.c)
RDS_MODE_NAMES = {0: "decreasing weighted degree", 1: "greedy max weight to the prefix",
                  2: "greedy max weight to the suffix"}
RDS_BUDGET = 600_000_000        # search nodes per order
LB_BUDGET = 100_000_000         # search nodes per lower-bound sub-call (unproven families)
BLOCK_MODES = (0, 1, 2)         # orders tried, in turn, on a block of the partition bound
BLOCK_BUDGET = 600_000_000      # search nodes per order on a block
PART_MAX_GROW = 12              # at most this many front-block growth steps per family
TABU_ITERS = 200_000
CPSAT_WORKERS = 4
CPSAT_SEED = 0
CPSAT_DET_LIMIT = 10.0          # deterministic time units per CP-SAT call

TRIT_MEANING = OrderedDict([("-1", "channel 1"), ("0", "channel 6"), ("1", "channel 11")])
RUNGS = ("loose", "near", "opt", "best", "infeasible")


# ============================================================================= small utilities
def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _is_scalar(x) -> bool:
    return not isinstance(x, (dict, list))


def dumps(o, ind: int = 0, inline_dicts: bool = False) -> str:
    """Deterministic, compact pretty-printer: lists of scalars on one line, one edge per line,
    small all-scalar dicts inside lists inline."""
    sp = " " * ind
    if isinstance(o, dict):
        if not o:
            return "{}"
        if inline_dicts and all(_is_scalar(v) for v in o.values()):
            return json.dumps(o, ensure_ascii=False)
        items = [f'{sp} {json.dumps(k, ensure_ascii=False)}: {dumps(v, ind + 1)}' for k, v in o.items()]
        return "{\n" + ",\n".join(items) + "\n" + sp + "}"
    if isinstance(o, list):
        if all(_is_scalar(x) for x in o):
            return json.dumps(o, ensure_ascii=False)
        items = [sp + " " + dumps(x, ind + 1, inline_dicts=True) for x in o]
        return "[\n" + ",\n".join(items) + "\n" + sp + "]"
    return json.dumps(o, ensure_ascii=False)


def csv_bytes(header, rows) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(header)
    for r in rows:
        w.writerow(["" if v is None else v for v in r])
    return buf.getvalue().encode("utf-8")


def r6(x: float) -> float:
    return float(f"{x:.6f}")


# ============================================================================= 1. sources
def fetch_sources() -> None:
    RAW.mkdir(exist_ok=True)
    for s in SOURCES:
        path = HERE / s["file"]
        if not path.exists():
            print(f"[fetch] {s['url']}", flush=True)
            tmp = path.with_suffix(path.suffix + ".part")
            req = urllib.request.Request(s["url"], headers={"User-Agent": "qtl-telecom-build/1.0"})
            with urllib.request.urlopen(req, timeout=600) as r, open(tmp, "wb") as f:
                shutil.copyfileobj(r, f, length=1 << 20)
            tmp.rename(path)
        got, n = sha256_file(path), path.stat().st_size
        if got != s["sha256"] or n != s["bytes"]:
            raise SystemExit(f"[fetch] {s['file']}: sha256 {got} / {n} bytes, expected {s['sha256']} / "
                             f"{s['bytes']} (upstream changed? delete the file to re-download)")
        print(f"[fetch] {s['file']} ok (sha256 verified)", flush=True)


def provenance_json() -> bytes:
    prov = OrderedDict([
        ("dataset", DATASET),
        ("sources", SOURCES),
        ("derived_from_sources", "all files in data/ and instances/ are produced by build.py from raw/ujiindoorloc.zip"),
    ])
    return (dumps(prov) + "\n").encode("utf-8")


# ============================================================================= 2. fingerprints
def load_fingerprints():
    with zipfile.ZipFile(HERE / SOURCES[0]["file"]) as z:
        tr = pd.read_csv(io.BytesIO(z.read("UJIndoorLoc/trainingData.csv")))
        va = pd.read_csv(io.BytesIO(z.read("UJIndoorLoc/validationData.csv")))
    waps = [c for c in tr.columns if c.startswith("WAP")]
    assert len(waps) == 520 and list(va.columns) == list(tr.columns)
    raw_counts = {"train": len(tr), "validation": len(va)}
    dup_tr = tr.duplicated(keep="first")
    dup_va = va.duplicated(keep="first")
    meta = dict(raw=raw_counts, dup={"train": int(dup_tr.sum()), "validation": int(dup_va.sum())},
                dup_by_bf=tr[dup_tr].groupby(["BUILDINGID", "FLOOR"]).size().to_dict())
    tr = tr[~dup_tr].copy()
    va = va[~dup_va].copy()
    tr["SPLIT"] = "train"
    va["SPLIT"] = "validation"
    df = pd.concat([tr, va], ignore_index=True)
    return df, waps, meta


# ============================================================================= 3. graphs
def bucket(c: int) -> int:
    """w = min(W_MAX, 1 + floor(log2(c / M_MIN))) for c >= M_MIN, computed in integers."""
    assert c >= M_MIN
    w = 1
    while w < W_MAX and c >= M_MIN * (2 ** w):
        w += 1
    return w


def graph_facts(n: int, edges) -> dict:
    """nodes, edges, max degree, connected components, an exact maximum clique (networkx)."""
    import networkx as nx
    G = nx.Graph()
    G.add_nodes_from(range(n))
    G.add_edges_from((i, j) for i, j, _ in edges)
    clique, _ = nx.max_weight_clique(G, weight=None)
    clique = sorted(int(v) for v in clique)
    deg = [d for _, d in G.degree()]
    comps = list(nx.connected_components(G))
    return OrderedDict([
        ("nodes", n), ("edges", len(edges)), ("total_weight", int(sum(w for *_, w in edges))),
        ("max_degree", int(max(deg) if deg else 0)),
        ("density", r6(2 * len(edges) / (n * (n - 1))) if n > 1 else 0.0),
        ("components", len(comps)),
        ("isolated", sum(1 for c in comps if len(c) == 1)),
        ("max_clique_size", len(clique)), ("max_clique", clique),
        ("clique_min_same_channel_pairs", min_mono_pairs(len(clique))),
    ])


def min_mono_pairs(s: int) -> int:
    """Fewest same-channel pairs among s mutually interfering APs on 3 channels (balanced split)."""
    q, r = divmod(s, 3)
    sizes = [q + 1] * r + [q] * (3 - r)
    return sum(a * (a - 1) // 2 for a in sizes)


# ============================================================================= 5. solvers
class RDS:
    def __init__(self):
        cc = os.environ.get("CC") or shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
        if not cc:
            raise SystemExit("a C compiler (cc/gcc/clang) is needed to build solver/rds3.c")
        self.tmp = tempfile.mkdtemp(prefix="qtl-telecom-rds3-")
        self.exe = os.path.join(self.tmp, "rds3")
        subprocess.run([cc, "-O2", "-o", self.exe, str(HERE / "solver" / "rds3.c")], check=True)
        self.cc = os.path.basename(cc)
        self.cc_version = subprocess.run([cc, "--version"], capture_output=True, text=True).stdout.split("\n")[0]

    def run(self, Wm, budget: int, mode: int) -> dict:
        n = len(Wm)
        inp = f"{n} {budget} {mode}\n" + "\n".join(" ".join(str(int(v)) for v in row) for row in Wm) + "\n"
        t0 = time.perf_counter()
        out = subprocess.run([self.exe], input=inp, capture_output=True, text=True, check=True).stdout.split("\n")
        secs = time.perf_counter() - t0
        st, val, lb, nodes, sf = out[0].split()
        col = [int(x) for x in out[1].split()]
        order = [int(x) for x in out[2].split()]
        sopt = [int(x) for x in out[3].split()]
        assert len(col) == n and len(order) == n
        assert clash(Wm, col) == int(val)
        if mode != 3:
            assert len(sopt) == n - int(sf) and (not sopt or sopt[0] == int(lb))
        return dict(status=st, value=int(val), lb=int(lb), nodes=int(nodes), solved_from=int(sf),
                    colours=col, order=order, suffix_opt=sopt, seconds=secs, mode=mode)

    def solve_block(self, Wm, idx) -> dict:
        """Exact optimum of the sub-graph on vertices idx (block orders BLOCK_MODES in turn, BLOCK_BUDGET
        nodes each); when none finishes, a valid lower bound (suffix optimum + recursive prefix bound)."""
        sub = [[Wm[a][b] for b in idx] for a in idx]
        nodes, lbs = 0, []
        for mode in BLOCK_MODES:
            r = self.run(sub, BLOCK_BUDGET, mode)
            nodes += r["nodes"]
            if r["status"] == "OPTIMAL":
                return dict(value=r["value"], exact=True, how=f"rds3 order '{RDS_MODE_NAMES[mode]}' on the block",
                            nodes=nodes)
            lbs.append(r["lb"] + self.prefix_lb(sub, r["order"], r["solved_from"], mode))
        return dict(value=max(lbs), exact=False, how="rds3 bound (block not finished)", nodes=nodes)

    def prefix_lb(self, Wm, order, k: int, mode: int, depth: int = 0) -> int:
        """Valid lower bound on the optimum of the sub-graph on vertices order[:k] (recursive)."""
        if k <= 1:
            return 0
        idx = order[:k]
        sub = [[Wm[a][b] for b in idx] for a in idx]
        r = self.run(sub, LB_BUDGET, mode)
        if r["status"] == "OPTIMAL":
            return r["value"]
        if depth >= 8:
            return r["lb"]
        return r["lb"] + self.prefix_lb(sub, r["order"], r["solved_from"], mode, depth + 1)

    def close(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


def clash(Wm, col) -> int:
    n = len(Wm)
    return sum(Wm[i][j] for i in range(n) for j in range(i + 1, n) if col[i] == col[j])


def canonical(col) -> list:
    """Relabel colours: first vertex -> trit -1, next new colour -> 0, last -> +1."""
    m, out = {}, []
    for c in col:
        if c not in m:
            m[c] = len(m) - 1
        out.append(m[c])
    return out


def cpsat(n: int, edges, hint) -> dict:
    from ortools.sat.python import cp_model
    m = cp_model.CpModel()
    x = [[m.NewBoolVar(f"x{i}_{c}") for c in range(3)] for i in range(n)]
    for i in range(n):
        m.AddExactlyOne(x[i])
    m.Add(x[0][0] == 1)          # colour symmetry: vertex 0 on colour 0,
    m.Add(x[1][2] == 0)          # vertex 1 on colour 0 or 1
    obj = []
    for i, j, w in edges:
        y = m.NewBoolVar(f"y{i}_{j}")
        for c in range(3):
            m.AddBoolOr([x[i][c].Not(), x[j][c].Not(), y])
        obj.append(w * y)
    m.Minimize(sum(obj))
    for i, t in enumerate(hint):
        for c in range(3):
            m.AddHint(x[i][c], c == t + 1)
    s = cp_model.CpSolver()
    p = s.parameters
    p.num_workers = CPSAT_WORKERS
    p.interleave_search = True
    p.random_seed = CPSAT_SEED
    p.max_deterministic_time = CPSAT_DET_LIMIT
    t0 = time.perf_counter()
    st = s.Solve(m)
    secs = time.perf_counter() - t0
    name = s.StatusName(st)
    assert name in ("OPTIMAL", "FEASIBLE"), name
    col = [next(c for c in range(3) if s.Value(x[i][c])) for i in range(n)]
    return dict(status=name, value=int(round(s.ObjectiveValue())),
                bound=int(math.ceil(s.BestObjectiveBound() - 1e-9)), colours=col, seconds=secs)


def baselines(Wm):
    n = len(Wm)
    rr = [(i % 3) - 1 for i in range(n)]
    gr = []
    for v in range(n):
        cost = {t: sum(Wm[v][u] for u in range(v) if gr[u] == t) for t in (-1, 0, 1)}
        gr.append(min((-1, 0, 1), key=lambda t: (cost[t], t)))
    return rr, gr


def check_bruteforce(rds: RDS, Wm, k: int = 12) -> None:
    """Validate the exact solver on the first k vertices against exhaustive enumeration."""
    import itertools
    sub = np.array([row[:k] for row in Wm[:k]], dtype=np.int64)
    allc = np.array(list(itertools.product(range(3), repeat=k - 1)), dtype=np.int8)
    allc = np.hstack([np.zeros((len(allc), 1), dtype=np.int8), allc])
    tot = np.zeros(len(allc), dtype=np.int64)
    for i in range(k):
        for j in range(i + 1, k):
            if sub[i, j]:
                tot += sub[i, j] * (allc[:, i] == allc[:, j])
    best = int(tot.min())
    for mode in (0, 1, 2):
        r = rds.run(sub.tolist(), RDS_BUDGET, mode)
        assert r["status"] == "OPTIMAL" and r["value"] == best, (mode, r["value"], best)


def proven_suffixes(att) -> dict:
    """{j: proven optimum of the last j vertices of att's order} from one Russian-doll run."""
    n, sf = len(att["order"]), att["solved_from"]
    out = {0: 0}
    for k, v in zip(range(sf, n), att["suffix_opt"]):
        out[n - k] = v
    return out


def partition_bound(rds: RDS, Wm, att_front, att_back) -> dict:
    """Block-partition lower bound on the order p grown from the front (att_front = the mode-1 run).

    For any split of the vertices into blocks, edges inside different blocks are disjoint and all
    weights are non-negative, so OPT >= sum of the block optima. The blocks are contiguous in p:
      * every 2-block split p[:k] | p[k:] whose two optima the Russian-doll runs already proved (the
        mode-1 run proves the suffixes of p; the mode-2 run, whose order is p reversed, proves the
        prefixes of p);
      * when those proven prefixes and suffixes do not meet: 3 blocks, the middle one solved here;
      * growing the dense front block past what the runs proved: k = max(F + 1, n - Bk), k + 1, ...,
        each p[:k] solved here (BLOCK_MODES, BLOCK_BUDGET nodes each) and paired with the proven
        suffix p[k:]; growth stops at the first block that is not finished, after PART_MAX_GROW
        steps, or at k = n - 1.
    Returns the best candidate (ties: the first found, in the order above)."""
    n = len(Wm)
    p = att_front["order"]
    assert att_back["order"] == p[::-1], "mode 2 order must be the mode 1 order reversed"
    pre, suf = proven_suffixes(att_back), proven_suffixes(att_front)
    F, Bk = max(pre), max(suf)
    cands, tried = [], 0

    def add(blocks, vals, hows, exact):
        cands.append(dict(value=sum(vals), blocks=[[s, e] for s, e in blocks], block_values=vals,
                          block_how=hows, exact_blocks=exact))

    for k in range(1, n):
        if k in pre and (n - k) in suf:
            add([(0, k), (k, n)], [pre[k], suf[n - k]],
                ["proven by the Russian-doll run on p reversed", "proven by the Russian-doll run on p"], True)
    if F + Bk < n:
        mid = rds.solve_block(Wm, p[F:n - Bk])
        tried += 1
        add([(0, F), (F, n - Bk), (n - Bk, n)], [pre[F], mid["value"], suf[Bk]],
            ["proven by the Russian-doll run on p reversed", mid["how"], "proven by the Russian-doll run on p"],
            mid["exact"])
    k, steps = max(F + 1, n - Bk), 0
    while k < n and steps < PART_MAX_GROW:
        r = rds.solve_block(Wm, p[:k])
        tried += 1
        steps += 1
        if not r["exact"]:
            break
        add([(0, k), (k, n)], [r["value"], suf[n - k]], [r["how"], "proven by the Russian-doll run on p"], True)
        k += 1
    best = max(cands, key=lambda c: c["value"]) if cands else dict(value=0, blocks=[], block_values=[],
                                                                    block_how=[], exact_blocks=True)
    return OrderedDict([("value", best["value"]), ("order", p),
                        ("blocks", [p[s:e] for s, e in best["blocks"]]),
                        ("block_ranges", best["blocks"]), ("block_values", best["block_values"]),
                        ("block_how", best["block_how"]), ("all_blocks_exact", best["exact_blocks"]),
                        ("proven_prefix_max", F), ("proven_suffix_max", Bk),
                        ("candidates", len(cands)), ("blocks_solved", tried)])


def solve_family(rds: RDS, n: int, edges, Wm) -> dict:
    t0 = time.perf_counter()
    attempts, proven = [], None
    for mode in RDS_MODES:
        r = rds.run(Wm, RDS_BUDGET, mode)
        attempts.append(r)
        if r["status"] == "OPTIMAL":
            proven = r
            break
    rds_seconds = sum(a["seconds"] for a in attempts)
    rr, gr = baselines(Wm)
    out = dict(attempts=attempts, rds_seconds=rds_seconds)
    if proven is not None:
        wit = canonical(proven["colours"])
        cs = cpsat(n, edges, wit)
        assert cs["value"] >= proven["value"], "CP-SAT beat the 'proven' optimum: solver bug"
        assert cs["bound"] <= proven["value"], "CP-SAT bound above the 'proven' optimum: solver bug"
        out.update(optimal=True, value=proven["value"], lower_bound=proven["value"], witness=wit,
                   method="russian-doll", how=f"Russian-doll search, order '{RDS_MODE_NAMES[proven['mode']]}'",
                   proof_how=(f"Russian-doll branch and bound (solver/rds3.c, order "
                              f"'{RDS_MODE_NAMES[proven['mode']]}', {proven['nodes']} search nodes)"),
                   cpsat=cs, tabu=None, lb_detail=None, seconds=rds_seconds)
        return out
    # not proven: best upper bound from RDS incumbents, tabu search and CP-SAT; best lower bound
    tb = rds.run(Wm, TABU_ITERS, 3)
    cands = [(a["value"], f"Russian-doll incumbent (order '{RDS_MODE_NAMES[a['mode']]}', budget exhausted)",
              a["colours"]) for a in attempts]
    cands.append((tb["value"], "tabu search", tb["colours"]))
    best0 = min(cands, key=lambda c: c[0])
    cs = cpsat(n, edges, canonical(best0[2]))
    cands.append((cs["value"], "CP-SAT (hinted with the best colouring above)", cs["colours"]))
    best = min(cands, key=lambda c: c[0])
    lbs = []
    for a in attempts:
        lbs.append(a["lb"] + rds.prefix_lb(Wm, a["order"], a["solved_from"], a["mode"]))
    by_mode = {a["mode"]: a for a in attempts}
    part = partition_bound(rds, Wm, by_mode[1], by_mode[2])
    lb = max(max(lbs), cs["bound"], part["value"])
    assert lb <= best[0]
    lb_detail = OrderedDict([("rds_suffix_prefix", max(lbs)), ("rds_suffix_prefix_per_order", lbs),
                             ("cpsat", cs["bound"]), ("partition", part["value"]), ("partition_detail", part)])
    out.update(optimal=lb == best[0], value=best[0], lower_bound=lb, witness=canonical(best[2]),
               method="russian-doll+tabu+cp-sat", how=best[1], cpsat=cs, tabu=tb, lbs=lbs, lb_detail=lb_detail,
               proof_how=(f"the lower bound {lb} (largest of the Russian-doll suffix + prefix bound, the CP-SAT "
                          f"bound and the block-partition bound) equals the best plan's weight"),
               cpsat_hint_is_witness=best is not cands[-1],
               seconds=time.perf_counter() - t0)
    return out


# ============================================================================= main build
def build(args) -> dict:
    """Return {relative path: bytes} for every generated file."""
    files: dict[str, bytes] = {}
    df, waps, meta = load_fingerprints()
    R = df[waps].to_numpy(dtype=np.int64)
    heard = R != NOT_HEARD
    Bld = df["BUILDINGID"].to_numpy()
    Flr = df["FLOOR"].to_numpy()
    nF = len(df)
    print(f"[data] {nF} fingerprints after removing {meta['dup']['train']} duplicate training rows", flush=True)

    strong = {th: (heard & (R >= th)) for th in THETAS}

    def gram(A):  # exact integer co-occurrence counts via float64 BLAS (all values < 2^53)
        X = A.astype(np.float64)
        return np.rint(X.T @ X).astype(np.int64)
    co = {th: gram(strong[th]) for th in THETAS}
    co_any = gram(heard)
    for th in THETAS:
        np.fill_diagonal(co[th], 0)
    det_any = heard.sum(0)
    np.fill_diagonal(co_any, 0)
    S = strong[THETA]
    C = co[THETA]

    # ---------------------------------------------------------------- fingerprint counts table
    fc_rows = []
    bf_list = sorted({(int(b), int(f)) for b, f in zip(Bld, Flr)})
    for b, f in bf_list:
        m = (Bld == b) & (Flr == f)
        ntr = int((m & (df["SPLIT"].to_numpy() == "train")).sum())
        nva = int((m & (df["SPLIT"].to_numpy() == "validation")).sum())
        fc_rows.append([b, f, ntr + int(meta["dup_by_bf"].get((b, f), 0)), int(meta["dup_by_bf"].get((b, f), 0)),
                        ntr, nva, int(m.sum()), int((heard[m].sum(0) > 0).sum()), int((S[m].sum(0) > 0).sum())])
    files["data/fingerprint_counts.csv"] = csv_bytes(
        ["building", "floor", "train_rows_raw", "train_duplicates_removed", "train_rows", "validation_rows",
         "fingerprints", "waps_heard", "waps_strong"], fc_rows)

    # ---------------------------------------------------------------- global interference graph
    iu = np.triu_indices(520, 1)
    gedges = [(int(i), int(j), bucket(int(C[i, j]))) for i, j in zip(*iu) if C[i, j] >= M_MIN]
    deg75 = np.zeros(520, dtype=np.int64)
    for i, j, _ in gedges:
        deg75[i] += 1
        deg75[j] += 1

    # ---------------------------------------------------------------- WAP table
    lon = df["LONGITUDE"].to_numpy()
    lat = df["LATITUDE"].to_numpy()
    wap_rows = []
    for k, name in enumerate(waps):
        col = R[heard[:, k], k]
        sk = S[:, k]
        per_b = [int(sk[Bld == b].sum()) for b in range(3)]
        if sk.any():
            hb = int(np.argmax(per_b))
            fl = Flr[sk & (Bld == hb)]
            vals, cnts = np.unique(fl, return_counts=True)
            hf = int(vals[np.argmax(cnts)])
            x, y = round(float(lon[sk].mean()), 1), round(float(lat[sk].mean()), 1)
        else:
            hb = hf = x = y = None
        wap_rows.append([name, k, int(det_any[k]), int(strong[-80][:, k].sum()), int(sk.sum()),
                         int(strong[-70][:, k].sum()),
                         (int(np.median(col)) if len(col) and float(np.median(col)).is_integer()
                          else (round(float(np.median(col)), 1) if len(col) else None)),
                         int(col.max()) if len(col) else None, hb, hf, x, y, per_b[0], per_b[1], per_b[2],
                         int(deg75[k])])
    files["data/waps.csv"] = csv_bytes(
        ["wap", "index", "detections", "strong_80", "strong_75", "strong_70", "median_rssi_dbm", "max_rssi_dbm",
         "home_building", "home_floor", "x", "y", "strong_75_b0", "strong_75_b1", "strong_75_b2", "degree_75_m5"],
        wap_rows)

    # ---------------------------------------------------------------- co-hearing pairs table
    pair_rows = []
    c80 = co[-80]
    colocated = 0
    for i, j in zip(*iu):
        i, j = int(i), int(j)
        if c80[i, j] < 1:
            continue
        if C[i, j] >= 1:
            both = S[:, i] & S[:, j]
            med = float(np.median(np.abs(R[both, i] - R[both, j])))
            med = int(med) if med.is_integer() else med
        else:
            med = None
        union = int(det_any[i] + det_any[j] - co_any[i, j])
        jac = round(int(co_any[i, j]) / union, 3) if union else 0.0
        w = bucket(int(C[i, j])) if C[i, j] >= M_MIN else 0
        if w and med is not None and med <= 1 and jac >= 0.9:
            colocated += 1
        pair_rows.append([waps[i], waps[j], int(co_any[i, j]), int(c80[i, j]), int(C[i, j]), int(co[-70][i, j]),
                          jac, med, w])
    files["data/cohearing_pairs.csv"] = csv_bytes(
        ["wap_a", "wap_b", "co_any", "co_80", "co_75", "co_70", "jaccard_any", "median_abs_drssi_75",
         "weight_75_m5"], pair_rows)

    # ---------------------------------------------------------------- sensitivity
    sens = []
    for th in THETAS:
        for m in M_GRID:
            Cm = co[th]
            mask = Cm[iu] >= m
            e = [(int(a), int(b), 1) for a, b in zip(iu[0][mask], iu[1][mask])]
            row = OrderedDict([("theta_dbm", th), ("m", m), ("edges", len(e)),
                               ("nodes_with_edges", int(len({v for a, b, _ in e for v in (a, b)})))])
            if m == M_MIN:
                nodes = sorted({v for a, b, _ in e for v in (a, b)})
                idx = {v: k for k, v in enumerate(nodes)}
                gf = graph_facts(len(nodes), [(idx[a], idx[b], 1) for a, b, _ in e])
                row["max_degree"] = gf["max_degree"]
                row["components"] = gf["components"]
                row["max_clique_size"] = gf["max_clique_size"]
            sens.append(row)
    wh = [sum(1 for *_, w in gedges if w == k) for k in range(1, W_MAX + 1)]
    gnodes = sorted({v for a, b, _ in gedges for v in (a, b)})
    gidx = {v: k for k, v in enumerate(gnodes)}
    gfacts = graph_facts(len(gnodes), [(gidx[a], gidx[b], w) for a, b, w in gedges])
    gfacts["max_clique"] = [waps[gnodes[k]] for k in gfacts["max_clique"]]

    # ---------------------------------------------------------------- families
    fams = []
    for b in range(3):
        for N in BUILDING_SIZES:
            fams.append(dict(fid=f"uji-b{b}-n{N}", building=b, floor=None, N=N))
    for b, f in bf_list:
        fams.append(dict(fid=f"uji-b{b}f{f}-n{FLOOR_SIZE}", building=b, floor=f, N=FLOOR_SIZE))

    prev = {}
    if (HERE / "instances").is_dir():
        for p in sorted((HERE / "instances").glob("*.json")):
            prev[p.name] = json.loads(p.read_text(encoding="utf-8"))
    prev_stats = json.loads((HERE / "stats.json").read_text()) if (HERE / "stats.json").exists() else {}
    prev_fam = {f["family"]: f for f in prev_stats.get("families", [])}

    rds = RDS()
    stats_fams, inst_list, index_rows, fam_rows = [], [], [], []
    try:
        for fam in fams:
            b, f, N = fam["building"], fam["floor"], fam["N"]
            scope = (Bld == b) if f is None else ((Bld == b) & (Flr == f))
            cnt = S[scope].sum(0)
            order = np.lexsort((np.arange(520), -cnt))[:N]
            assert cnt[order[-1]] > 0, f"{fam['fid']}: fewer than {N} WAPs strongly heard"
            sel = [int(k) for k in order]
            edges = []
            for a in range(N):
                for c in range(a + 1, N):
                    cij = int(C[sel[a], sel[c]])
                    if cij >= M_MIN:
                        edges.append([a, c, bucket(cij)])
            Wm = [[0] * N for _ in range(N)]
            for a, c, w in edges:
                Wm[a][c] = Wm[c][a] = w
            check_bruteforce(rds, Wm)
            gf = graph_facts(N, edges)
            res = solve_family(rds, N, edges, Wm)
            rr, gr = baselines(Wm)
            rr_m, gr_m = clash(Wm, rr), clash(Wm, gr)
            V, LB, opt = res["value"], res["lower_bound"], res["optimal"]
            wit = res["witness"]
            assert clash(Wm, [t + 1 for t in wit]) == V
            # keep committed timings when the solver results are reproduced
            pf = prev_fam.get(fam["fid"])
            sig = [[a["mode"], a["status"], a["value"], a["lb"], a["nodes"]] for a in res["attempts"]]
            cs = res["cpsat"]
            cs_sig = [cs["status"], cs["value"], cs["bound"]]
            secs = res["seconds"]
            cs_secs = cs["seconds"]
            lbj = json.loads(json.dumps(res["lb_detail"])) if res["lb_detail"] is not None else None
            if pf and not args.retime and pf.get("rds_attempts_signature") == sig and \
                    pf.get("cpsat_signature") == cs_sig and pf.get("value") == V and pf.get("witness") == wit and \
                    pf.get("lower_bound") == LB and pf.get("lower_bounds") == lbj:
                secs, cs_secs = pf["seconds"], pf["cpsat"]["seconds"]
            label = f"building {b}" + ("" if f is None else f", floor {f}")
            nodes_meta = []
            for k, w_ in enumerate(sel):
                row = wap_rows[w_]
                nodes_meta.append(OrderedDict([
                    ("i", k), ("wap", waps[w_]), ("strong_in_scope", int(cnt[w_])), ("strong_75", row[4]),
                    ("median_rssi_dbm", row[6]), ("home_building", row[8]), ("home_floor", row[9]),
                    ("x", row[10]), ("y", row[11])]))
            fam_stat = OrderedDict([
                ("family", fam["fid"]), ("scope", label), ("building", b), ("floor", f), ("N", N),
                ("fingerprints_in_scope", int(scope.sum())),
                ("waps", [waps[k] for k in sel]),
                ("graph", gf),
                ("round_robin", rr_m), ("greedy", gr_m),
                ("value", V), ("lower_bound", LB), ("optimal", opt),
                ("gap", V - LB), ("lower_bounds", lbj), ("method", res["method"]), ("found_by", res["how"]),
                ("witness", wit),
                ("rds_attempts", [OrderedDict([("order", RDS_MODE_NAMES[a["mode"]]), ("status", a["status"]),
                                               ("value", a["value"]), ("suffix_bound", a["lb"]),
                                               ("solved_from", a["solved_from"]), ("nodes", a["nodes"])])
                                  for a in res["attempts"]]),
                ("rds_attempts_signature", sig),
                ("cpsat", OrderedDict([("status", cs["status"]), ("value", cs["value"]), ("bound", cs["bound"]),
                                       ("seconds", r6(cs_secs))])),
                ("cpsat_signature", cs_sig),
                ("tabu", None if res["tabu"] is None else res["tabu"]["value"]),
                ("seconds", r6(secs)),
            ])
            stats_fams.append(fam_stat)
            fam_rows.append([fam["fid"], label, b, "" if f is None else f, N, int(scope.sum()), len(edges),
                             gf["total_weight"], gf["max_degree"], gf["max_clique_size"], gf["components"],
                             rr_m, gr_m, V, LB, int(opt), res["method"], cs["value"], cs["bound"],
                             " ".join(waps[k] for k in sel)])
            print(f"[solve] {fam['fid']}: N={N} edges={len(edges)} W={gf['total_weight']} clique={gf['max_clique_size']}"
                  f" RR={rr_m} greedy={gr_m} -> value={V} lb={LB} optimal={opt} ({secs:.1f}s; CP-SAT "
                  f"{cs['value']}/{cs['bound']})", flush=True)

            # ------------------------------------------------ ladder
            near = V + (V + 9) // 10
            ladder = []
            if rr_m > near:
                ladder.append(("loose", rr_m))
            if near > V:
                ladder.append(("near", near))
            ladder.append(("opt" if opt else "best", V))
            if opt and V >= 1:
                ladder.append(("infeasible", V - 1))
            for rung, B in ladder:
                iid = f"{fam['fid']}-{rung}"
                feasible = rung != "infeasible"
                if rung == "loose":
                    what = "round-robin plan's clash weight"
                elif rung == "near":
                    what = "minimum + 10 %" if opt else "best known + 10 %"
                elif rung == "opt":
                    what = "proven minimum"
                elif rung == "best":
                    what = "best known, not proven minimal"
                else:
                    what = "proven minimum - 1: no plan exists"
                title = (f"{N} most-heard Wi-Fi access points, UJI {label}: channels 1/6/11 with "
                         f"same-channel interference weight <= {B} ({what})")
                ref = OrderedDict([("method", res["method"]), ("feasible", feasible)])
                if feasible:
                    ref["status"] = "OPTIMAL" if opt else "FEASIBLE"
                else:
                    ref["status"] = "INFEASIBLE"
                ref["optimal"] = opt
                ref["value"] = V
                ref["lower_bound"] = LB
                if feasible:
                    ref["witness"] = wit
                else:
                    ph = res["proof_how"]
                    ref["proof"] = ((f"{ph} proved that the minimum same-channel weight is {V} > budget {B}.")
                                    if res["method"] == "russian-doll" else
                                    (f"{ph[0].upper()}{ph[1:]}, so the minimum same-channel weight is {V} > budget "
                                     f"{B}."))
                ref["seconds"] = r6(secs)
                ref["objective"] = "minimise the total weight of interference edges whose two APs share a channel"
                ref["baselines"] = OrderedDict([
                    ("round_robin", OrderedDict([("witness", rr), ("metric", rr_m),
                                                 ("rule", "trit_i = (i mod 3) - 1 in rank order")])),
                    ("greedy", OrderedDict([("witness", gr), ("metric", gr_m),
                                            ("rule", "rank order; each AP takes the channel with the least weight "
                                                     "to APs already placed (ties: channel 1, then 6)")])),
                ])
                hint_is_wit = res.get("cpsat_hint_is_witness", True)
                ref["crosscheck"] = OrderedDict([
                    ("solver", "OR-Tools CP-SAT"), ("status", cs["status"]), ("value", cs["value"]),
                    ("bound", cs["bound"]), ("seconds", r6(cs_secs)),
                    ("note", f"deterministic run (num_workers={CPSAT_WORKERS}, interleave_search, random_seed="
                             f"{CPSAT_SEED}, max_deterministic_time={CPSAT_DET_LIMIT:g}), hinted with "
                             + ("the witness, so its value equals the reference by construction and is not "
                                "independent evidence; only its bound is a check (never above the reference value)"
                                if hint_is_wit else
                                "the best Russian-doll / tabu plan (its own improved plan became the witness); its "
                                "bound is never above the reference value"))])
                if opt and res["method"] == "russian-doll":
                    ref["notes"] = (f"Exact: {res['how']} proved the minimum ({res['attempts'][-1]['nodes']} search "
                                    f"nodes). Witness canonicalised so that the most-heard AP is on channel 1. "
                                    f"seconds = Russian-doll wall time on the build machine.")
                elif opt:
                    ref["notes"] = (f"Exact: best plan from {res['how']}; {res['proof_how']}. Witness canonicalised "
                                    f"so that the most-heard AP is on channel 1. seconds = all solver wall time for "
                                    f"this family.")
                else:
                    lbd = res["lb_detail"]
                    ref["notes"] = (f"Not proven optimal. Best plan from {res['how']}; lower bound = max(Russian-doll "
                                    f"suffix optimum + recursive prefix bound = {lbd['rds_suffix_prefix']}, CP-SAT "
                                    f"bound = {lbd['cpsat']}, block-partition bound = {lbd['partition']}) = {LB}. "
                                    f"seconds = all solver wall time for this family.")
                inst = OrderedDict([
                    ("schema", core.SCHEMA), ("id", f"telecom/{iid}"), ("template", "noClashWithin"),
                    ("domain", "telecom"), ("title", title), ("trit_meaning", TRIT_MEANING),
                    ("units", OrderedDict([
                        ("weight", f"interference bucket 1..{W_MAX}: w = min({W_MAX}, 1 + floor(log2(c / {M_MIN}))), "
                                   f"c = number of UJIIndoorLoc fingerprints in which both APs were heard at RSSI "
                                   f">= {THETA} dBm"),
                        ("budget", "same units: the sum of w over edges whose two APs share a channel"),
                        ("rssi", "dBm"),
                        ("x, y", "mean LONGITUDE / LATITUDE of the fingerprints where the AP was strongly heard, "
                                 "as published (projected coordinates; the UCI page does not name the system)"),
                    ])),
                    ("data", OrderedDict([("n", N), ("edges", edges), ("budget", B)])),
                    ("nodes", nodes_meta),
                    ("graph", gf),
                    ("provenance", OrderedDict([
                        ("dataset", DATASET),
                        ("source", "UCI UJIIndoorLoc (dataset 310, DOI 10.24432/C5MS59), trainingData.csv + "
                                   "validationData.csv"),
                        ("licence", "CC-BY-4.0"),
                        ("family", fam["fid"]), ("rung", rung),
                        ("scope", OrderedDict([("building", b), ("floor", f),
                                               ("fingerprints", int(scope.sum()))])),
                        ("selection", f"the {N} WAPs strongly heard (RSSI >= {THETA} dBm) in the most fingerprints "
                                      f"of {label} (ties: lower WAP number); node i = rank i"),
                        ("rows", [waps[k] for k in sel]),
                        ("edges_rule", f"edge when both APs are heard at >= {THETA} dBm in at least {M_MIN} of "
                                       f"all {nF} fingerprints (both splits, all buildings, exact duplicate training "
                                       f"rows removed); w = min({W_MAX}, 1 + floor(log2(c / {M_MIN})))"),
                        ("files", ["data/waps.csv", "data/cohearing_pairs.csv", "data/families.csv"]),
                    ])),
                    ("reference", ref),
                ])
                chk = core.check(inst, wit)
                if feasible:
                    assert chk["valid"] and chk["metric"] == V <= B, (iid, chk)
                else:
                    assert not chk["valid"] and B < LB, (iid, chk)
                fn = f"{iid}.json"
                pinst = prev.get(fn)
                if pinst is not None and not args.retime:
                    a = {k: v for k, v in pinst.get("reference", {}).items() if k not in ("seconds", "crosscheck")}
                    bb = {k: v for k, v in json.loads(json.dumps(ref)).items() if k not in ("seconds", "crosscheck")}
                    if a == bb and pinst["reference"].get("crosscheck", {}).get("value") == cs["value"]:
                        ref["seconds"] = pinst["reference"]["seconds"]
                        ref["crosscheck"]["seconds"] = pinst["reference"]["crosscheck"]["seconds"]
                files[f"instances/{fn}"] = (dumps(inst) + "\n").encode("utf-8")
                inst_list.append(OrderedDict([
                    ("id", inst["id"]), ("file", f"instances/{fn}"), ("family", fam["fid"]), ("rung", rung),
                    ("building", b), ("floor", f), ("N", N), ("edges", len(edges)), ("total_weight", gf["total_weight"]),
                    ("budget", B), ("feasible", feasible), ("status", ref["status"]), ("optimal", opt),
                    ("value", V), ("lower_bound", LB), ("method", res["method"]), ("seconds", ref["seconds"])]))
                index_rows.append([inst["id"], f"instances/{fn}", fam["fid"], rung, b, "" if f is None else f, N,
                                   len(edges), gf["total_weight"], B, int(feasible), ref["status"], int(opt), V, LB,
                                   res["method"], " ".join(waps[k] for k in sel),
                                   json.dumps(edges, separators=(",", ":")),
                                   json.dumps(wit, separators=(",", ":")) if feasible else ""])
    finally:
        rds.close()

    files["data/families.csv"] = csv_bytes(
        ["family", "scope", "building", "floor", "N", "fingerprints_in_scope", "edges", "total_weight", "max_degree",
         "max_clique_size", "components", "round_robin", "greedy", "value", "lower_bound", "optimal", "method",
         "cpsat_value", "cpsat_bound", "waps"], fam_rows)
    files["data/instances_index.csv"] = csv_bytes(
        ["id", "file", "family", "rung", "building", "floor", "N", "edges", "total_weight", "budget", "feasible",
         "status", "optimal", "value", "lower_bound", "method", "waps", "edge_list", "witness"], index_rows)

    # ---------------------------------------------------------------- stats
    dets = R[heard]
    ts = pd.to_datetime(df["TIMESTAMP"], unit="s")
    split = df["SPLIT"].to_numpy()
    import ortools
    import networkx
    stats = OrderedDict([
        ("dataset", DATASET),
        ("retrieved", RETRIEVED),
        ("source", OrderedDict([
            ("training_rows", meta["raw"]["train"]), ("validation_rows", meta["raw"]["validation"]),
            ("training_duplicates_removed", meta["dup"]["train"]),
            ("validation_duplicates_removed", meta["dup"]["validation"]),
            ("fingerprints_used", nF), ("waps", len(waps)),
            ("waps_heard", int((det_any > 0).sum())), ("buildings", int(len(set(Bld.tolist())))),
            ("building_floors", len(bf_list)),
            ("fingerprints_with_no_wap", int((heard.sum(1) == 0).sum())),
            ("detections", int(heard.sum())),
            ("rssi_min_dbm", int(dets.min())), ("rssi_max_dbm", int(dets.max())),
            ("rssi_median_dbm", float(np.median(dets))),
            ("readings_at_0_dbm", int((dets == 0).sum())),
            ("users", int(df["USERID"].nunique())), ("phones", int(df["PHONEID"].nunique())),
            ("training_dates_utc", [str(ts[split == "train"].min().date()), str(ts[split == "train"].max().date())]),
            ("validation_dates_utc", [str(ts[split == "validation"].min().date()),
                                      str(ts[split == "validation"].max().date())]),
        ])),
        ("rule", OrderedDict([
            ("theta_dbm", THETA), ("m", M_MIN), ("w_max", W_MAX),
            ("weight", f"min({W_MAX}, 1 + floor(log2(c / {M_MIN})))"),
            ("weight_bins", [[M_MIN * 2 ** (k - 1), (M_MIN * 2 ** k - 1) if k < W_MAX else None] for k in range(1, W_MAX + 1)]),
            ("detections_at_or_above_theta", int(S.sum())),
            ("detections_at_or_above_theta_fraction", r6(S.sum() / heard.sum())),
        ])),
        ("global_graph", OrderedDict([
            ("theta_dbm", THETA), ("m", M_MIN),
            ("nodes_with_edges", gfacts["nodes"]), ("edges", gfacts["edges"]),
            ("total_weight", gfacts["total_weight"]), ("weight_histogram", wh),
            ("max_degree", gfacts["max_degree"]), ("components", gfacts["components"]),
            ("max_clique_size", gfacts["max_clique_size"]), ("max_clique", gfacts["max_clique"]),
            ("clique_min_same_channel_pairs", gfacts["clique_min_same_channel_pairs"]),
            ("pairs_tracking_within_1db", colocated),
            ("pairs_tracking_rule", "edges with median |RSSI_i - RSSI_j| <= 1 dB over their strong co-hearings and "
                                    "co-detection Jaccard >= 0.9 (consistent with one radio exposing several WAP "
                                    "identifiers; not verifiable from the data)"),
        ])),
        ("sensitivity", sens),
        ("families", stats_fams),
        ("instances", OrderedDict([
            ("count", len(inst_list)),
            ("feasible", sum(1 for i in inst_list if i["feasible"])),
            ("infeasible", sum(1 for i in inst_list if not i["feasible"])),
            ("families", len(stats_fams)),
            ("families_proven_optimal", sum(1 for f in stats_fams if f["optimal"])),
            ("families_cpsat_alone_proven", sum(1 for f in stats_fams if f["cpsat"]["status"] == "OPTIMAL")),
            ("n_min", min(i["N"] for i in inst_list)), ("n_max", max(i["N"] for i in inst_list)),
            ("edges_min", min(i["edges"] for i in inst_list)), ("edges_max", max(i["edges"] for i in inst_list)),
            ("list", inst_list),
        ])),
        ("software", OrderedDict([
            ("python", sys.version.split()[0]), ("numpy", np.__version__), ("pandas", pd.__version__),
            ("networkx", networkx.__version__), ("ortools", ortools.__version__),
            ("rds_budget_nodes", RDS_BUDGET), ("lb_budget_nodes", LB_BUDGET), ("tabu_iterations", TABU_ITERS),
            ("rds_orders", [RDS_MODE_NAMES[m] for m in RDS_MODES]),
            ("cpsat", f"num_workers={CPSAT_WORKERS}, interleave_search=true, random_seed={CPSAT_SEED}, "
                      f"max_deterministic_time={CPSAT_DET_LIMIT:g}"),
        ])),
    ])
    files["stats.json"] = (dumps(stats) + "\n").encode("utf-8")
    files["provenance.json"] = provenance_json()
    files["croissant.json"] = croissant(files, stats)
    files["README.md"] = readme(stats, files)
    return files


# ============================================================================= croissant
CSV_FIELDS = {
    "data/waps.csv": ("waps", "One record per WAP identifier (520) in UJIIndoorLoc.", "wap", [
        ("wap", "sc:Text", "WAP column name in UJIIndoorLoc (WAP001..WAP520)"),
        ("index", "sc:Integer", "0-based column index"),
        ("detections", "sc:Integer", "fingerprints in which the WAP was detected (RSSI != +100)"),
        ("strong_80", "sc:Integer", "fingerprints with RSSI >= -80 dBm"),
        ("strong_75", "sc:Integer", "fingerprints with RSSI >= -75 dBm"),
        ("strong_70", "sc:Integer", "fingerprints with RSSI >= -70 dBm"),
        ("median_rssi_dbm", "sc:Float", "median RSSI over detections (dBm)"),
        ("max_rssi_dbm", "sc:Integer", "largest RSSI over detections (dBm)"),
        ("home_building", "sc:Integer", "building with the most strong (>= -75 dBm) detections"),
        ("home_floor", "sc:Integer", "most frequent floor of the strong detections in the home building"),
        ("x", "sc:Float", "mean LONGITUDE of the strong detections (source units)"),
        ("y", "sc:Float", "mean LATITUDE of the strong detections (source units)"),
        ("strong_75_b0", "sc:Integer", "strong detections in building 0"),
        ("strong_75_b1", "sc:Integer", "strong detections in building 1"),
        ("strong_75_b2", "sc:Integer", "strong detections in building 2"),
        ("degree_75_m5", "sc:Integer", "number of interference edges in the global graph (theta -75 dBm, m 5)"),
    ]),
    "data/cohearing_pairs.csv": ("cohearing_pairs", "One record per WAP pair co-heard at >= -80 dBm in at least one "
                                 "fingerprint.", None, [
        ("wap_a", "sc:Text", "first WAP (lower number)"),
        ("wap_b", "sc:Text", "second WAP"),
        ("co_any", "sc:Integer", "fingerprints where both were detected at any RSSI"),
        ("co_80", "sc:Integer", "fingerprints where both were heard at >= -80 dBm"),
        ("co_75", "sc:Integer", "fingerprints where both were heard at >= -75 dBm (the c of the weight rule)"),
        ("co_70", "sc:Integer", "fingerprints where both were heard at >= -70 dBm"),
        ("jaccard_any", "sc:Float", "co_any / (detections_a + detections_b - co_any)"),
        ("median_abs_drssi_75", "sc:Float", "median |RSSI_a - RSSI_b| over the co_75 fingerprints (dB)"),
        ("weight_75_m5", "sc:Integer", "interference weight 1..5 (0 = no edge: co_75 < 5)"),
    ]),
    "data/fingerprint_counts.csv": ("fingerprint_counts", "Fingerprints and heard WAPs per building floor.", None, [
        ("building", "sc:Integer", "BUILDINGID"),
        ("floor", "sc:Integer", "FLOOR"),
        ("train_rows_raw", "sc:Integer", "training rows before de-duplication"),
        ("train_duplicates_removed", "sc:Integer", "exact duplicate training rows removed"),
        ("train_rows", "sc:Integer", "training rows used"),
        ("validation_rows", "sc:Integer", "validation rows used"),
        ("fingerprints", "sc:Integer", "rows used (both splits)"),
        ("waps_heard", "sc:Integer", "WAPs detected at least once on this floor"),
        ("waps_strong", "sc:Integer", "WAPs heard at >= -75 dBm at least once on this floor"),
    ]),
    "data/families.csv": ("families", "One record per instance family (scope + N).", "family", [
        ("family", "sc:Text", "family id"),
        ("scope", "sc:Text", "building or building floor"),
        ("building", "sc:Integer", "BUILDINGID"),
        ("floor", "sc:Integer", "FLOOR (empty for whole-building families)"),
        ("N", "sc:Integer", "access points (trits)"),
        ("fingerprints_in_scope", "sc:Integer", "fingerprints used to rank the WAPs"),
        ("edges", "sc:Integer", "interference edges"),
        ("total_weight", "sc:Integer", "sum of edge weights"),
        ("max_degree", "sc:Integer", "largest vertex degree"),
        ("max_clique_size", "sc:Integer", "size of a maximum clique (exact)"),
        ("components", "sc:Integer", "connected components"),
        ("round_robin", "sc:Integer", "same-channel weight of the round-robin plan"),
        ("greedy", "sc:Integer", "same-channel weight of the greedy plan"),
        ("value", "sc:Integer", "minimum (or best known) same-channel weight"),
        ("lower_bound", "sc:Integer", "proven lower bound"),
        ("optimal", "sc:Integer", "1 if value is proven minimal"),
        ("method", "sc:Text", "reference solver"),
        ("cpsat_value", "sc:Integer", "CP-SAT cross-check value"),
        ("cpsat_bound", "sc:Integer", "CP-SAT cross-check bound"),
        ("waps", "sc:Text", "the N WAPs in node order, space separated"),
    ]),
    "data/instances_index.csv": ("instances_index", "One record per instance file, with its edges and witness (the "
                                 "Hugging Face 'instances' config).", "id", [
        ("id", "sc:Text", "instance id"),
        ("file", "sc:Text", "path of the qtl.instance/v1 JSON file"),
        ("family", "sc:Text", "family id"),
        ("rung", "sc:Text", "loose / near / opt / best / infeasible"),
        ("building", "sc:Integer", "BUILDINGID"),
        ("floor", "sc:Integer", "FLOOR (empty for whole-building families)"),
        ("N", "sc:Integer", "trits"),
        ("edges", "sc:Integer", "interference edges"),
        ("total_weight", "sc:Integer", "sum of edge weights"),
        ("budget", "sc:Integer", "budget B"),
        ("feasible", "sc:Integer", "1 if a plan with weight <= B exists (witness given)"),
        ("status", "sc:Text", "OPTIMAL, FEASIBLE or INFEASIBLE"),
        ("optimal", "sc:Integer", "1 if the family minimum is proven"),
        ("value", "sc:Integer", "family minimum (or best known)"),
        ("lower_bound", "sc:Integer", "proven lower bound"),
        ("method", "sc:Text", "reference solver"),
        ("waps", "sc:Text", "the N WAPs in node order, space separated"),
        ("edge_list", "sc:Text", "data.edges as a JSON array of [i, j, w]"),
        ("witness", "sc:Text", "reference.witness as a JSON array of trits (empty on infeasible rungs)"),
    ]),
}

# fields of the instance JSON files, for the Croissant record set over the FileSet "instance-files"
INSTANCE_FIELDS = [
    ("id", "sc:Text", "$.id", "instance id, telecom/<family>-<rung>"),
    ("family", "sc:Text", "$.provenance.family", "family id"),
    ("rung", "sc:Text", "$.provenance.rung", "loose / near / opt / best / infeasible"),
    ("building", "sc:Integer", "$.provenance.scope.building", "BUILDINGID"),
    ("n", "sc:Integer", "$.data.n", "access points = trits"),
    ("budget", "sc:Integer", "$.data.budget", "budget B (same units as the edge weights)"),
    ("feasible", "sc:Boolean", "$.reference.feasible", "a plan with weight <= B exists (witness given)"),
    ("status", "sc:Text", "$.reference.status", "OPTIMAL, FEASIBLE or INFEASIBLE"),
    ("optimal", "sc:Boolean", "$.reference.optimal", "the family minimum is proven"),
    ("value", "sc:Integer", "$.reference.value", "family minimum (or best known) same-channel weight"),
    ("lower_bound", "sc:Integer", "$.reference.lower_bound", "proven lower bound"),
    ("method", "sc:Text", "$.reference.method", "reference solver"),
    ("title", "sc:Text", "$.title", "one-line description"),
]

CROISSANT_CONTEXT = OrderedDict([
    ("@language", "en"), ("@vocab", "https://schema.org/"), ("sc", "https://schema.org/"),
    ("cr", "http://mlcommons.org/croissant/"), ("rai", "http://mlcommons.org/croissant/RAI/"),
    ("dct", "http://purl.org/dc/terms/"), ("citeAs", "cr:citeAs"), ("column", "cr:column"),
    ("conformsTo", "dct:conformsTo"), ("data", OrderedDict([("@id", "cr:data"), ("@type", "@json")])),
    ("dataType", OrderedDict([("@id", "cr:dataType"), ("@type", "@vocab")])),
    ("equivalentProperty", "cr:equivalentProperty"),
    ("examples", OrderedDict([("@id", "cr:examples"), ("@type", "@json")])),
    ("extract", "cr:extract"), ("field", "cr:field"), ("fileObject", "cr:fileObject"),
    ("fileProperty", "cr:fileProperty"), ("fileSet", "cr:fileSet"),
    ("format", "cr:format"), ("includes", "cr:includes"), ("isLiveDataset", "cr:isLiveDataset"),
    ("jsonPath", "cr:jsonPath"), ("key", "cr:key"), ("md5", "cr:md5"), ("parentField", "cr:parentField"),
    ("path", "cr:path"), ("recordSet", "cr:recordSet"), ("references", "cr:references"), ("regex", "cr:regex"),
    ("repeated", "cr:repeated"), ("replace", "cr:replace"), ("samplingRate", "cr:samplingRate"),
    ("separator", "cr:separator"), ("source", "cr:source"), ("subField", "cr:subField"),
    ("transform", "cr:transform"),
])

CITE_UCI = """@misc{ujiindoorloc_310,
  author       = {Torres-Sospedra, Joaqu{\\'\\i}n and Montoliu, Ra{\\'u}l and Mart{\\'\\i}nez-Us{\\'o}, Adolfo and Arnau, Tomar J. and Avariento, Joan P.},
  title        = {{UJIIndoorLoc}},
  year         = {2014},
  howpublished = {UCI Machine Learning Repository},
  note         = {{DOI}: https://doi.org/10.24432/C5MS59}
}"""
CITE_PAPER = """@inproceedings{torres-sospedra2014ujiindoorloc,
  author    = {Torres-Sospedra, Joaqu{\\'\\i}n and Montoliu, Ra{\\'u}l and Mart{\\'\\i}nez-Us{\\'o}, Adolfo and Arnau, Tomar J. and Avariento, Joan P. and Benedito-Bordonau, Mauri and Huerta, Joaqu{\\'\\i}n},
  title     = {{UJIIndoorLoc}: A New Multi-building and Multi-floor Database for {WLAN} Fingerprint-based Indoor Localization Problems},
  booktitle = {Proceedings of the Fifth International Conference on Indoor Positioning and Indoor Navigation},
  year      = {2014}
}"""


def croissant(files: dict, stats: dict) -> bytes:
    dist = []
    for rel, (rid, desc, _key, _fields) in CSV_FIELDS.items():
        dist.append(OrderedDict([
            ("@type", "cr:FileObject"), ("@id", os.path.basename(rel)), ("name", os.path.basename(rel)),
            ("description", desc), ("contentUrl", rel), ("encodingFormat", "text/csv"),
            ("sha256", sha256_bytes(files[rel]))]))
    dist.append(OrderedDict([
        ("@type", "cr:FileObject"), ("@id", "stats.json"), ("name", "stats.json"),
        ("description", "Every summary number quoted by the dataset card."), ("contentUrl", "stats.json"),
        ("encodingFormat", "application/json"), ("sha256", sha256_bytes(files["stats.json"]))]))
    dist.append(OrderedDict([
        ("@type", "cr:FileSet"), ("@id", "instance-files"), ("name", "instance-files"),
        ("description", "qtl.instance/v1 JSON files (template noClashWithin), one per instance. Besides the "
                        "fields of the record set 'instances', each file holds data.edges ([i, j, w] lists), nodes "
                        "(one object per access point), graph facts, provenance and, in reference, the witness "
                        "(feasible rungs) or the proof (infeasible rungs), baselines and the CP-SAT crosscheck."),
        ("encodingFormat", "application/json"), ("includes", "instances/*.json")]))
    rsets = [OrderedDict([
        ("@type", "cr:RecordSet"), ("@id", "instances"), ("name", "instances"),
        ("description", "One record per instance file (the scalar fields; see the FileSet description for the rest)."),
        ("key", OrderedDict([("@id", "instances/id")])),
        ("field", [OrderedDict([
            ("@type", "cr:Field"), ("@id", f"instances/{name}"), ("name", name), ("description", d),
            ("dataType", dt),
            ("source", OrderedDict([("fileSet", OrderedDict([("@id", "instance-files")])),
                                    ("extract", OrderedDict([("jsonPath", jp)]))]))])
            for name, dt, jp, d in INSTANCE_FIELDS])])]
    for rel, (rid, desc, key, fields) in CSV_FIELDS.items():
        header = files[rel].split(b"\n", 1)[0].decode().split(",")
        assert header == [f[0] for f in fields], (rel, header)
        rs = OrderedDict([("@type", "cr:RecordSet"), ("@id", rid), ("name", rid), ("description", desc)])
        if key:
            rs["key"] = OrderedDict([("@id", f"{rid}/{key}")])
        rs["field"] = [OrderedDict([
            ("@type", "cr:Field"), ("@id", f"{rid}/{name}"), ("name", name), ("description", d), ("dataType", dt),
            ("source", OrderedDict([("fileObject", OrderedDict([("@id", os.path.basename(rel))])),
                                    ("extract", OrderedDict([("column", name)]))]))]) for name, dt, d in fields]
        rsets.append(rs)
    ins = stats["instances"]
    doc = OrderedDict([
        ("@context", CROISSANT_CONTEXT),
        ("@type", "sc:Dataset"),
        ("conformsTo", "http://mlcommons.org/croissant/1.0"),
        ("name", DATASET),
        ("description", f"Wi-Fi channel-planning instances (template noClashWithin; trit -1/0/+1 = 2.4 GHz channel "
                        f"1/6/11) built from real UJIIndoorLoc fingerprints: {ins['count']} instances in "
                        f"{ins['families']} families of {ins['n_min']} to {ins['n_max']} access points, interference "
                        f"edges from co-hearing at >= {THETA} dBm, with exact reference solutions or proven bounds."),
        ("license", "https://creativecommons.org/licenses/by/4.0/"),
        ("url", REPO_URL),
        ("creator", OrderedDict([("@type", "sc:Organization"), ("name", "Quantum LEAN project"), ("url", REPO)])),
        ("version", "1.0.0"),
        ("datePublished", RETRIEVED),
        ("citeAs", CITE_UCI),
        ("isBasedOn", [SOURCES[0]["url"], "https://archive.ics.uci.edu/dataset/310/ujiindoorloc"]),
        ("keywords", ["Wi-Fi", "channel assignment", "graph colouring", "max-3-cut", "UJIIndoorLoc", "ternary",
                      "Lean 4", "benchmark", "quantum-lean"]),
        ("distribution", dist),
        ("recordSet", rsets),
    ])
    return (dumps(doc) + "\n").encode("utf-8")


# ============================================================================= README
def md_table(header, rows) -> str:
    out = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


HF_SPLIT = "train"   # one split per config ("all" is reserved by the Hugging Face datasets library)


def size_category(n: int) -> str:
    """Hugging Face size_categories label for n records."""
    for hi, lab in ((1_000, "n<1K"), (10_000, "1K<n<10K"), (100_000, "10K<n<100K"), (1_000_000, "100K<n<1M")):
        if n < hi:
            return lab
    return "1M<n<10M"


def readme(stats: dict, files: dict) -> bytes:
    src, rule, gg, ins = stats["source"], stats["rule"], stats["global_graph"], stats["instances"]
    fams = stats["families"]
    nb = sum(1 for f in fams if f["floor"] is None)
    nfl = len(fams) - nb
    prov_opt = ins["families_proven_optimal"]
    unproven = [f for f in fams if not f["optimal"]]
    cliques = [f["graph"]["max_clique_size"] for f in fams]
    dens = [f["graph"]["density"] for f in fams]
    sens_rows = [[s["theta_dbm"], s["m"], s["edges"], s["nodes_with_edges"], s.get("max_degree", ""),
                  s.get("components", ""), s.get("max_clique_size", "")] for s in stats["sensitivity"]]
    fam_rows = []
    for f in fams:
        g = f["graph"]
        fam_rows.append([f"`{f['family']}`", f["scope"], f["N"], g["edges"], g["total_weight"], g["max_degree"],
                         g["max_clique_size"], f["round_robin"], f["greedy"],
                         f"**{f['value']}**" + ("" if f["optimal"] else f" (lb {f['lower_bound']})"),
                         "proven" if f["optimal"] else f"gap {f['gap']}",
                         f"{f['cpsat']['value']} / {f['cpsat']['bound']}"])
    inst_rows = [[f"`{i['id'].split('/', 1)[1]}`", i["N"], i["edges"], i["budget"], i["rung"],
                  "yes" if i["feasible"] else "**no**", i["status"], i["value"], i["lower_bound"], i["method"]]
                 for i in ins["list"]]
    fc = list(csv.DictReader(io.StringIO(files["data/fingerprint_counts.csv"].decode())))
    fc_rows = [[r["building"], r["floor"], r["train_rows"], r["train_duplicates_removed"], r["validation_rows"],
                r["waps_heard"], r["waps_strong"]] for r in fc]
    bins = ", ".join(f"w={k + 1}: c in [{lo}, {hi}]" if hi else f"w={k + 1}: c >= {lo}"
                     for k, (lo, hi) in enumerate(rule["weight_bins"]))
    wh = ", ".join(f"w={k + 1}: {c}" for k, c in enumerate(gg["weight_histogram"]))
    cfg_paths = OrderedDict([
        ("instances", "data/instances_index.csv"), ("waps", "data/waps.csv"),
        ("cohearing_pairs", "data/cohearing_pairs.csv"), ("families", "data/families.csv"),
        ("fingerprint_counts", "data/fingerprint_counts.csv")])
    cfg_rows = OrderedDict((c, len(list(csv.DictReader(io.StringIO(files[p].decode("utf-8"))))))
                           for c, p in cfg_paths.items())
    assert cfg_rows["instances"] == ins["count"]
    biggest = max(cfg_rows, key=lambda c: cfg_rows[c])
    size_cat = size_category(cfg_rows[biggest])
    fm = ["---",
          'pretty_name: "QTL Telecom: Wi-Fi channel plans (channels 1/6/11) from real UJIIndoorLoc fingerprints"',
          "license: cc-by-4.0",
          "source_datasets:",
          '  - "UCI Machine Learning Repository: UJIIndoorLoc (dataset 310, DOI 10.24432/C5MS59)"',
          "size_categories:",
          f"  - {size_cat}",
          "task_categories:",
          "  - other",
          "tags:"] + [f"  - {t}" for t in ["telecom", "wifi", "channel-assignment", "graph-coloring", "max-k-cut",
                                            "constraint-satisfaction", "ternary", "lean4", "benchmark",
                                            "quantum-lean"]] + ["configs:"]
    for c, path in cfg_paths.items():
        fm += [f"  - config_name: {c}", "    data_files:", f"      - split: {HF_SPLIT}", f'        path: "{path}"']
    fm.append("---")
    lines = fm + [
        "",
        "# QTL Telecom (`qtl-telecom`)",
        "",
        "<!-- GENERATED by build.py from stats.json. Do not edit README.md by hand. -->",
        "",
        "## Summary",
        "",
        "Real Wi-Fi measurements from the UJIIndoorLoc database (Universitat Jaume I) turned into **2.4 GHz channel "
        "planning** problems for Quantum LEAN (template `noClashWithin`). Each access point (AP) is one trit: "
        "**-1 = channel 1, 0 = channel 6, +1 = channel 11**, the three non-overlapping 2.4 GHz channels. Two APs "
        "interfere when phones heard both strongly in the same fingerprint; a plan is valid when the total weight "
        "of interfering pairs that share a channel is at most the budget B.",
        "",
        f"- **{ins['count']} instances** ({ins['feasible']} feasible with a witness, {ins['infeasible']} proven "
        f"infeasible) in **{ins['families']} families**: {nb} whole-building families (N = "
        f"{', '.join(str(s) for s in BUILDING_SIZES)} per building) and {nfl} single-floor families (N = {FLOOR_SIZE}), "
        f"{ins['n_min']} to {ins['n_max']} trits and {ins['edges_min']} to {ins['edges_max']} interference edges.",
        f"- Every family has a budget ladder: *loose* (what a round-robin plan achieves), *near* (minimum, or best "
        f"known, + 10 %), *opt* (the proven minimum) and *infeasible* (minimum - 1, no plan exists). The minimum is "
        f"**proven for {prov_opt} of {ins['families']} families** by an exact Russian-doll branch and bound; for the "
        f"other {len(unproven)} the top rung is *best* (best plan found), there is no infeasible rung, and the card "
        f"gives a proven lower bound (gaps {min(f['gap'] for f in unproven) if unproven else 0} to "
        f"{max(f['gap'] for f in unproven) if unproven else 0}).",
        f"- The interference graphs are dense (edge density {min(dens):.2f} to {max(dens):.2f}) and maximum cliques "
        f"have {min(cliques)} to {max(cliques)} APs. Any "
        "clique of 4 or more APs already proves that 3 channels cannot be clash-free, so a zero budget is never "
        "feasible here.",
        f"- OR-Tools CP-SAT runs on every family, hinted with the reference plan, so its value equals the reference "
        f"by construction and is not independent evidence; only its bound is a check (asserted never above the "
        f"reference value). Within {CPSAT_DET_LIMIT:g} deterministic-time units it closes its own bound (proves the "
        f"minimum) for {ins['families_cpsat_alone_proven']} of {ins['families']} families.",
        f"- Hugging Face configs (all CSV, because the `datasets` library picks one reader for every config of a "
        f"card): `instances` ({cfg_rows['instances']} rows, `data/instances_index.csv`: one row per instance with "
        f"its edges and witness), "
        + ", ".join(f"`{c}` ({cfg_rows[c]:,} rows)" for c in cfg_paths if c != "instances")
        + f", each with the single split `{HF_SPLIT}`. `size_categories` ({size_cat}) counts the largest config, "
        f"`{biggest}`; the instances number {ins['count']}.",
        "",
        "## Sources and licences",
        "",
        md_table(["source", "file", "sha256", "licence"],
                 [[f"[{s['key']}]({s['url']})", f"`{s['file']}`", f"`{s['sha256'][:16]}…`", s["licence"]]
                  for s in SOURCES]),
        "",
        f"- **UJIIndoorLoc** (UCI dataset 310, DOI [10.24432/C5MS59](https://doi.org/10.24432/C5MS59)), "
        f"retrieved {RETRIEVED}. Licence **CC BY 4.0**: {SOURCES[0]['licence_evidence']}",
        "- The UCI API metadata (`uci_api_dataset_310.json`) supplies the variable description and the citation "
        "quoted below; it carries no licence field.",
        "- This package (derived tables and instances) is released under CC BY 4.0 as well, with attribution to "
        "the UJIIndoorLoc authors.",
        "- Full hashes, sizes and notes: [`provenance.json`](provenance.json).",
        "",
        "## Collection",
        "",
        f"UJIIndoorLoc was collected at Universitat Jaume I. According to the UCI description it "
        f"covers three buildings with 4 or more floors (almost 110,000 m²), was created in 2013 by more than 20 users "
        f"with 25 Android devices, and has 19,937 training/reference and 1,111 validation/test records. Each record "
        f"(fingerprint) holds the RSSI of 520 WAPs (-104 to 0 dBm; +100 = not detected), the position (LONGITUDE, "
        f"LATITUDE, FLOOR, BUILDINGID), the space and relative position, user, phone and a UNIX timestamp.",
        "",
        f"In the files: {src['training_rows']:,} training rows (timestamps {src['training_dates_utc'][0]} to "
        f"{src['training_dates_utc'][1]}, UTC) and {src['validation_rows']:,} validation rows "
        f"({src['validation_dates_utc'][0]} to {src['validation_dates_utc'][1]}); {src['users']} user ids and "
        f"{src['phones']} phone ids; RSSI from {src['rssi_min_dbm']} to {src['rssi_max_dbm']} dBm (median "
        f"{src['rssi_median_dbm']:g} dBm over {src['detections']:,} detections; {src['readings_at_0_dbm']} readings "
        f"are exactly 0 dBm and are kept as given); {src['fingerprints_with_no_wap']} fingerprints detect no WAP.",
        "",
        md_table(["building", "floor", "training rows used", "duplicates removed", "validation rows", "WAPs heard",
                  f"WAPs ≥ {THETA} dBm"], fc_rows),
        "",
        "## Processing",
        "",
        "`python3 build.py` runs every step; `python3 build.py --check` rebuilds in memory and compares byte for byte; "
        "`python3 build.py --render` re-renders this card and `croissant.json` from the committed files.",
        "",
        "**Requirements:** Python 3 with numpy, pandas, networkx and ortools, plus any C compiler (cc, gcc or "
        "clang) for `solver/rds3.c`. **Byte-identical rebuilds need the same software stack**, i.e. the versions "
        f"recorded in `stats.json` → `software` (python {stats['software']['python']}, numpy "
        f"{stats['software']['numpy']}, pandas {stats['software']['pandas']}, networkx "
        f"{stats['software']['networkx']}, ortools {stats['software']['ortools']}). Other versions change "
        "`stats.json` → `software` and through it `croissant.json` and this card; a different networkx may return a "
        "different (equally large) maximum clique and a different ortools a different CP-SAT bound. `rds3.c` uses "
        "integer arithmetic and node budgets only, so its results do not depend on the compiler or the machine. "
        "Wall-clock seconds (`reference.seconds`, the `seconds` fields of `stats.json`) are measurements of the "
        "machine that built the committed files; a rebuild carries them over whenever it reproduces the solver "
        "results, and `--retime` stores new ones.",
        "",
        f"1. **Download and verify** `raw/ujiindoorloc.zip` and `raw/uci_api_dataset_310.json` against the sha256 "
        f"in `provenance.json` (`raw/` is git-ignored).",
        f"2. **Fingerprints.** {src['training_duplicates_removed']} training rows are exact duplicates of an earlier "
        f"row (all 529 columns, timestamp included) and are dropped; the validation file has "
        f"{src['validation_duplicates_removed']}. Both splits are then used together: **{src['fingerprints_used']:,} "
        f"fingerprints**.",
        f"3. **Strong hearing.** A WAP is strongly heard in a fingerprint when its RSSI is ≥ θ = **{THETA} dBm** "
        f"({rule['detections_at_or_above_theta']:,} of {src['detections']:,} detections, "
        f"{100 * rule['detections_at_or_above_theta_fraction']:.1f} %). θ is the middle of the sensitivity grid "
        f"{list(THETAS)}.",
        f"4. **Interference graph.** c_ij = number of fingerprints in which WAPs i and j are both strongly heard. "
        f"Edge when c_ij ≥ **m = {M_MIN}** (a pair must be co-heard in at least {M_MIN} fingerprints, which drops "
        f"one-off co-detections). Weight **w = min({W_MAX}, 1 + floor(log2(c_ij / {M_MIN})))**, i.e. doubling bins: "
        f"{bins}. The global graph has {gg['nodes_with_edges']} WAPs with at least one edge, {gg['edges']:,} edges "
        f"(weights {wh}), maximum degree {gg['max_degree']}, {gg['components']} connected "
        f"component{'s' if gg['components'] != 1 else ''} and a maximum clique of {gg['max_clique_size']} WAPs.",
        f"5. **Families.** For each building and N in {list(BUILDING_SIZES)}, and for each building floor with "
        f"N = {FLOOR_SIZE}: the N WAPs strongly heard in the most fingerprints of that scope (ties: lower WAP "
        f"number). Node i is the WAP of rank i; the edges are the global edges among the selected WAPs.",
        "6. **Reference solution.** `solver/rds3.c` (compiled by build.py with the system C compiler) is an exact "
        "Russian-doll branch and bound for minimum same-channel weight (Verfaillie, Lemaître and Schiex, AAAI 1996): "
        "it solves the sub-problems on ever longer suffixes of a static vertex order and uses their optima as "
        "bounds, with colour symmetry broken. Three orders are tried in turn "
        f"({', '.join(stats['software']['rds_orders'])}), each with a budget of {RDS_BUDGET:,} search nodes; "
        "node budgets (not clocks) make the result deterministic. Before each family it is checked against "
        "exhaustive enumeration of all 3^11 colourings of the first 12 APs. When no order finishes, a fixed-seed "
        f"tabu search ({TABU_ITERS:,} moves) and CP-SAT give the best plan, and the lower bound is the largest of "
        "three valid bounds: (a) a Russian-doll suffix optimum plus a recursive bound on the remaining prefix; "
        "(b) the CP-SAT bound; (c) a **block-partition bound**. For (c) the vertex order p grown from the front "
        "(densest first) is cut into contiguous blocks and each block is solved exactly. Edges inside different "
        "blocks are disjoint and all weights are non-negative, so the sum of the block optima is at most the "
        "optimum. The candidates are every 2-block split whose two optima the Russian-doll runs already proved "
        "(the run on p proves its suffixes, the run on p reversed its prefixes), a 3-block split with the middle "
        "block solved when those do not meet, and front blocks grown one AP at a time past the proven ones "
        f"(each solved with {BLOCK_BUDGET:,} nodes per order; growth stops at the first block that does not "
        f"finish, or after {PART_MAX_GROW} steps). `stats.json` → `families[*].lower_bounds` records each bound, "
        f"the chosen blocks and their optima. CP-SAT ({stats['software']['cpsat']}) runs on every family, "
        "**hinted** with the best plan known before it runs: its value is therefore not independent evidence, "
        "and only its bound is a check (the build asserts that the bound never exceeds the reference value and "
        "that the CP-SAT value is never below it).",
        "7. **Ladder.** loose B = the round-robin plan's same-channel weight (trit_i = (i mod 3) - 1); near B = "
        "value + ceil(value / 10); opt B = value (or *best* when not proven); infeasible B = value - 1 when the "
        "minimum is proven (no witness; `reference.proof` states why). Every witness is checked with "
        "`qflux.core.check` before it is written.",
        "",
        "### Sensitivity of the graph to θ and m",
        "",
        "Global graph over all 520 WAPs (degree, components and maximum clique are over the WAPs with at least one "
        f"edge, for m = {M_MIN}):",
        "",
        md_table(["θ (dBm)", "m", "edges", "WAPs with edges", "max degree", "components", "max clique"], sens_rows),
        "",
        "## Schema",
        "",
        "Each `instances/*.json` file follows `qtl.instance/v1` (SPEC.md §3), template `noClashWithin`:",
        "",
        "- `data.n`: number of APs = trits; `data.edges`: `[i, j, w]` with i < j, w in 1..5; `data.budget`: B. "
        "Valid iff the trits are in {-1, 0, 1} and the sum of w over edges with equal trits is ≤ B.",
        "- `trit_meaning`: -1 = channel 1, 0 = channel 6, 1 = channel 11. `units`: weight rule and coordinates.",
        "- `nodes[i]`: `wap` (UJIIndoorLoc column), `strong_in_scope` (fingerprints of the scope with RSSI ≥ θ, the "
        "ranking key), `strong_75` (all fingerprints), `median_rssi_dbm`, `home_building`, `home_floor`, `x`, `y` "
        "(mean LONGITUDE/LATITUDE of its strong detections, a rough location proxy, not a surveyed AP position).",
        "- `graph`: nodes, edges, total weight, max degree, density, components, an exact maximum clique and the "
        "fewest same-channel pairs that clique forces on 3 channels.",
        "- `provenance`: family, rung, scope, selection and edge rules, `rows` (the UJIIndoorLoc WAP columns in "
        "node order, the same as `nodes[*].wap`), licence.",
        "- `reference`: `method`, `feasible`, `status` (OPTIMAL / FEASIBLE / INFEASIBLE), `optimal`, `value` (family "
        "minimum or best known), `lower_bound`, `witness` (feasible only), `proof` (infeasible only), `seconds`, "
        "`baselines` (round-robin and greedy plans with their weights) and `crosscheck` (CP-SAT).",
        "",
        "Tables in `data/` (the CSV files are described field by field in `croissant.json`): `waps.csv` (520 WAPs), "
        "`cohearing_pairs.csv` (every pair co-heard at ≥ -80 dBm, with counts at -70/-75/-80 dBm, Jaccard, median "
        "RSSI difference and the edge weight), `fingerprint_counts.csv`, `families.csv`, `instances_index.csv`. "
        "`croissant.json` also describes the instance files (record set `instances`, fields read by JSONPath). "
        "`stats.json` holds every number quoted in this card.",
        "",
        "`data/instances_index.csv` is the Hugging Face `instances` config: one row per instance file with its "
        "budget, reference status, value and bound, plus `waps` (node order), `edge_list` (the JSON array "
        "`data.edges`) and `witness` (the JSON array `reference.witness`, empty on infeasible rungs). The instance "
        "files themselves cannot serve as a config: Arrow cannot unify their `reference` objects, which hold "
        "`witness` on feasible rungs and `proof` on infeasible ones.",
        "",
        "## Instances",
        "",
        "Families (value = minimum same-channel weight, or best known with its proven lower bound lb and gap = "
        "value - lb; CP-SAT = value / bound of the hinted CP-SAT run, where only the bound is a check):",
        "",
        md_table(["family", "scope", "N", "edges", "total w", "max deg", "max clique", "round-robin", "greedy",
                  "value", "status", "CP-SAT"], fam_rows),
        "",
        "All instance files:",
        "",
        md_table(["instance", "N", "edges", "budget B", "rung", "feasible", "status", "value", "lower bound",
                  "method"], inst_rows),
        "",
        "## Known limitations and biases",
        "",
        "- **Band and channel are unknown.** UJIIndoorLoc does not say which WAPs are 2.4 GHz or 5 GHz radios, nor "
        "which channel they used in 2013. The instances treat every WAP as a 2.4 GHz radio to be planned on channels "
        "1/6/11; this is a modelling choice, not a fact about the campus network.",
        "- **Co-hearing is a proxy for interference.** Two APs heard strongly by the same phone at the same moment "
        "are likely to interfere with each other's clients, but the data contain no AP-to-AP measurements, traffic, "
        "transmit power or antenna information. The weight buckets are a monotone summary of how often that "
        "happened, not a physical interference power.",
        f"- **One radio, several identifiers.** WAP columns are anonymised identifiers, so several of them may "
        f"belong to one physical AP (for example one per network name). {gg['pairs_tracking_within_1db']} edges of "
        f"the global graph have RSSI that tracks within 1 dB with co-detection Jaccard ≥ 0.9, which is consistent "
        f"with that, but it cannot be verified from the data. Such pairs must share a channel in reality.",
        f"- **Sampling bias.** Counts depend on where and how often people walked: floors and spaces with more "
        f"fingerprints produce larger c_ij. {src['training_duplicates_removed']} duplicated training rows were "
        f"removed; nothing else was filtered or reweighted. Readings of exactly 0 dBm "
        f"({src['readings_at_0_dbm']}) are kept as published.",
        "- **Selection.** Each family keeps only the N most-heard WAPs of its scope; interference from the others "
        "is ignored. Floor families use edges counted over all fingerprints (all floors), not only that floor.",
        "- **Thresholds are choices.** θ, m and the bucketing change the graph a lot (see the sensitivity table); "
        "the instances fix θ = -75 dBm, m = 5.",
        "- **Unproven families.** " + (
            f"{len(unproven)} large families ({', '.join(f['family'] for f in unproven)}) are not solved to proven "
            "optimality; their top rung is the best plan found and the lower bound is reported (gaps "
            + ", ".join(f"{f['family']} {f['gap']}" for f in unproven)
            + "). The bounds are valid but limited by what `rds3.c` can solve within its node budgets, so the true "
            "gaps may be smaller. No infeasible rung is given for them." if unproven else
            "None: every family minimum is proven."),
        "",
        "## Intended use",
        "",
        "- Benchmarks for ternary (3-state) optimisers such as the Quantum LEAN fluxon engine, and for Lean 4 "
        "proofs by `decide` of `∃ c, QFlux.noClashWithin n edges B c = true`, on interference graphs measured in "
        "real buildings rather than random graphs.",
        "- Teaching: weighted 3-colouring / max-3-cut, budget ladders from easy to provably infeasible, and the gap "
        "between heuristics (round-robin, greedy) and exact optima.",
        "- Not intended for planning a real network, and not a statement about Universitat Jaume I's actual "
        "Wi-Fi configuration.",
        "",
        "## Citation",
        "",
        "If you use these instances, cite the original database. The UCI repository lists this dataset entry "
        "(fields as in the page's BibTeX export; author names written as in the page's own citation text, because "
        "the export drops accents and middle initials and separates the authors with commas):",
        "",
        "```bibtex",
        CITE_UCI,
        "```",
        "",
        "and gives this paper as the citation for the dataset (fields exactly as shown on the UCI page; no pages "
        "or DOI are given there, so none are added here):",
        "",
        "```bibtex",
        CITE_PAPER,
        "```",
        "",
    ]
    return ("\n".join(lines)).encode("utf-8")


# ============================================================================= entry point
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="rebuild in memory and compare with committed files")
    ap.add_argument("--retime", action="store_true", help="store newly measured wall-clock seconds")
    ap.add_argument("--render", action="store_true", help="re-render README.md and croissant.json only")
    args = ap.parse_args()
    if args.render:
        files = {f"data/{p.name}": p.read_bytes() for p in sorted((HERE / "data").glob("*"))
                 if p.suffix == ".csv"}
        files["stats.json"] = (HERE / "stats.json").read_bytes()
        stats = json.loads(files["stats.json"])
        out = {"croissant.json": croissant(files, stats), "README.md": readme(stats, files)}
        for rel, b in out.items():
            (HERE / rel).write_bytes(b)
        print("[render] wrote README.md and croissant.json")
        return 0
    fetch_sources()
    t0 = time.time()
    files = build(args)
    print(f"[build] {len(files)} files in {time.time() - t0:.0f} s", flush=True)
    if args.check:
        bad = []
        for rel, b in sorted(files.items()):
            p = HERE / rel
            if not p.exists() or p.read_bytes() != b:
                bad.append(rel)
        committed = {f"instances/{p.name}" for p in (HERE / "instances").glob("*.json")}
        extra = sorted(committed - set(files))
        if bad or extra:
            print("[check] DIFFERENT: " + ", ".join(bad + [f"(stale) {e}" for e in extra]))
            return 1
        print(f"[check] all {len(files)} files identical")
        return 0
    (HERE / "data").mkdir(exist_ok=True)
    inst_dir = HERE / "instances"
    inst_dir.mkdir(exist_ok=True)
    for p in inst_dir.glob("*.json"):
        if f"instances/{p.name}" not in files:
            p.unlink()
    for rel, b in files.items():
        p = HERE / rel
        if not p.exists() or p.read_bytes() != b:
            p.write_bytes(b)
    print(f"[build] wrote {len(files)} files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
