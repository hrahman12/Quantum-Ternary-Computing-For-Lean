"""qtl-finance dataset package: instances, witnesses, exact counts, provenance, stats, Croissant
and the out-of-sample numbers are checked against the committed files (independently of build.py
where possible)."""
import glob
import hashlib
import importlib.util
import itertools
import json
import math
import os
import sys

import numpy as np
import pandas as pd
import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
from qflux import core  # noqa: E402

D = os.path.join(ROOT, "datasets", "qtl-finance")
FILES = sorted(glob.glob(os.path.join(D, "instances", "*.json")))


def load_json(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


STATS = load_json(os.path.join(D, "stats.json"))
INSTANCES = {os.path.basename(p): core.load(p) for p in FILES}


def beta_factor(inst):
    return next(f for f in inst["data"]["factors"] if f["name"] == "beta")


# --------------------------------------------------------------------------- instances
def test_instance_count_matches_stats():
    assert len(FILES) == STATS["instances"]["count"] > 0
    assert {os.path.basename(s["file"]) for s in STATS["instances"]["list"]} == set(INSTANCES)


@pytest.mark.parametrize("fn", sorted(INSTANCES))
def test_instance_schema_and_witness(fn):
    inst = INSTANCES[fn]
    assert inst["schema"] == core.SCHEMA
    assert inst["template"] == "hedgedWithin" and inst["domain"] == "finance"
    assert inst["id"] == "finance/" + fn[:-5]
    assert inst["trit_meaning"] == {"-1": "short", "0": "flat", "1": "long"}
    d = inst["data"]
    N = len(d["tickers"])
    assert 12 <= N <= 64 and core.n_trits(inst) == N
    assert len(set(d["tickers"])) == N
    names = [f["name"] for f in d["factors"]]
    assert names[:2] == ["dollars", "beta"] and len(set(names)) == len(names)
    for f in d["factors"]:
        assert len(f["coef"]) == N and all(isinstance(c, int) and not isinstance(c, bool) for c in f["coef"])
        assert isinstance(f["tol"], int) and f["tol"] >= 0
        assert isinstance(f.get("lambda", 1), int) and f.get("lambda", 1) > 0
    assert d["factors"][0]["coef"] == [1] * N and d["factors"][0]["tol"] == 0
    for f in d["factors"][2:]:
        assert f["name"].startswith("sector:") and set(f["coef"]) <= {0, 1} and f["tol"] == 0
    if len(d["factors"]) > 2:   # sector factors partition the universe
        assert [sum(col) for col in zip(*[f["coef"] for f in d["factors"][2:]])] == [1] * N
    assert isinstance(d["k"], int) and 0 <= d["k"] <= N
    assert [a["ticker"] for a in inst["assets"]] == d["tickers"]

    ref = inst["reference"]
    assert ref["method"] in ("exhaustive", "cp-sat", "meet-in-the-middle")
    assert ref["optimal"] is True
    if ref["feasible"]:
        w = ref["witness"]
        assert len(w) == N and all(x in (-1, 0, 1) for x in w)
        res = core.check(inst, w)
        assert res["valid"], res
        assert ref["status"] == "OPTIMAL" and ref["value"] == ref["lower_bound"]
        assert abs(sum(a * x for a, x in zip(beta_factor(inst)["coef"], w))) == ref["value"] <= beta_factor(inst)["tol"]
        # the BEG compiler reproduces its own definition on the witness
        beg = core.compile_beg(inst)
        e = sum(f.get("lambda", 1) * sum(a * x for a, x in zip(f["coef"], w)) ** 2 for f in d["factors"])
        e += d.get("mu", 1) * (sum(x * x for x in w) - d["k"]) ** 2
        assert beg.energy(w) == e
    else:
        assert ref["witness"] is None and ref["status"] == "INFEASIBLE"


def test_ladders_go_from_loose_to_optimum():
    groups = {}
    for inst in INSTANCES.values():
        if inst["reference"]["feasible"]:
            key = (len(inst["data"]["tickers"]), inst["provenance"]["family"], inst["data"]["k"])
            groups.setdefault(key, []).append(inst)
    assert groups
    for key, insts in groups.items():
        tols = sorted(beta_factor(i)["tol"] for i in insts)
        vstar = insts[0]["reference"]["value"]
        assert tols[0] == vstar and len(tols) >= 3, key
        assert len({json.dumps(i["reference"]["witness"]) for i in insts}) == 1, key


# --------------------------------------------------------------------------- exact N = 16 counts
def _enumerate16(inst):
    """Count all 3^16 books accepted by the instance and return the lexicographically smallest one
    (-1 < 0 < +1), independently of build.py."""
    d = inst["data"]
    F = np.array([f["coef"] for f in d["factors"]], dtype=np.int64)       # (factors, 16)
    tol = np.array([f["tol"] for f in d["factors"]], dtype=np.int64)
    half = np.array(list(itertools.product((-1, 0, 1), repeat=8)), dtype=np.int64)
    eA, eB = half @ F[:, :8].T, half @ F[:, 8:].T                          # (6561, factors)
    oA, oB = np.abs(half).sum(1), np.abs(half).sum(1)
    total, first = 0, None
    for a in range(0, len(half), 729):
        ok = (oA[a:a + 729, None] + oB[None, :]) >= d["k"]
        for f in range(F.shape[0]):
            ok &= np.abs(eA[a:a + 729, f][:, None] + eB[None, :, f]) <= tol[f]
        total += int(ok.sum())
        if first is None and ok.any():
            i, j = np.unravel_index(int(np.argmax(ok)), ok.shape)   # row-major = lexicographic
            first = list(half[a + i]) + list(half[j])
    return total, first


@pytest.mark.parametrize("fn", ["sp500-n16-dbs-k8-tol0.json", "sp500-n16-db-k16-tol0.json",
                                "sp500-n16-db-k12-tol0.json", "sp500-n16-dbs-k9-tol0.json",
                                "sp500-n16-dbs-k12-tol25.json"])
def test_exhaustive_counts_n16(fn):
    inst = INSTANCES[fn]
    n, first = _enumerate16(inst)
    assert n == inst["reference"]["count"]
    assert (n > 0) == inst["reference"]["feasible"]
    if n and inst["reference"]["value"] == beta_factor(inst)["tol"]:
        # tight rung: the accepted books are exactly the optimal ones, so the canonical witness
        # must be the lexicographically smallest accepted book
        assert [int(x) for x in first] == inst["reference"]["witness"]


def test_counts_csv_matches_instances():
    df = pd.read_csv(os.path.join(D, "data", "n16_exhaustive_counts.csv"))
    for inst in INSTANCES.values():
        if len(inst["data"]["tickers"]) != 16 or inst["data"]["k"] not in set(df["k_min"]):
            continue
        row = df[(df.family == inst["provenance"]["family"]) & (df.k_min == inst["data"]["k"])
                 & (df.tol == beta_factor(inst)["tol"])]
        if len(row):
            assert int(row["books"].iloc[0]) == inst["reference"]["count"]
    assert STATS["exhaustive_n16"]["books_total"] == 3 ** 16


# --------------------------------------------------------------------------- stats.json
def test_stats_agree_with_instances():
    for s in STATS["instances"]["list"]:
        inst = INSTANCES[os.path.basename(s["file"])]
        ref = inst["reference"]
        assert s["id"] == inst["id"]
        assert s["N"] == len(inst["data"]["tickers"]) and s["k"] == inst["data"]["k"]
        assert s["tol"] == beta_factor(inst)["tol"] and s["family"] == inst["provenance"]["family"]
        for key in ("feasible", "method", "status", "optimal", "value", "lower_bound"):
            assert s[key] == ref[key], key
        assert s["count"] == ref.get("count")
        assert s["witness_open"] == (sum(1 for x in ref["witness"] if x) if ref["witness"] else None)
    assert STATS["instances"]["feasible"] + STATS["instances"]["infeasible"] == STATS["instances"]["count"]
    assert STATS["instances"]["infeasible"] >= 1


def test_universes_match_instances():
    for inst in INSTANCES.values():
        N = len(inst["data"]["tickers"])
        assert inst["data"]["tickers"] == STATS["universes"][str(N)]["tickers"]


# --------------------------------------------------------------------------- traceability to data/
def test_betas_trace_to_data_files():
    uni = pd.read_csv(os.path.join(D, "data", "universe_2016.csv"), dtype={"ticker": str}).set_index("ticker")
    ret = pd.read_csv(os.path.join(D, "data", "returns_2016_2017.csv"), dtype={"date": str})
    r16 = ret[ret.date.str.startswith("2016")]
    m = r16["mkt_ew"].values
    mc = m - m.mean()
    inst = INSTANCES["sp500-n48-db-k24-tol0.json"]
    for t, c in zip(inst["data"]["tickers"], beta_factor(inst)["coef"]):
        y = r16[t].values
        b = float(((y - y.mean()) * mc).sum() / (mc * mc).sum())
        assert abs(b - uni.loc[t, "beta_2016"]) < 1e-5
        assert int(uni.loc[t, "beta_coef_x100"]) == c == math.floor(100 * uni.loc[t, "beta_2016"] + 0.5)
    assert len(uni) == STATS["formation"]["names_complete"]
    assert len(r16) == STATS["formation"]["trading_days"]


def test_out_of_sample_numbers_trace_to_returns():
    ret = pd.read_csv(os.path.join(D, "data", "returns_2016_2017.csv"), dtype={"date": str})
    r17 = ret[ret.date.str.startswith("2017")]
    m = r17["mkt_ew"].values
    mc = m - m.mean()
    for bk in STATS["science"]["reference_books"]:
        T = STATS["universes"][str(bk["N"])]["tickers"]
        w = np.array(bk["witness"], dtype=float)
        w /= np.abs(w).sum()
        book = r17[T].values @ w
        beta = float(((book - book.mean()) * mc).sum() / (mc * mc).sum())
        corr = float(np.corrcoef(book, m)[0, 1])
        assert abs(beta - bk["beta_2017"]) < 1e-5, bk["group"]
        assert abs(corr - bk["corr_2017"]) < 1e-4, bk["group"]
    s = STATS["science"]["summary"]
    assert s["reference_books"] == len(s["distinct_books"])
    assert 0 <= s["with_abs_beta_2017_below_random_median"] <= s["reference_books"]


# --------------------------------------------------------------------------- provenance / croissant / card
def test_provenance_hashes():
    prov = load_json(os.path.join(D, "provenance.json"))
    assert prov["sources"]
    for src in prov["sources"]:
        for key in ("url", "sha256", "bytes", "retrieved", "licence", "notes"):
            assert src[key], key
        assert src["url"].startswith("https://") and src["retrieved"] == "2026-11-30"
        p = os.path.join(D, src["file"])
        if not os.path.exists(p):
            pytest.skip(f"{src['file']} not downloaded (run build.py)")
        assert os.path.getsize(p) == src["bytes"]
        assert sha256(p) == src["sha256"]


def test_croissant():
    cr = load_json(os.path.join(D, "croissant.json"))
    for key in ("sc", "cr", "dct"):
        assert key in cr["@context"]
    assert cr["@type"] == "sc:Dataset"
    for key in ("name", "description", "license", "url", "citeAs", "distribution", "recordSet"):
        assert cr[key], key
    ids = set()
    for item in cr["distribution"]:
        ids.add(item["@id"])
        if item["@type"] == "cr:FileObject":
            p = os.path.join(D, item["contentUrl"])
            assert os.path.exists(p) and sha256(p) == item["sha256"], item["contentUrl"]
            assert item["encodingFormat"]
        else:
            assert item["@type"] == "cr:FileSet"
            assert len(glob.glob(os.path.join(D, item["includes"]))) == len(FILES)
    for rs in cr["recordSet"]:
        assert rs["@type"] == "cr:RecordSet" and rs["field"]
        for f in rs["field"]:
            assert f["@type"] == "cr:Field" and f["dataType"].startswith("sc:")
            src = f["source"].get("fileObject") or f["source"].get("fileSet")
            assert src["@id"] in ids
    # CSV columns named in the record sets exist
    for rs in cr["recordSet"]:
        cols = [f["source"]["extract"].get("column") for f in rs["field"]]
        if all(cols):
            fid = rs["field"][0]["source"]["fileObject"]["@id"]
            path = next(i["contentUrl"] for i in cr["distribution"] if i["@id"] == fid)
            assert list(pd.read_csv(os.path.join(D, path), nrows=0).columns) == cols


def test_data_size_and_card_is_current():
    total = sum(os.path.getsize(p) for p in glob.glob(os.path.join(D, "data", "*")))
    assert total < 20 * 1024 * 1024
    spec = importlib.util.spec_from_file_location("qtl_finance_build", os.path.join(D, "build.py"))
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    insts = [INSTANCES[os.path.basename(s["file"])] for s in STATS["instances"]["list"]]
    with open(os.path.join(D, "README.md"), encoding="utf-8") as f:
        assert f.read() == build.card_text(STATS, insts)
    with open(os.path.join(D, "README.md"), encoding="utf-8") as f:
        head = f.read().split("---")[1]
    for key in ("pretty_name:", "license:", "source_datasets:", "size_categories:", "task_categories:",
                "tags:", "configs:"):
        assert key in head
