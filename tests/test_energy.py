"""qtl-energy dataset package: instances validate against the schema and the exact checker,
provenance hashes match raw/ (when present), stats.json / index / croissant / card agree with
the committed files, and the processed tables reproduce the instance loads."""
import csv
import glob
import hashlib
import importlib.util
import json
import os
import re
import sys
from collections import defaultdict

import pytest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
from qflux import core  # noqa: E402

DS = os.path.join(ROOT, "datasets", "qtl-energy")
INST_FILES = sorted(glob.glob(os.path.join(DS, "instances", "*.json")))
RUNGS = ["loose", "medium", "opt", "infeasible"]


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


def load_build():
    spec = importlib.util.spec_from_file_location("qtl_energy_build", os.path.join(DS, "build.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_package_layout():
    for rel in ["README.md", "card_template.md", "croissant.json", "provenance.json", "build.py", "stats.json",
                "data/instances_index.csv"]:
        assert os.path.isfile(os.path.join(DS, rel)), rel
    assert len(INST_FILES) >= 18
    total = sum(os.path.getsize(p) for p in glob.glob(os.path.join(DS, "data", "*")))
    total += sum(os.path.getsize(p) for p in INST_FILES)
    assert total < 20 * 1024 * 1024


@pytest.mark.parametrize("path", INST_FILES, ids=[os.path.basename(p) for p in INST_FILES])
def test_instance_schema_and_witness(path):
    inst = core.load(path)
    assert inst["schema"] == core.SCHEMA
    assert inst["template"] == "balancedWithin" and inst["domain"] == "energy"
    assert inst["id"] == "energy/" + os.path.basename(path)[:-5]
    assert inst["trit_meaning"] == {"-1": "phase A", "0": "phase B", "1": "phase C"}
    assert inst["units"]["loads"] == "W"
    loads, tol = inst["data"]["loads"], inst["data"]["tol"]
    N, T = len(loads), len(loads[0])
    assert 12 <= core.n_trits(inst) == N <= 64
    assert all(len(r) == T for r in loads)
    assert all(isinstance(v, int) and not isinstance(v, bool) and v > 0 for r in loads for v in r)
    assert isinstance(tol, int) and tol >= 0
    prov = inst["provenance"]
    assert prov["dataset"] == "qtl-energy" and prov["rung"] in RUNGS
    assert len(prov["rows"]) == N and len(set(prov["rows"])) == N and len(prov["times"]) == T
    assert prov["licence"] == ("CC-BY-SA-4.0" if prov["family"].startswith("bdg2") else "CC-BY-4.0")
    ref = inst["reference"]
    assert ref["method"] == "cp-sat"
    assert isinstance(ref["value"], int) and isinstance(ref["lower_bound"], int)
    assert 0 <= ref["lower_bound"] <= ref["value"]
    if ref["optimal"]:
        assert ref["lower_bound"] == ref["value"]
    if ref["feasible"]:
        w = ref["witness"]
        res = core.check(inst, w)
        assert res["valid"], res
        assert res["metric"] == ref["value"] <= tol
        assert ref["status"] in ("OPTIMAL", "FEASIBLE")
    else:
        # proven infeasible: no witness, tolerance strictly below the proven lower bound
        assert "witness" not in ref
        assert ref["status"] == "INFEASIBLE" and "proof" in ref
        assert tol < ref["lower_bound"]
    # baselines are reproducible with the exact checker
    rr = ref["baselines"]["round_robin"]
    assert rr["witness"] == [(i % 3) - 1 for i in range(N)]
    assert core.check(inst, rr["witness"])["metric"] == rr["metric"] >= ref["value"]
    gr = ref["baselines"]["greedy"]
    assert core.check(inst, gr["witness"])["metric"] == gr["metric"] >= ref["value"]


def test_ladders():
    fams = defaultdict(dict)
    for inst in instances().values():
        fams[inst["provenance"]["family"]][inst["provenance"]["rung"]] = inst
    assert len(fams) >= 6
    for fam, rungs in fams.items():
        assert {"loose", "medium", "opt"} <= set(rungs), fam
        base = rungs["opt"]
        for r in rungs.values():  # same loads, same reference optimum throughout the ladder
            assert r["data"]["loads"] == base["data"]["loads"]
            assert r["reference"]["value"] == base["reference"]["value"]
            assert r["provenance"]["rows"] == base["provenance"]["rows"]
        tols = [rungs[r]["data"]["tol"] for r in RUNGS if r in rungs]
        assert tols == sorted(tols, reverse=True) and len(set(tols)) == len(tols), (fam, tols)
        assert base["data"]["tol"] == base["reference"]["value"]
        assert base["reference"]["feasible"]
        if "infeasible" in rungs:
            inf = rungs["infeasible"]
            assert inf["data"]["tol"] == base["reference"]["value"] - 1
            # the sibling's optimum witness misses the infeasible tolerance by exactly one watt
            assert core.check(inf, base["reference"]["witness"])["metric"] == inf["data"]["tol"] + 1
        else:
            assert base["reference"]["lower_bound"] == 0


def test_beg_energy_on_witness():
    """The compiled BEG energy of the reference plan equals its definition (sum of squares)."""
    for name, inst in instances().items():
        if inst["provenance"]["rung"] != "opt":
            continue
        loads, w = inst["data"]["loads"], inst["reference"]["witness"]
        A, B, C = core.phase_loads(loads, w)
        e = sum((c - a) ** 2 + (3 * (a + c) - 2 * (a + b + c)) ** 2 for a, b, c in zip(A, B, C))
        assert core.compile_beg(inst).energy(w) == e, name


def test_provenance_hashes():
    prov = jload("provenance.json")
    ids = set()
    for s in prov["sources"]:
        for k in ("id", "role", "file", "url", "sha256", "bytes", "retrieved", "licence", "notes"):
            assert k in s, (s.get("id"), k)
        assert re.fullmatch(r"[0-9a-f]{64}", s["sha256"]) and s["retrieved"] == "2026-11-30"
        assert s["role"] in ("data", "evidence") and s["id"] not in ids
        ids.add(s["id"])
    present = [s for s in prov["sources"] if os.path.exists(os.path.join(DS, s["file"]))]
    if not present:
        pytest.skip("raw/ not downloaded (run build.py)")
    for s in present:
        p = os.path.join(DS, s["file"])
        if s["role"] == "data":
            assert os.path.getsize(p) == s["bytes"], s["id"]
            assert sha256(p) == s["sha256"], s["id"]


def test_stats_agree_with_instances():
    stats = jload("stats.json")
    insts = {i["id"]: i for i in instances().values()}
    rows = {r["id"]: r for r in stats["instances"]}
    assert set(rows) == set(insts)
    assert stats["counts"]["instances"] == len(insts)
    assert stats["counts"]["infeasible"] == sum(1 for i in insts.values() if not i["reference"]["feasible"])
    for iid, inst in insts.items():
        r, ref = rows[iid], inst["reference"]
        assert r["tol_W"] == inst["data"]["tol"]
        assert r["feasible"] == ref["feasible"] and r["optimal"] == ref["optimal"]
        assert r["optimum_W"] == ref["value"] and r["lower_bound_W"] == ref["lower_bound"]
        assert r["n_trits"] == len(inst["data"]["loads"]) and r["T"] == len(inst["data"]["loads"][0])
        assert r["round_robin_W"] == ref["baselines"]["round_robin"]["metric"]
        assert r["greedy_W"] == ref["baselines"]["greedy"]["metric"]
        assert r["seconds"] == ref["seconds"] and r["status"] == ref["status"]
        f = stats["families"][inst["provenance"]["family"]]
        loads = inst["data"]["loads"]
        S = sum(map(sum, loads))
        assert f["total_W_sum"] == S
        assert f["hourly_totals_W"] == [sum(row[t] for row in loads) for t in range(len(loads[0]))]
        assert abs(f["mean_phase_load_W"] - S / (3 * len(loads[0]))) < 1e-3
        assert f["optimum_W"] == ref["value"] and f["round_robin_W"] == r["round_robin_W"]
        assert f["rungs"][inst["provenance"]["rung"]] == inst["data"]["tol"]


def test_index_csv():
    idx = read_csv("data/instances_index.csv")
    assert len(idx) == len(INST_FILES)
    for r in idx:
        p = os.path.join(DS, r["file"])
        assert os.path.isfile(p)
        assert sha256(p) == r["sha256"], r["file"]
        assert core.load(p)["id"] == r["id"]


def test_croissant():
    cro = jload("croissant.json")
    ctx = cro["@context"]
    for k in ("sc", "cr", "dct"):
        assert k in ctx
    assert cro["@type"] == "sc:Dataset"
    assert cro["conformsTo"] == "http://mlcommons.org/croissant/1.0"
    for k in ("name", "description", "license", "url", "citeAs", "distribution", "recordSet"):
        assert cro[k], k
    ids = [d["@id"] for d in cro["distribution"]]
    assert len(ids) == len(set(ids))
    prov = {s["url"]: s for s in jload("provenance.json")["sources"]}
    headers = {}
    n_local = 0
    for d in cro["distribution"]:
        if d["@type"] == "cr:FileSet":
            assert glob.glob(os.path.join(DS, d["includes"]))
            continue
        assert d["@type"] == "cr:FileObject"
        for k in ("contentUrl", "sha256", "encodingFormat"):
            assert d[k], (d["@id"], k)
        if d["contentUrl"].startswith("http"):
            s = prov[d["contentUrl"]]  # remote source: must be the hashed provenance entry
            assert s["sha256"] == d["sha256"]
            p = os.path.join(DS, s["file"])
            if os.path.exists(p):
                assert os.path.getsize(p) == s["bytes"]
        else:
            n_local += 1
            p = os.path.join(DS, d["contentUrl"])
            assert sha256(p) == d["sha256"], d["contentUrl"]
            assert d["contentSize"] == f"{os.path.getsize(p)} B"
            if d["encodingFormat"] == "text/csv":
                with open(p, newline="") as f:
                    headers[d["@id"]] = next(csv.reader(f))
    assert n_local >= 7
    rs_ids = set()
    for rs in cro["recordSet"]:
        assert rs["@type"] == "cr:RecordSet" and rs["@id"] not in rs_ids
        rs_ids.add(rs["@id"])
        for fld in rs["field"]:
            assert fld["@type"] == "cr:Field" and fld["dataType"].startswith("sc:")
            src = fld["source"]
            if "fileObject" in src:
                fid = src["fileObject"]["@id"]
                assert fid in ids
                assert src["extract"]["column"] in headers[fid], (fid, src["extract"]["column"])
            else:
                assert src["fileSet"]["@id"] in ids and src["extract"]["jsonPath"].startswith("$.")


def test_card_and_rendering_reproducible():
    with open(os.path.join(DS, "README.md")) as f:
        card = f.read()
    m = re.match(r"---\n(.*?)\n---\n", card, re.S)
    assert m
    fm = m.group(1)
    for k in ("pretty_name:", "license:", "source_datasets:", "size_categories:", "task_categories:", "tags:", "configs:"):
        assert re.search(r"^" + re.escape(k), fm, re.M), k
    for sec in ("Summary", "Sources and licences", "Collection", "Processing", "Schema", "Instances",
                "Known limitations and biases", "Intended use", "Citation"):
        assert re.search(r"^## " + re.escape(sec) + r"\s*$", card, re.M), sec
    for p in INST_FILES:
        assert f"`{core.load(p)['id']}`" in card
    assert "@ARTICLE{Miller2020-yc" in card and "10.24432/C58C86" in card
    # README, croissant.json and the index are pure functions of the committed stats + files
    build = load_build()
    files = build.render_only()
    for rel in ("README.md", "croissant.json", "data/instances_index.csv"):
        with open(os.path.join(DS, rel), "rb") as f:
            assert f.read() == files[rel], rel


def test_tables_reproduce_instance_loads():
    insts = {i["provenance"]["family"] + "-" + i["provenance"]["rung"]: i for i in instances().values()}
    clients = {r["client"]: r for r in read_csv("data/uci_2014_clients.csv")}
    assert len(clients) == 370
    uci_day = {r["client"]: r for r in read_csv("data/uci_peakday_hourly.csv")}
    bdg_day = {r["building_id"]: r for r in read_csv("data/bdg2_panther_peakday_hourly.csv")}
    hours = [f"h{h:02d}_W" for h in range(24)]
    stats = jload("stats.json")
    for key, inst in insts.items():
        prov, loads = inst["provenance"], inst["data"]["loads"]
        if prov["family"].startswith("uci-peak"):
            for cid, row in zip(prov["rows"], loads):
                c = clients[cid]
                assert c["complete_2014"] == "1" and c["small_pool"] == "1"
                assert prov["family"] in c["families"].split(";")
                assert row == [int(c["design_load_W"])] == [max(int(uci_day[cid][h]) for h in hours)]
        elif prov["family"] == "uci-24x24h":
            assert prov["rows"] == insts["uci-peak-24-opt"]["provenance"]["rows"]
            for cid, row in zip(prov["rows"], loads):
                assert row == [int(uci_day[cid][h]) for h in hours]
                assert uci_day[cid]["date"] == prov["day"] == stats["uci"]["peak_day"]
        else:
            for bid, row in zip(prov["rows"], loads):
                assert row == [int(bdg_day[bid][h]) for h in hours]
                assert bdg_day[bid]["date"] == prov["day"] == stats["bdg2"]["peak_day"]
    # the selection rules quoted in the card hold on the tables
    pool = sorted(c for c, r in clients.items() if r["small_pool"] == "1")
    assert len(pool) == stats["uci"]["n_small_pool"]
    for N in (12, 24, 36, 48):
        assert insts[f"uci-peak-{N}-opt"]["provenance"]["rows"] == [pool[(i * len(pool)) // N] for i in range(N)]
    sysh = read_csv("data/uci_2014_system_hourly.csv")
    assert len(sysh) == 8760
    top = max(sysh, key=lambda r: int(r["demand_W"]))
    assert top["hour_start"] == stats["uci"]["system_peak_hour"]
    days = read_csv("data/bdg2_panther_lodging_days.csv")
    full = [d for d in days if d["all_complete"] == "1"]
    assert len(full) == stats["bdg2"]["n_all_complete_days"]
    assert max(full, key=lambda d: int(d["group_Wh"]))["date"] == stats["bdg2"]["peak_day"]
    blds = sorted(r["building_id"] for r in read_csv("data/bdg2_panther_lodging_buildings.csv"))
    sel = insts["bdg2-panther-24x24h-opt"]["provenance"]["rows"]
    assert sel == [blds[(i * len(blds)) // 24] for i in range(24)]


def _all_plans(n):
    import numpy as np

    return (np.indices((3,) * n).reshape(n, -1).T - 1).astype(np.int64)  # 3^n x n trits


def _phase_diffs(w, plans):
    import numpy as np

    w = np.asarray(w, dtype=np.int64)
    A = ((plans == -1) * w).sum(axis=1)
    B = ((plans == 0) * w).sum(axis=1)
    C = ((plans == 1) * w).sum(axis=1)
    return A - B, B - C


def test_single_step_optima_independently():
    """Independent of CP-SAT: exhaustive search (N=12) and meet-in-the-middle (N=24) reproduce the
    single-time-step optima, including the infeasibility of optimum - 1."""
    np = pytest.importorskip("numpy")
    insts = {i["provenance"]["family"] + "-" + i["provenance"]["rung"]: i for i in instances().values()}
    # N = 12: all 3^12 plans
    w12 = [r[0] for r in insts["uci-peak-12-opt"]["data"]["loads"]]
    d, e = _phase_diffs(w12, _all_plans(12))
    best = np.max(np.abs(np.stack([d, e, d + e])), axis=0).min()
    assert int(best) == insts["uci-peak-12-opt"]["reference"]["value"]
    # N = 24: split into two halves of 12; plan imbalance = max(|d1+d2|, |e1+e2|, |d1+d2+e1+e2|)
    w24 = [r[0] for r in insts["uci-peak-24-opt"]["data"]["loads"]]
    plans = _all_plans(12)
    d1, e1 = _phase_diffs(w24[:12], plans)
    d2, e2 = _phase_diffs(w24[12:], plans)
    K = int(4 * sum(w24)) + 1
    keys2 = np.unique(d2 * K + e2)

    def feasible(v):
        for dd in range(-v, v + 1):
            for ee in range(-v, v + 1):
                if abs(dd + ee) > v:
                    continue
                q = (dd - d1) * K + (ee - e1)
                pos = np.searchsorted(keys2, q)
                pos[pos == len(keys2)] = 0
                if np.any(keys2[pos] == q):
                    return True
        return False

    opt = insts["uci-peak-24-opt"]["reference"]["value"]
    assert feasible(opt)
    assert not any(feasible(v) for v in range(opt))


def test_system_hourly_dst_rows():
    """The two daylight-saving artifact hours are flagged, match stats.json, and are not the peak."""
    stats = jload("stats.json")
    sysh = read_csv("data/uci_2014_system_hourly.csv")
    flagged = {r["hour_start"]: r for r in sysh if r["dst_note"]}
    rows = stats["uci"]["dst_rows"]
    assert set(flagged) == {v["hour_start"] for v in rows.values()}
    pos = {r["hour_start"]: i for i, r in enumerate(sysh)}
    for v in rows.values():
        i = pos[v["hour_start"]]
        assert sysh[i]["dst_note"] == v["note"] and int(sysh[i]["demand_W"]) == v["demand_W"]
        assert int(sysh[i - 1]["demand_W"]) == v["previous_hour_W"] and int(sysh[i + 1]["demand_W"]) == v["next_hour_W"]
    assert stats["uci"]["system_peak_hour"] not in flagged
    u = stats["uci"]
    assert u["n_complete_with_dst_zeros"] + u["n_complete_dst_constant"] + u["n_complete_dst_other"] == u["n_complete_2014"]


def test_quoted_source_stats():
    """Cross-check and quoted-fact numbers are internally consistent (and match raw/ when present)."""
    b = jload("stats.json")["bdg2"]
    cc = b["cleaned_check"]
    assert cc["day_cells"] == b["n_selected"] * 24
    assert cc["day_identical"] <= cc["day_same_W"] <= cc["day_kept"] <= cc["day_cells"]
    assert cc["period_dropped"] <= cc["period_raw_readings"]
    assert abs(cc["period_dropped_pct"] - 100 * cc["period_dropped"] / cc["period_raw_readings"]) < 0.01
    readme = os.path.join(DS, "raw", "bdg2_README.md")
    if os.path.exists(readme):
        with open(readme, encoding="utf-8") as f:
            text = f.read()
        assert f"made up of {b['readme_n_meters']:,} energy meters from {b['readme_n_buildings']:,} buildings" in text
        assert re.search(rf"from {b['readme_n_sites']} sites across\s+North America and Europe", text)


def _half_even(x):
    from decimal import ROUND_HALF_EVEN, Decimal

    return int(x.quantize(Decimal(1), rounding=ROUND_HALF_EVEN))


def test_bdg2_loads_exact_from_raw():
    """Each BDG2 load equals kWh x 1000 of the raw source string, rounded half to even, exactly."""
    from decimal import Decimal, localcontext

    path = os.path.join(DS, "raw", "bdg2_electricity.csv")
    if not os.path.exists(path):
        pytest.skip("raw/ not downloaded (run build.py)")
    inst = core.load(os.path.join(DS, "instances", "bdg2-panther-24x24h-opt.json"))
    rows, day = inst["provenance"]["rows"], inst["provenance"]["day"]
    with open(path) as f:
        header = f.readline().rstrip("\n").split(",")
        col = [header.index(b) for b in rows]
        lines = [ln.rstrip("\n").split(",") for ln in f if ln.startswith(day)]
    assert len(lines) == 24
    with localcontext() as ctx:
        ctx.prec = 60
        got = [[_half_even(Decimal(ln[j]) * 1000) for ln in lines] for j in col]
    assert got == inst["data"]["loads"]


def test_uci_loads_exact_from_raw():
    """Each UCI hourly load equals 250 x (sum of its four 15-min kW source strings), rounded half to
    even, exactly; checked for every client of uci-24x24h on the peak day."""
    import zipfile
    from decimal import Decimal, localcontext

    path = os.path.join(DS, "raw", "uci_electricityloaddiagrams20112014.zip")
    if not os.path.exists(path):
        pytest.skip("raw/ not downloaded (run build.py)")
    inst = core.load(os.path.join(DS, "instances", "uci-24x24h-opt.json"))
    rows, day = inst["provenance"]["rows"], inst["provenance"]["day"]
    key = ('"' + day).encode()
    with zipfile.ZipFile(path) as z, z.open("LD2011_2014.txt") as f:
        header = [h.strip('"') for h in f.readline().decode().rstrip("\r\n").split(";")]
        col = [header.index(c) for c in rows]
        lines = []
        for ln in f:
            if ln.startswith(key):
                lines.append(ln.decode().rstrip("\r\n").split(";"))
            elif lines:
                break
    assert len(lines) == 96 and lines[0][0].strip('"').endswith("00:00:00")
    with localcontext() as ctx:
        ctx.prec = 60
        got = [[_half_even(sum(Decimal(lines[4 * h + k][j].replace(",", ".")) for k in range(4)) * 250)
                for h in range(24)] for j in col]
    assert got == inst["data"]["loads"]
