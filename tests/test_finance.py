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
import re
import subprocess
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
    if ref["feasible"]:
        assert ref["optimal"] is True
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
        if ref["value"] is not None:
            # the beta constraint binds: a proven optimum v* exists and the tolerance is below it
            assert ref["optimal"] is True and ref["lower_bound"] == ref["value"] > beta_factor(inst)["tol"]
        else:
            # the non-beta constraints admit no book: no optimum exists, at any beta tolerance
            assert ref["optimal"] is False and ref["lower_bound"] is None
            assert d["k"] > parity_bound(inst) == ref["parity_bound"]


def parity_bound(inst):
    """Most open positions with dollars and every sector exactly neutral: each sector of n names holds
    at most n - (n mod 2) open positions (half long, half short); without sector factors, N - (N mod 2)."""
    secs = [f["coef"] for f in inst["data"]["factors"] if f["name"].startswith("sector:")]
    if not secs:
        n = len(inst["data"]["tickers"])
        return n - n % 2
    return sum(sum(c) - sum(c) % 2 for c in secs)


def test_infeasible_kinds_and_capacity():
    """Infeasible instances are of two kinds, and the capacity table agrees with the instances."""
    kinds = {}
    for s in STATS["instances"]["list"]:
        inst = INSTANCES[os.path.basename(s["file"])]
        ref = inst["reference"]
        if s["feasible"]:
            assert s["kind"] == "ladder"
            continue
        kinds.setdefault(s["kind"], []).append(s["id"])
        if s["kind"] == "infeasible-tol":
            assert ref["value"] is not None and beta_factor(inst)["tol"] == ref["value"] - 1
        else:
            assert s["kind"] == "infeasible-parity" and ref["value"] is None
            assert beta_factor(inst)["tol"] == STATS["instances"]["ladder_steps"][0]
    assert set(kinds) == {"infeasible-tol", "infeasible-parity"}
    for N, cap in STATS["capacity_dbs"].items():
        dbs = [i for i in INSTANCES.values() if len(i["data"]["tickers"]) == int(N)
               and i["provenance"]["family"] == "dbs"]
        assert {parity_bound(i) for i in dbs} == {cap["parity_bound"]}
        assert sum(cap["sector_sizes"].values()) == int(N)
        assert cap["max_open_beta_tol0"] <= cap["parity_bound"]
        assert cap["beta_binds"] == (cap["vstar_at_parity_bound"] > 0) == (cap["max_open_beta_tol0"] < cap["parity_bound"])
        # an instance above the parity bound exists and is infeasible; every feasible group is within it
        assert any(i["data"]["k"] > cap["parity_bound"] and not i["reference"]["feasible"] for i in dbs)
        assert all(i["data"]["k"] <= cap["parity_bound"] for i in dbs if i["reference"]["feasible"])
        if cap["beta_binds"]:
            kp = cap["parity_bound"]
            g = [i for i in dbs if i["data"]["k"] == kp]
            assert {i["reference"]["value"] for i in g} == {cap["vstar_at_parity_bound"]}
    groups = [b for b in STATS["science"]["reference_books"]]
    assert STATS["instances"]["feasible_groups"] == len(groups)
    assert STATS["instances"]["feasible_groups_vstar_zero"] == sum(1 for b in groups if b["vstar"] == 0)
    assert STATS["instances"]["vstar_nonzero_groups"] == {b["group"]: b["vstar"] for b in groups if b["vstar"] > 0}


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
                                "sp500-n16-db-k12-tol0.json", "sp500-n16-dbs-k10-tol0.json",
                                "sp500-n16-dbs-k10-tol1.json", "sp500-n16-dbs-k12-tol25.json"])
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
        assert inst["id"].endswith(f"-k{s['k']}-tol{s['tol']}")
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
    n = len(m)
    sci = STATS["science"]
    for bk in sci["reference_books"]:
        T = STATS["universes"][str(bk["N"])]["tickers"]
        w = np.array(bk["witness"], dtype=float)
        w /= np.abs(w).sum()
        book = r17[T].values @ w
        beta = float(((book - book.mean()) * mc).sum() / (mc * mc).sum())
        corr = float(np.corrcoef(book, m)[0, 1])
        assert abs(beta - bk["beta_2017"]) < 1e-5, bk["group"]
        assert abs(corr - bk["corr_2017"]) < 1e-4, bk["group"]
        # OLS standard error of the slope, from the residuals (independent of build.py's closed form)
        resid = book - (book.mean() - beta * m.mean()) - beta * m
        se = math.sqrt((resid ** 2).sum() / (n - 2) / (mc * mc).sum())
        assert abs(se - bk["beta_2017_se"]) < 1e-5, bk["group"]
        assert abs(beta / se - bk["beta_2017_t"]) < 1e-3, bk["group"]
        assert bk["beta_2017_consistent_with_zero"] == (abs(beta / se) < sci["z_critical"])
        # position against the random median: binomial SE of the 1,000-draw percentile, +- band
        p = bk["pct_random_with_smaller_abs_beta_2017"] / 100
        pse = 100 * math.sqrt(p * (1 - p) / sci["random_books"])
        assert abs(pse - bk["pct_random_with_smaller_abs_beta_2017_se"]) < 1e-4
        band = sci["random_median_band_se"] * pse
        want = "below" if 100 * p + band < 50 else "above" if 100 * p - band > 50 else "at"
        assert bk["vs_random_median"] == want, bk["group"]
    s = sci["summary"]
    assert s["reference_books"] == len(s["distinct_books"])
    uniq = [b for b in sci["reference_books"] if b["group"] in s["distinct_books"]]
    assert len(uniq) == s["reference_books"]
    for side in ("below", "at", "above"):
        assert s[f"{side}_random_median"] == sum(1 for b in uniq if b["vs_random_median"] == side)
    assert s["beta_2017_consistent_with_zero"] == sum(1 for b in uniq if b["beta_2017_consistent_with_zero"])
    assert s["beta_2017_significant"] == [b["group"] for b in uniq if not b["beta_2017_consistent_with_zero"]]
    assert abs(s["beta_2017_se_mean"] - np.mean([b["beta_2017_se"] for b in uniq])) < 1e-6
    assert abs(s["noise_floor_mean_abs_beta_2017"] - math.sqrt(2 / math.pi) * s["beta_2017_se_mean"]) < 1e-5
    assert "min_ratio_abs_beta_2017_to_2016" not in s       # a noisy estimate over a rounding residue
    for b in sci["reference_books"]:
        e = b.get("exhaustive")
        if e:
            for lab in ("hedged", "population"):
                assert 0 <= e[f"share_abs_t_2017_below_1_96_{lab}"] <= 1
                assert abs(e[f"noise_floor_median_abs_beta_2017_{lab}"]
                           - 0.6744897501960817 * e[f"beta_2017_se_median_{lab}"]) < 1e-5


# --------------------------------------------------------------------------- data caveats recorded in stats
def test_constituent_check_and_survivorship():
    uni = pd.read_csv(os.path.join(D, "data", "universe_2016.csv"), dtype=str, keep_default_na=False)
    flagged = STATS["selection"]["constituent_flagged"]
    got = {r.ticker: r.constituent_check for r in uni.itertuples() if r.constituent_check}
    assert got == {t: why for t, why in flagged.items() if t in set(uni.ticker)}
    assert set(got) == set(STATS["selection"]["constituent_flagged_complete_2016"])
    assert all(uni.set_index("ticker").loc[t, "selection_rank"] == "" for t in got)
    U = set(STATS["universes"]["48"]["tickers"])
    assert not U & set(flagged) and STATS["selection"]["constituent_flagged_above_n48_cutoff"] == []
    cutoff = int(uni.set_index("ticker").loc[STATS["universes"]["48"]["tickers"][-1], "adv_rank_2016"])
    assert all(int(uni.set_index("ticker").loc[t, "adv_rank_2016"]) > cutoff for t in got)
    raw_p = os.path.join(D, "raw", "all_stocks_5yr.csv")
    raw_c = os.path.join(D, "raw", "constituents.csv")
    if not (os.path.exists(raw_p) and os.path.exists(raw_c)):
        pytest.skip("raw files not downloaded (run build.py)")
    px = pd.read_csv(raw_p, usecols=["date", "Name"], dtype=str)
    hist = px.groupby("Name")["date"].agg(["min", "max"])
    last, first = px["date"].max(), px["date"].min()
    src = STATS["sources"]
    assert src["tickers_ending_before_last_date"] == int((hist["max"] < last).sum())
    assert src["tickers_starting_after_first_date"] == int((hist["min"] > first).sum())
    assert src["tickers_first_traded_in_2017"] == {t: d for t, d in hist["min"].items() if d.startswith("2017")}
    # re-derive the constituent check from the raw files
    cons = pd.read_csv(raw_c, dtype=str).set_index("Symbol")
    want = set()
    for t, (lo, _) in hist.iterrows():
        if t not in cons.index:
            continue
        m = re.match(r"\s*(\d{4})", str(cons.loc[t, "Founded"]))
        added = cons.loc[t, "Date added"]
        if (m and int(m.group(1)) > int(lo[:4])) or (isinstance(added, str) and added > last):
            want.add(t)
    assert want == set(flagged)


def test_corporate_action_sensitivity_is_consistent():
    ca = STATS["corporate_action_sensitivity"]
    assert len(ca["events"]) == ca["2016"]["events"] + ca["2017"]["events"]
    assert all(e["return"] < -STATS["sources"]["big_moves_abs_return_above"] for e in ca["events"])
    U = STATS["universes"]["48"]["tickers"]
    assert not any(e["ticker"] in U for e in ca["events"]) and not any(e["in_universes"] for e in ca["events"])
    inst = INSTANCES["sp500-n48-db-k24-tol0.json"]
    coef = dict(zip(inst["data"]["tickers"], beta_factor(inst)["coef"]))
    for c in ca["2016"]["coef_changes_n48"]:
        assert coef[c["ticker"]] == c["coef"] and abs(c["coef_if_missing"] - c["coef"]) >= 1
        assert abs(c["coef_if_missing"] - c["coef"]) <= 100 * ca["2016"]["max_abs_beta_change_n48"] + 1
    assert 0 < ca["2017"]["max_abs_reference_book_beta_2017_change"] <= ca["2017"]["max_abs_beta_change_n48"]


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
    assert cr["url"].startswith("https://github.com/") and cr["url"].endswith("/quantum-lean/datasets/qtl-finance")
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


def test_dataset_url_matches_git_remote():
    """croissant.json's url must point at the repository this checkout comes from."""
    try:
        remote = subprocess.run(["git", "-C", ROOT, "remote", "get-url", "origin"], capture_output=True,
                                text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pytest.skip("git not available")
    m = re.search(r"github\.com[:/]([^/]+)/([^/]+?)(?:\.git)?/?$", remote) or \
        re.search(r"/git/([^/]+)/([^/]+?)(?:\.git)?/?$", remote)
    if not m:
        pytest.skip(f"cannot parse remote {remote!r}")
    owner, repo = m.groups()
    cr = load_json(os.path.join(D, "croissant.json"))
    assert cr["url"].startswith(f"https://github.com/{owner}/{repo}/"), (cr["url"], remote)
