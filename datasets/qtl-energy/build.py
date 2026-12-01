#!/usr/bin/env python3
"""Build the qtl-energy dataset end to end.

    python3 build.py            fetch missing raw files, verify every sha256 -> process -> solve -> write
    python3 build.py --check    do the same in memory and compare with the committed files byte
                                for byte; exit 1 on any difference (nothing is written)
    python3 build.py --render   re-render README.md, croissant.json and data/instances_index.csv
                                from the committed stats.json and instances (no raw data needed)

Inputs (raw/, git-ignored) are listed with url + sha256 in provenance.json.
Outputs: data/*.csv, instances/*.json (schema qtl.instance/v1), stats.json, croissant.json,
README.md (rendered from card_template.md; every number in it comes from stats.json).

Determinism: every watt value is computed with exact decimal arithmetic from the source strings
and rounded half to even; sums are integer; CP-SAT runs with num_workers=4 + interleave_search +
random_seed=0 + a *deterministic* time limit; JSON keys are sorted. The only machine-dependent
quantity is wall-clock time: `reference.seconds` keeps the value measured in the recorded reference
run whenever a re-run reproduces the same solver result (status, value, bound, witness); pass
--fresh-timing to overwrite it with the new measurement. A clean rebuild (instances/ absent)
therefore records new timings, so it differs from the committed files in `reference.seconds` and in
the files that quote or hash it (stats.json, data/instances_index.csv, croissant.json, README.md).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import os
import re
import shutil
import sys
import time
import urllib.request
import zipfile
from decimal import ROUND_HALF_EVEN, Context, Decimal, Inexact, InvalidOperation, localcontext
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]  # quantum-lean/
sys.path.insert(0, str(ROOT))
from qflux import core  # noqa: E402

RAW = HERE / "raw"
DATA = HERE / "data"
INST = HERE / "instances"
DATASET = "qtl-energy"
RETRIEVED = "2026-11-30"
# repository of this package (git remote 'origin'). The branch it will be merged to is not known when
# this is written, so the Croissant url is the repository root and the package path is stated separately.
REPO_URL = "https://github.com/hrahman12/EE143-Silicon-Qubits"
PACKAGE_PATH = "quantum-lean/datasets/qtl-energy"
UCI_ZIP = "uci_electricityloaddiagrams20112014.zip"
UCI_MEMBER = "LD2011_2014.txt"

# --- selection constants (documented in the card) ------------------------------------------
UCI_YEAR = 2014
UCI_DST_LABELS = ["2014-03-30 01:00:00", "2014-03-30 01:15:00", "2014-03-30 01:30:00", "2014-03-30 01:45:00"]
# labels around the March change hour, used as evidence for the interval convention
UCI_DST_PROBE = ["2014-03-30 00:45:00"] + UCI_DST_LABELS + ["2014-03-30 02:00:00"]
# hour_start rows of the processed system table that are daylight-saving artifacts. UCI metadata:
# March change day, 1:00-2:00 "zero for all points"; October change day, 1:00-2:00 "aggregate the
# consumption of two hours".
UCI_DST_HOURS = {"2014-03-30T01:00": "dst_march_hour_absent", "2014-10-26T01:00": "dst_october_two_hours"}
UCI_PEAK_SIZES = (12, 24, 36, 48)
UCI_DAYAHEAD_N = 24
BDG2_SITE = "Panther"
BDG2_USE = "Lodging/residential"
BDG2_N = 24
LOOSE_PCT = 10  # loose tolerance, % of mean phase load
MEDIUM_PCT = 2  # medium tolerance, % of mean phase load (if looser than the optimum)

# --- solver settings ------------------------------------------------------------------------
CPSAT_WORKERS = 4
CPSAT_SEED = 0
CPSAT_DET_LIMIT = 60.0  # deterministic time units per CP-SAT call
MAX_PROBES = 40

TRIT_MEANING = {"-1": "phase A", "0": "phase B", "1": "phase C"}


# =========================================================================== small utilities
def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def dumps(obj, indent: int = 0) -> str:
    """Deterministic pretty JSON: sorted keys, lists of scalars on one line."""
    sp = "  "
    if isinstance(obj, dict):
        if not obj:
            return "{}"
        items = [f"{sp * (indent + 1)}{json.dumps(str(k))}: {dumps(v, indent + 1)}" for k, v in sorted(obj.items())]
        return "{\n" + ",\n".join(items) + "\n" + sp * indent + "}"
    if isinstance(obj, (list, tuple)):
        if not obj:
            return "[]"
        if all(not isinstance(x, (dict, list, tuple)) for x in obj):
            return json.dumps(list(obj), ensure_ascii=False)
        items = [sp * (indent + 1) + dumps(x, indent + 1) for x in obj]
        return "[\n" + ",\n".join(items) + "\n" + sp * indent + "]"
    return json.dumps(obj, ensure_ascii=False)


def json_bytes(obj) -> bytes:
    return (dumps(obj) + "\n").encode("utf-8")


def csv_bytes(header, rows) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(header)
    for r in rows:
        w.writerow(r)
    return buf.getvalue().encode("utf-8")


def ceil_div(a: int, b: int) -> int:
    return -(-a // b)


# exact decimal arithmetic: EXACT raises if any sum or product would have to round, ROUNDING
# performs the one intended rounding (to an integer, ties to even)
EXACT = Context(prec=80, traps=[Inexact, InvalidOperation])
ROUNDING = Context(prec=80, rounding=ROUND_HALF_EVEN, traps=[InvalidOperation])
ONE = Decimal(1)
_DEC = re.compile(r"-?\d+(?:[.,]\d+)?(?:[eE][-+]?\d+)?")


def dec(s: str) -> Decimal:
    """Exact value of a source number string ('.' or ',' as decimal mark)."""
    s = s.strip()
    if not _DEC.fullmatch(s):
        raise ValueError(f"not a plain decimal number: {s!r}")
    return Decimal(s.replace(",", "."))


def round_half_even(x: Decimal) -> int:
    return int(x.quantize(ONE, context=ROUNDING))


def exact_wh(frame):
    """Frame of kWh strings (NaN = missing) -> (float64 array of integer Wh = kWh * 1000 rounded half
    to even, NaN where missing; bool array 'reading present and > 0'). Integer Wh are exact in float64."""
    import numpy as np

    wh = np.full(frame.shape, np.nan)
    pos = np.zeros(frame.shape, dtype=bool)
    with localcontext(EXACT):
        for j, col in enumerate(frame.columns):
            for i, s in enumerate(frame[col].to_numpy()):
                if isinstance(s, str):
                    v = dec(s)
                    wh[i, j] = round_half_even(v * 1000)
                    pos[i, j] = v > 0
    assert np.nanmax(np.abs(wh)) < 2 ** 40
    return wh, pos


# =========================================================================== download + verify
def load_provenance() -> dict:
    with open(HERE / "provenance.json") as f:
        return json.load(f)


def fetch_sources(prov: dict, offline: bool = False) -> None:
    RAW.mkdir(exist_ok=True)
    for s in prov["sources"]:
        path = HERE / s["file"]
        if not path.exists():
            if offline:
                raise SystemExit(f"missing {path} (offline)")
            print(f"[download] {s['url']}", flush=True)
            tmp = path.with_suffix(path.suffix + ".part")
            with urllib.request.urlopen(s["url"], timeout=600) as r, open(tmp, "wb") as f:
                shutil.copyfileobj(r, f, length=1 << 20)
            tmp.rename(path)
        got = sha256_file(path)
        if got != s["sha256"]:
            msg = f"sha256 mismatch for {path.name}: got {got}, provenance.json says {s['sha256']}"
            if s["role"] == "data":
                raise SystemExit("[error] " + msg)
            print("[warn] " + msg + " (evidence file only; continuing)")
        else:
            print(f"[ok] {path.name} sha256 verified ({path.stat().st_size} bytes)")


# =========================================================================== UCI processing
def read_uci_strings(df, year, columns):
    """Source strings of `columns` for the rows of `year` (same order), read from the zip a second
    time so that values can be rounded exactly; the labels are checked against the float parse."""
    import pandas as pd

    start = int(df.index.get_loc(year.index[0]))
    pos = {c: j for j, c in enumerate(df.columns)}
    with zipfile.ZipFile(RAW / UCI_ZIP) as z, z.open(UCI_MEMBER) as f:
        txt = pd.read_csv(f, sep=";", dtype=str, usecols=[0] + [1 + pos[c] for c in columns],
                          skiprows=range(1, start + 1), nrows=len(year), keep_default_na=False)
    labels = pd.to_datetime(txt.iloc[:, 0].to_numpy(), format="%Y-%m-%d %H:%M:%S")
    assert (labels == year.index).all()
    return txt


def process_uci() -> dict:
    import numpy as np
    import pandas as pd

    t0 = time.time()
    with zipfile.ZipFile(RAW / UCI_ZIP) as z:
        with z.open(UCI_MEMBER) as f:
            df = pd.read_csv(f, sep=";", decimal=",", index_col=0, float_precision="round_trip")
    df.index = pd.to_datetime(df.index, format="%Y-%m-%d %H:%M:%S")
    print(f"[uci] parsed {df.shape} in {time.time() - t0:.1f}s", flush=True)
    clients = sorted(df.columns)
    assert len(clients) == 370 and df.shape[0] == 140256

    first_nz = (df > 0).idxmax()
    year = df.loc[str(UCI_YEAR)]
    assert len(year) == 35040
    dst = pd.to_datetime(UCI_DST_LABELS)
    bad = (year.isna() | (year == 0)).drop(index=dst).sum()
    complete = [c for c in clients if int(bad[c]) == 0]
    dst_zero = int((year.loc[dst, complete] == 0).all().sum())

    # hourly demand = mean of the four 15-min kW values labelled hh:00, hh:15, hh:30, hh:45, in W:
    # W = 250 * (sum of the four values), computed exactly from the source decimal strings and rounded
    # half to even (float arithmetic would let representation error decide exact half-watt ties)
    assert year.index[0] == pd.Timestamp(f"{UCI_YEAR}-01-01 00:00:00")
    assert ((year.index[1:] - year.index[:-1]) == pd.Timedelta(minutes=15)).all()
    hour_index = year.index[::4]
    assert len(hour_index) == 8760
    txt = read_uci_strings(df, year, complete)
    hourly_w = np.empty((len(hour_index), len(complete)), dtype=np.int64)
    with localcontext(EXACT):
        for j, c in enumerate(complete):
            v = [dec(s) for s in txt[c].to_numpy()]
            hourly_w[:, j] = [round_half_even((v[k] + v[k + 1] + v[k + 2] + v[k + 3]) * 250)
                              for k in range(0, len(v), 4)]
    print(f"[uci] exact hourly watts for {len(complete)} complete clients", flush=True)
    system_w = hourly_w.sum(axis=1)
    hour_labels = [ts.strftime("%Y-%m-%dT%H:%M") for ts in hour_index]
    dst_note = [UCI_DST_HOURS.get(h, "") for h in hour_labels]
    assert sum(1 for n in dst_note if n) == len(UCI_DST_HOURS)
    peak_idx = int(np.argmax(system_w))
    peak_hour = hour_index[peak_idx]
    assert not dst_note[peak_idx], "the system peak falls on a daylight-saving artifact hour"
    day = peak_hour.normalize()
    day_rows = [i for i, ts in enumerate(hour_index) if ts.normalize() == day]
    assert len(day_rows) == 24
    day_w = hourly_w[day_rows, :]  # 24 x n_complete
    design = {c: int(day_w[:, j].max()) for j, c in enumerate(complete)}
    med = float(np.median([design[c] for c in complete]))
    pool = [c for c in complete if design[c] <= med]

    sel = {}
    for N in UCI_PEAK_SIZES:
        M = len(pool)
        sel[N] = [pool[(i * M) // N] for i in range(N)]
    dayahead = sel[UCI_DAYAHEAD_N]
    col = {c: j for j, c in enumerate(complete)}
    hours = [hour_labels[i] for i in day_rows]

    used = {c: [] for c in clients}
    for N in UCI_PEAK_SIZES:
        for c in sel[N]:
            used[c].append(f"uci-peak-{N}")
    for c in dayahead:
        used[c].append("uci-24x24h")

    tables = {}
    tables["data/uci_2014_clients.csv"] = csv_bytes(
        ["client", "first_nonzero_label", "bad_readings_2014_excl_dst", "complete_2014", "design_load_W", "small_pool", "families"],
        [[c, first_nz[c].strftime("%Y-%m-%d %H:%M:%S"), int(bad[c]), int(c in col),
          design.get(c, ""), int(c in pool), ";".join(used[c])] for c in clients])
    tables["data/uci_2014_system_hourly.csv"] = csv_bytes(
        ["hour_start", "demand_W", "dst_note"],
        [[h, int(v), n] for h, v, n in zip(hour_labels, system_w, dst_note)])
    tables["data/uci_peakday_hourly.csv"] = csv_bytes(
        ["client", "date"] + [f"h{h:02d}_W" for h in range(24)],
        [[c, day.strftime("%Y-%m-%d")] + [int(v) for v in day_w[:, col[c]]] for c in complete])

    families = []
    for N in UCI_PEAK_SIZES:
        families.append({
            "family": f"uci-peak-{N}", "source": "UCI", "kind": "peak",
            "rows": sel[N], "times": [f"{day.strftime('%Y-%m-%d')} (daily maximum of hourly demand)"],
            "loads": [[design[c]] for c in sel[N]],
            "day": day.strftime("%Y-%m-%d"),
            "files": ["data/uci_2014_clients.csv", "data/uci_peakday_hourly.csv"],
            "selection": (f"UCI clients complete in {UCI_YEAR} (no zero or missing 15-min reading except the 4 DST labels "
                          f"2014-03-30 01:00-01:45); design load = maximum hourly demand on the system-peak day "
                          f"{day.strftime('%Y-%m-%d')}; small pool = design load <= median ({len(pool)} clients); "
                          f"N={N} clients at positions floor(i*{len(pool)}/{N}), i=0..{N - 1}, of the pool sorted by id"),
        })
    families.append({
        "family": "uci-24x24h", "source": "UCI", "kind": "dayahead",
        "rows": dayahead, "times": hours,
        "loads": [[int(v) for v in day_w[:, col[c]]] for c in dayahead],
        "day": day.strftime("%Y-%m-%d"),
        "files": ["data/uci_peakday_hourly.csv"],
        "selection": (f"the {UCI_DAYAHEAD_N} clients of uci-peak-{UCI_DAYAHEAD_N}; loads = their 24 hourly demands "
                      f"(mean of the four 15-min kW values, x1000, rounded to W exactly, ties to even) on "
                      f"{day.strftime('%Y-%m-%d')}"),
    })

    # daylight-saving evidence: zeros around the March change hour (all clients), what the complete
    # clients without zeros report there, and the two artifact rows of the system table
    probe = [pd.Timestamp(s) for s in UCI_DST_PROBE]
    dst_zero_counts = {ts.strftime("h%H%M"): int((year.loc[ts] == 0).sum()) for ts in probe}
    ypos = {ts: int(year.index.get_loc(ts)) for ts in probe}
    dst_pos = [ypos[pd.Timestamp(s)] for s in UCI_DST_LABELS]
    ph_val, ph_before, n_dst_other = [], [], 0
    for c in complete:
        col_s = txt[c].to_numpy()
        vals = {dec(col_s[p]) for p in dst_pos}
        if vals == {Decimal(0)}:
            continue
        if len(vals) == 1:
            ph_val.append(float(vals.pop()))
            ph_before.append(float(dec(col_s[ypos[probe[0]]])))
        else:
            n_dst_other += 1
    assert len(ph_val) + n_dst_other + dst_zero == len(complete)
    assert n_dst_other == 0, "the card says every complete client is zero or constant at the DST labels"
    dst_rows = {}
    for h, note in UCI_DST_HOURS.items():
        i = hour_labels.index(h)
        dst_rows[note.split("_")[1]] = {"hour_start": h, "note": note, "demand_W": int(system_w[i]),
                                        "previous_hour_W": int(system_w[i - 1]), "next_hour_W": int(system_w[i + 1])}
    stats = {
        "n_clients": len(clients),
        "n_rows_15min": int(df.shape[0]),
        "first_label": df.index[0].strftime("%Y-%m-%d %H:%M:%S"),
        "last_label": df.index[-1].strftime("%Y-%m-%d %H:%M:%S"),
        "year": str(UCI_YEAR),
        "peak_sizes": ", ".join(str(n) for n in UCI_PEAK_SIZES),
        "n_complete_2014": len(complete),
        "n_complete_with_dst_zeros": dst_zero,
        "n_complete_dst_constant": len(ph_val),
        "n_complete_dst_other": n_dst_other,
        "dst_constant_median_kW": round(float(np.median(ph_val)), 4),
        "dst_constant_clients_median_0045_kW": round(float(np.median(ph_before)), 4),
        "dst_label_zero_counts": dst_zero_counts,
        "dst_rows": dst_rows,
        "dayahead_n": UCI_DAYAHEAD_N,
        "first_nonzero_year_counts": {str(y): int(n) for y, n in sorted(first_nz.dt.year.value_counts().items())},
        "system_peak_hour": peak_hour.strftime("%Y-%m-%dT%H:%M"),
        "system_peak_W": int(system_w[peak_idx]),
        "peak_day": day.strftime("%Y-%m-%d"),
        "peak_day_weekday": day.day_name(),
        "design_load_median_W": med,
        "design_load_min_W": int(min(design.values())),
        "design_load_max_W": int(max(design.values())),
        "n_small_pool": len(pool),
        "small_pool_min_W": int(min(design[c] for c in pool)),
        "small_pool_max_W": int(max(design[c] for c in pool)),
    }
    return {"tables": tables, "families": families, "stats": stats}


# =========================================================================== BDG2 processing
def process_bdg2() -> dict:
    import numpy as np
    import pandas as pd

    meta = pd.read_csv(RAW / "bdg2_metadata.csv")
    with open(RAW / "bdg2_electricity.csv") as f:
        header = f.readline().rstrip("\n").split(",")
    grp = meta[(meta.site_id == BDG2_SITE) & (meta.primaryspaceusage == BDG2_USE)]
    in_meta = sorted(grp.building_id)
    blds = [b for b in in_meta if b in set(header)]
    t0 = time.time()
    e = pd.read_csv(RAW / "bdg2_electricity.csv", usecols=["timestamp"] + blds, index_col="timestamp", dtype=str)
    e.index = pd.to_datetime(e.index, format="%Y-%m-%d %H:%M:%S")
    e = e[blds]
    assert len(e) == 17544
    n_meters_total = len(header) - 1

    # exact values from the source strings: Wh = kWh x 1000 rounded half to even (NaN where empty);
    # Wh in one hour == mean W over that hour
    wh, pos_ok = exact_wh(e)
    print(f"[bdg2] parsed {e.shape} exactly in {time.time() - t0:.1f}s", flush=True)
    ok = pd.DataFrame(pos_ok, index=e.index, columns=blds)
    dates = e.index.normalize()
    day_ok = ok.groupby(dates).all()  # date x building (24 non-null positive readings)
    assert day_ok.shape[0] == 731
    wh_df = pd.DataFrame(wh, index=e.index, columns=blds)
    day_tot = wh_df.groupby(dates).sum(min_count=1).sum(axis=1)  # Wh, NaN skipped
    n_ok = day_ok.sum(axis=1)
    all_ok = n_ok == len(blds)
    cand = day_tot[all_ok]
    day = cand.idxmax()
    rows_day = [i for i, ts in enumerate(e.index) if ts.normalize() == day]
    assert len(rows_day) == 24
    M = len(blds)
    sel = [blds[(i * M) // BDG2_N] for i in range(BDG2_N)]
    day_w = {b: [int(v) for v in wh[rows_day, blds.index(b)]] for b in blds}
    hours = [ts.strftime("%Y-%m-%dT%H:%M") for ts in e.index[rows_day]]

    # cross-check against BDG2's cleaned file (README: "cleaned meter data based on several filtering
    # steps"): which raw readings of the selected buildings survive the cleaning, and do they agree?
    cl = pd.read_csv(RAW / "bdg2_electricity_cleaned.csv", usecols=["timestamp"] + sel, index_col="timestamp", dtype=str)
    cl.index = pd.to_datetime(cl.index, format="%Y-%m-%d %H:%M:%S")
    assert len(cl) == len(e) and (cl.index == e.index).all()
    cl = cl[sel]
    cwh, _ = exact_wh(cl)
    rwh = wh[:, [blds.index(b) for b in sel]]
    r_ok, c_ok = ~np.isnan(rwh), ~np.isnan(cwh)
    pairs = [(a, b) for a, b in zip(e[sel].iloc[rows_day].to_numpy().ravel(), cl.iloc[rows_day].to_numpy().ravel())
             if isinstance(a, str) and isinstance(b, str)]
    with localcontext(EXACT):
        diffs = [abs(dec(a) - dec(b)) for a, b in pairs]
    n_raw = int(r_ok.sum())
    n_dropped = int((r_ok & ~c_ok).sum())
    cleaned_check = {
        "day_cells": int(len(rows_day) * len(sel)),
        "day_kept": int(c_ok[rows_day].sum()),
        "day_identical": sum(1 for d in diffs if d == 0),
        "day_same_W": int((r_ok[rows_day] & c_ok[rows_day] & (rwh[rows_day] == cwh[rows_day])).sum()),
        "day_max_abs_diff_kWh": f"{float(max(diffs)):.0e}",
        "period_raw_readings": n_raw,
        "period_dropped": n_dropped,
        "period_dropped_pct": round(100 * n_dropped / n_raw, 2),
        "period_changed_W": int((r_ok & c_ok & (rwh != cwh)).sum()),
        "period_added": int((~r_ok & c_ok).sum()),
    }

    # facts quoted from the BDG2 README (evidence file), extracted rather than typed
    readme = (RAW / "bdg2_README.md").read_text(encoding="utf-8")
    m1 = re.search(r"made up of ([\d,]+) energy meters from ([\d,]+) buildings", readme)
    m2 = re.search(r"collected from (\d+) sites across\s+North America and Europe", readme)
    assert m1 and m2, "raw/bdg2_README.md wording changed: update the facts quoted from it"

    hs = set(header)
    lod = meta[(meta.primaryspaceusage == BDG2_USE) & meta.building_id.isin(hs)].groupby("site_id").size()
    sites24 = ", ".join(f"{k} ({int(v)})" for k, v in sorted(lod.items()) if v >= BDG2_N)
    m = meta.set_index("building_id")
    tables = {}

    def s(x):
        return "" if (isinstance(x, float) and math.isnan(x)) else str(x).strip()

    tables["data/bdg2_panther_lodging_buildings.csv"] = csv_bytes(
        ["building_id", "site_id", "primaryspaceusage", "sub_primaryspaceusage", "sqm", "yearbuilt", "timezone",
         "complete_days_2016_2017", "selected"],
        [[b, s(m.at[b, "site_id"]), s(m.at[b, "primaryspaceusage"]), s(m.at[b, "sub_primaryspaceusage"]),
          s(m.at[b, "sqm"]), s(m.at[b, "yearbuilt"]), s(m.at[b, "timezone"]), int(day_ok[b].sum()), int(b in sel)]
         for b in blds])
    tables["data/bdg2_panther_lodging_days.csv"] = csv_bytes(
        ["date", "n_complete", "all_complete", "group_Wh"],
        [[d.strftime("%Y-%m-%d"), int(n_ok[d]), int(all_ok[d]), "" if math.isnan(day_tot[d]) else int(day_tot[d])]
         for d in day_ok.index])
    tables["data/bdg2_panther_peakday_hourly.csv"] = csv_bytes(
        ["building_id", "date"] + [f"h{h:02d}_W" for h in range(24)],
        [[b, day.strftime("%Y-%m-%d")] + day_w[b] for b in blds])

    fam = {
        "family": "bdg2-panther-24x24h", "source": "BDG2", "kind": "dayahead",
        "rows": sel, "times": hours, "loads": [day_w[b] for b in sel],
        "day": day.strftime("%Y-%m-%d"),
        "files": ["data/bdg2_panther_lodging_buildings.csv", "data/bdg2_panther_lodging_days.csv",
                  "data/bdg2_panther_peakday_hourly.csv"],
        "selection": (f"BDG2 site {BDG2_SITE}, primaryspaceusage '{BDG2_USE}' ({M} buildings with an electricity column); "
                      f"day = the 2016-2017 day with the largest summed consumption among days on which all {M} have 24 "
                      f"non-null positive hourly readings ({day.strftime('%Y-%m-%d')}); N={BDG2_N} buildings at positions "
                      f"floor(i*{M}/{BDG2_N}), i=0..{BDG2_N - 1}, sorted by building_id; loads = hourly kWh x1000 rounded to W"),
    }
    stats = {
        "n_meter_columns": n_meters_total,
        "n_rows_hourly": int(len(e)),
        "site": BDG2_SITE,
        "use": BDG2_USE,
        "n_group_metadata": len(in_meta),
        "n_group_buildings": M,
        "n_all_complete_days": int(all_ok.sum()),
        "first_all_complete_day": cand.index.min().strftime("%Y-%m-%d"),
        "peak_day": day.strftime("%Y-%m-%d"),
        "peak_day_weekday": day.day_name(),
        "peak_day_group_Wh": int(day_tot[day]),
        "timezone": s(m.at[blds[0], "timezone"]),
        "sites_with_24_lodging": sites24,
        "n_selected": BDG2_N,
        "group_sub_uses": ", ".join(sorted({s(m.at[b, "sub_primaryspaceusage"]) for b in blds})),
        "first_timestamp": e.index[0].strftime("%Y-%m-%d %H:%M"),
        "last_timestamp": e.index[-1].strftime("%Y-%m-%d %H:%M"),
        "n_buildings_metadata": int(len(meta)),
        "n_sites_metadata": int(meta.site_id.nunique()),
        "n_lodging_metadata": int((meta.primaryspaceusage == BDG2_USE).sum()),
        "readme_n_meters": int(m1.group(1).replace(",", "")),
        "readme_n_buildings": int(m1.group(2).replace(",", "")),
        "readme_n_sites": int(m2.group(1)),
        "cleaned_check": cleaned_check,
    }
    return {"tables": tables, "families": [fam], "stats": stats}


# =========================================================================== solver
def imbalance(loads, p) -> int:
    inst = {"template": "balancedWithin", "data": {"loads": loads, "tol": 0}}
    return core.check_balancedWithin(inst, p)["metric"]


def round_robin(n: int) -> list:
    return [(i % 3) - 1 for i in range(n)]


def greedy(loads) -> list:
    """Largest daily energy first; each load goes to the phase that minimises the worst hourly
    imbalance so far (ties: smaller phase energy, then A < B < C)."""
    N, T = len(loads), len(loads[0])
    order = sorted(range(N), key=lambda i: (-sum(loads[i]), i))
    S = [[0] * T for _ in range(3)]
    p = [0] * N
    for i in order:
        best = None
        for k in range(3):
            worst = 0
            for t in range(T):
                a, b, c = (S[j][t] + (loads[i][t] if j == k else 0) for j in range(3))
                worst = max(worst, max(a, b, c) - min(a, b, c))
            key = (worst, sum(S[k]), k)
            if best is None or key < best[0]:
                best = (key, k)
        k = best[1]
        p[i] = k - 1
        for t in range(T):
            S[k][t] += loads[i][t]
    return p


def _cp_model(loads, cap=None, hint=None):
    from ortools.sat.python import cp_model

    N, T = len(loads), len(loads[0])
    m = cp_model.CpModel()
    x = [[m.NewBoolVar(f"x{i}_{k}") for k in range(3)] for i in range(N)]
    for i in range(N):
        m.AddExactlyOne(x[i])
    P = [[sum(loads[i][t] * x[i][k] for i in range(N)) for t in range(T)] for k in range(3)]
    ub = max(sum(r[t] for r in loads) for t in range(T))
    z = m.NewIntVar(0, ub, "z")
    for t in range(T):
        W = sum(r[t] for r in loads)
        if W % 3:  # integer phase sums cannot all equal W/3
            m.Add(z >= 1)
        if cap is not None:  # implied phase window when max-min <= cap
            lo, hi = ceil_div(W - 2 * cap, 3), (W + 2 * cap) // 3
            for k in range(3):
                m.Add(P[k][t] >= lo)
                m.Add(P[k][t] <= hi)
        for k in range(3):
            for l in range(3):
                if k != l:
                    m.Add(P[k][t] - P[l][t] <= z)
    # phase-relabelling symmetry: phase sums at the first time step are non-decreasing A <= B <= C
    m.Add(P[0][0] <= P[1][0])
    m.Add(P[1][0] <= P[2][0])
    if cap is not None:
        m.Add(z <= cap)
    else:
        m.Minimize(z)
    if hint is not None:
        s = [sum(loads[i][0] for i in range(N) if hint[i] == k - 1) for k in range(3)]
        order = sorted(range(3), key=lambda k: (s[k], k))
        rel = {order[j] - 1: j - 1 for j in range(3)}
        h = [rel[v] for v in hint]
        for i in range(N):
            for k in range(3):
                m.AddHint(x[i][k], 1 if h[i] == k - 1 else 0)
    return m, x


def _cp_solve(m, x, N):
    from ortools.sat.python import cp_model

    s = cp_model.CpSolver()
    s.parameters.num_workers = CPSAT_WORKERS
    s.parameters.random_seed = CPSAT_SEED
    s.parameters.interleave_search = True
    s.parameters.max_deterministic_time = CPSAT_DET_LIMIT
    t0 = time.time()
    st = s.Solve(m)
    dt = time.time() - t0
    wit = None
    if st in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        wit = [[k for k in range(3) if s.Value(x[i][k])][0] - 1 for i in range(N)]
    bound = int(round(s.BestObjectiveBound())) if wit is not None or st == cp_model.OPTIMAL else None
    return {"status": s.StatusName(st), "witness": wit, "bound": bound, "seconds": dt, "det": s.deterministic_time}


def solve_family(loads) -> dict:
    """min max_t (max - min) by CP-SAT minimisation, then binary-search feasibility probes
    (max_t(max - min) <= v) to close the gap. Every probe answer is a CP-SAT proof."""
    N = len(loads)
    log = []
    g = greedy(loads)
    m, x = _cp_model(loads, hint=g)
    r = _cp_solve(m, x, N)
    log.append({"call": "minimise", "status": r["status"], "seconds": r["seconds"], "det": r["det"]})
    gi = imbalance(loads, g)
    wit, ub = (g, gi) if r["witness"] is None else (r["witness"], imbalance(loads, r["witness"]))
    lb = r["bound"] if r["bound"] is not None else 0
    if gi < ub:
        wit, ub = g, gi
    probes = 0
    while lb < ub and probes < MAX_PROBES:
        v = (lb + ub) // 2
        m, x = _cp_model(loads, cap=v)
        r = _cp_solve(m, x, N)
        probes += 1
        log.append({"call": f"feasible<= {v}", "status": r["status"], "seconds": r["seconds"], "det": r["det"]})
        print(f"    probe <= {v}: {r['status']} ({r['seconds']:.1f}s)", flush=True)
        if r["status"] == "INFEASIBLE":
            lb = v + 1
        elif r["witness"] is not None:
            wit, ub = r["witness"], imbalance(loads, r["witness"])
        else:
            break
    return {
        "value": ub, "lower_bound": lb, "optimal": lb == ub, "witness": wit,
        "seconds": sum(c["seconds"] for c in log), "det": sum(c["det"] for c in log),
        "calls": len(log), "first_status": log[0]["status"], "log": log,
    }


def prove_infeasible(loads, tol) -> dict:
    m, x = _cp_model(loads, cap=tol)
    r = _cp_solve(m, x, len(loads))
    return {"status": r["status"], "seconds": r["seconds"], "det": r["det"]}


def solver_name() -> str:
    import ortools

    return (f"OR-Tools CP-SAT {ortools.__version__} (num_workers={CPSAT_WORKERS}, interleave_search=true, "
            f"random_seed={CPSAT_SEED}, max_deterministic_time={CPSAT_DET_LIMIT:g} per call)")


# =========================================================================== instances
RUNG_ORDER = ["loose", "medium", "opt", "infeasible"]


def ladder(loads, sol) -> list:
    T = len(loads[0])
    S = sum(sum(r) for r in loads)
    mean_phase = S / (3 * T)
    loose = ceil_div(S * LOOSE_PCT, 300 * T)
    med = ceil_div(S * MEDIUM_PCT, 300 * T)
    opt, lb = sol["value"], sol["lower_bound"]
    medium_rule = f"{MEDIUM_PCT}% of mean phase load"
    if med <= opt:
        med = ceil_div(loose + opt, 2)
        medium_rule = (f"midway between the loose tolerance and the optimum ({MEDIUM_PCT}% of mean phase load "
                       f"would not be above the optimum)")
    rungs = [
        ("loose", loose, f"{LOOSE_PCT}% of mean phase load"),
        ("medium", med, medium_rule),
        ("opt", opt, "the proven optimum" if sol["optimal"] else "the best value found (not proven optimal)"),
    ]
    if lb >= 1:
        rungs.append(("infeasible", lb - 1, "one watt below the proven optimum" if sol["optimal"]
                      else "one watt below the proven lower bound"))
    return rungs, mean_phase, S


def build_instances(families, old: dict, fresh_timing: bool) -> tuple[dict, list, dict]:
    out, rows, fam_stats = {}, [], {}
    sname = solver_name()
    for fam in families:
        loads = fam["loads"]
        N, T = len(loads), len(loads[0])
        print(f"[solve] {fam['family']}: N={N}, T={T}", flush=True)
        sol = solve_family(loads)
        print(f"  -> value={sol['value']} lb={sol['lower_bound']} optimal={sol['optimal']} "
              f"({sol['seconds']:.1f}s, {sol['calls']} CP-SAT calls)", flush=True)
        rr = round_robin(N)
        gr = greedy(loads)
        rr_m, gr_m = imbalance(loads, rr), imbalance(loads, gr)
        rungs, mean_phase, S = ladder(loads, sol)
        totals = [sum(r[t] for r in loads) for t in range(T)]
        fam_stats[fam["family"]] = {
            "family": fam["family"], "source": fam["source"], "kind": fam["kind"], "day": fam["day"],
            "n_trits": N, "T": T, "total_W_sum": S, "hourly_totals_W": totals,
            "mean_phase_load_W": round(mean_phase, 3), "max_load_W": max(max(r) for r in loads),
            "min_load_W": min(min(r) for r in loads),
            "optimum_W": sol["value"], "lower_bound_W": sol["lower_bound"], "optimal": sol["optimal"],
            "optimum_pct_of_mean_phase": round(100 * sol["value"] / mean_phase, 4),
            "round_robin_W": rr_m, "round_robin_pct_of_mean_phase": round(100 * rr_m / mean_phase, 3),
            "greedy_W": gr_m, "greedy_pct_of_mean_phase": round(100 * gr_m / mean_phase, 3),
            "round_robin_over_optimum": (round(rr_m / sol["value"], 2) if sol["value"] else None),
            "cpsat_calls": sol["calls"], "cpsat_first_status": sol["first_status"],
            "rungs": {name: tol for name, tol, _ in rungs},
        }
        for name, tol, rule in rungs:
            iid = f"energy/{fam['family']}-{name}"
            fname = f"instances/{fam['family']}-{name}.json"
            feasible = tol >= sol["value"]
            if fam["kind"] == "peak":
                title = (f"{N} real electricity clients (UCI ElectricityLoadDiagrams20112014), each at its peak hourly demand on {fam['day']}, "
                         f"three phases; {name}: tolerance {tol} W ({rule})")
            elif fam["source"] == "UCI":
                title = (f"{N} real electricity clients (UCI ElectricityLoadDiagrams20112014), {T} hourly loads on {fam['day']}, one phase plan "
                         f"for the whole day; {name}: tolerance {tol} W ({rule})")
            else:
                title = (f"{N} real residence halls (BDG2 site {BDG2_SITE}), {T} hourly loads on {fam['day']}, one phase "
                         f"plan for the whole day; {name}: tolerance {tol} W ({rule})")
            ref = {
                "method": "cp-sat",
                "solver": sname,
                "feasible": feasible,
                "optimal": sol["optimal"],
                "value": sol["value"],
                "lower_bound": sol["lower_bound"],
                "status": "OPTIMAL" if sol["optimal"] else "FEASIBLE",
                "seconds": round(sol["seconds"], 2),
                "deterministic_time": round(sol["det"], 3),
                "baselines": {
                    "round_robin": {"metric": rr_m, "witness": rr,
                                    "rule": "load i (in row order) on phase i mod 3 (A, B, C, A, ...)"},
                    "greedy": {"metric": gr_m, "witness": gr,
                               "rule": "largest daily energy first, each to the phase minimising the worst hourly imbalance"},
                },
            }
            if feasible:
                ref["witness"] = sol["witness"]
                ref["notes"] = (f"value = min over phase plans of max_t (max - min phase load) in W, proven by CP-SAT "
                                f"({sol['calls']} calls: minimisation then feasibility probes); the witness attains it, so "
                                f"it meets tol = {tol} W.")
            else:
                pr = prove_infeasible(loads, tol)
                assert pr["status"] == "INFEASIBLE", (iid, pr)
                ref["status"] = "INFEASIBLE"
                ref["seconds"] = round(pr["seconds"], 2)
                ref["deterministic_time"] = round(pr["det"], 3)
                ref["proof"] = f"CP-SAT returned INFEASIBLE for: exists plan with max_t (max - min) <= {tol} W"
                ref["notes"] = (f"No phase plan meets tol = {tol} W: CP-SAT proved infeasibility directly on this "
                                f"instance; the sibling '-opt' instance holds a witness with {sol['value']} W.")
            inst = {
                "schema": core.SCHEMA,
                "id": iid,
                "template": "balancedWithin",
                "domain": "energy",
                "title": title,
                "trit_meaning": TRIT_MEANING,
                "units": {"loads": "W", "tol": "W"},
                "data": {"loads": loads, "tol": tol},
                "provenance": {
                    "dataset": DATASET,
                    "source": {"UCI": "UCI ElectricityLoadDiagrams20112014", "BDG2": "Building Data Genome Project 2"}[fam["source"]],
                    "family": fam["family"],
                    "rung": name,
                    "tolerance_rule": rule,
                    "selection": fam["selection"],
                    "rows": fam["rows"],
                    "times": fam["times"],
                    "day": fam["day"],
                    "files": fam["files"],
                    "licence": "CC-BY-4.0" if fam["source"] == "UCI" else "CC-BY-SA-4.0",
                },
                "reference": ref,
            }
            # timing retention (see module docstring)
            prev = old.get(fname)
            if prev is not None and not fresh_timing:
                a = {k: v for k, v in prev.get("reference", {}).items() if k != "seconds"}
                b = {k: v for k, v in ref.items() if k != "seconds"}
                if a == b and "seconds" in prev["reference"]:
                    ref["seconds"] = prev["reference"]["seconds"]
            # the exact checker is the judge
            if feasible:
                chk = core.check(inst, ref["witness"])
                assert chk["valid"] and chk["metric"] == sol["value"], (iid, chk)
            else:
                assert "witness" not in ref
                assert core.check(inst, sol["witness"])["metric"] > tol
            assert 12 <= core.n_trits(inst) <= 64
            out[fname] = inst
            rows.append({
                "id": iid, "file": fname, "family": fam["family"], "rung": name, "source": fam["source"],
                "day": fam["day"], "n_trits": N, "T": T, "tol_W": tol, "feasible": feasible,
                "optimum_W": sol["value"], "lower_bound_W": sol["lower_bound"], "optimal": sol["optimal"],
                "round_robin_W": rr_m, "greedy_W": gr_m, "seconds": ref["seconds"], "status": ref["status"],
            })
    return out, rows, fam_stats


# =========================================================================== card, croissant, index
def render_index(rows, inst_bytes: dict) -> bytes:
    return csv_bytes(
        ["id", "file", "family", "rung", "source", "day", "n_trits", "T", "tol_W", "feasible", "optimum_W",
         "lower_bound_W", "optimal", "round_robin_W", "greedy_W", "status", "sha256"],
        [[r["id"], r["file"], r["family"], r["rung"], r["source"], r["day"], r["n_trits"], r["T"], r["tol_W"],
          str(r["feasible"]).lower(), r["optimum_W"], r["lower_bound_W"], str(r["optimal"]).lower(),
          r["round_robin_W"], r["greedy_W"], r["status"], sha256_bytes(inst_bytes[r["file"]])] for r in rows])


def _fmt(v):
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, int):
        return f"{v:,}"
    if isinstance(v, float):
        return f"{v:,.2f}" if abs(v) < 1e6 else f"{v:,.0f}"
    return str(v)


def _get(stats, path):
    cur = stats
    for p in path.split("."):
        cur = cur[p] if isinstance(cur, dict) else cur[int(p)]
    return cur


PLACEHOLDER_ROOTS = ("uci", "bdg2", "counts", "ladder", "software", "families", "retrieved", "dataset")
PLACEHOLDER = re.compile(r"\{\{((?:" + "|".join(PLACEHOLDER_ROOTS) + r")(?:\.[A-Za-z0-9_\-]+)*)\}\}")


def render_card(stats: dict) -> bytes:
    tmpl = (HERE / "card_template.md").read_text()

    inst_rows = ["| id | trits N × hours T | tolerance (W) | feasible | reference optimum (W) | lower bound (W) | method, status, s |",
                 "|---|---|---|---|---|---|---|"]
    for r in stats["instances"]:
        inst_rows.append(f"| `{r['id']}` | {r['n_trits']} × {r['T']} | {r['tol_W']:,} | {_fmt(r['feasible'])} | "
                         f"{r['optimum_W']:,} | {r['lower_bound_W']:,} | CP-SAT, {r['status']}, {r['seconds']} |")
    fam_rows = ["| family | source, day | N × T | mean phase load (W) | round-robin (W, %) | greedy (W, %) | optimum (W, %) | proven |",
                "|---|---|---|---|---|---|---|---|"]
    fam_order = list(dict.fromkeys(r["family"] for r in stats["instances"]))  # row order, not dict order
    for f in (stats["families"][k] for k in fam_order):
        fam_rows.append(
            f"| `{f['family']}` | {f['source']}, {f['day']} | {f['n_trits']} × {f['T']} | {f['mean_phase_load_W']:,.0f} | "
            f"{f['round_robin_W']:,} ({f['round_robin_pct_of_mean_phase']}%) | {f['greedy_W']:,} ({f['greedy_pct_of_mean_phase']}%) | "
            f"{f['optimum_W']:,} ({f['optimum_pct_of_mean_phase']}%) | {_fmt(f['optimal'])} |")
    src_rows = ["| source id | role | file | bytes | sha256 | licence |", "|---|---|---|---|---|---|"]
    for s in stats["sources"]:
        src_rows.append(f"| `{s['id']}` | {s['role']} | `{s['file']}` | {s['bytes']:,} | `{s['sha256'][:16]}…` | {s['licence']} |")
    tmpl = tmpl.replace("{{TABLE:instances}}", "\n".join(inst_rows))
    tmpl = tmpl.replace("{{TABLE:families}}", "\n".join(fam_rows))
    tmpl = tmpl.replace("{{TABLE:sources}}", "\n".join(src_rows))

    def sub(mo):
        return _fmt(_get(stats, mo.group(1)))

    text = PLACEHOLDER.sub(sub, tmpl)
    assert not re.search(r"\{\{(TABLE:|" + "|".join(PLACEHOLDER_ROOTS) + ")", text), "unrendered placeholder"
    return text.encode("utf-8")


CROISSANT_CONTEXT = {
    "@language": "en",
    "@vocab": "https://schema.org/",
    "citeAs": "cr:citeAs",
    "column": "cr:column",
    "conformsTo": "dct:conformsTo",
    "cr": "http://mlcommons.org/croissant/",
    "rai": "http://mlcommons.org/croissant/RAI/",
    "data": {"@id": "cr:data", "@type": "@json"},
    "dataType": {"@id": "cr:dataType", "@type": "@vocab"},
    "dct": "http://purl.org/dc/terms/",
    "equivalentProperty": "cr:equivalentProperty",
    "examples": {"@id": "cr:examples", "@type": "@json"},
    "extract": "cr:extract",
    "field": "cr:field",
    "fileProperty": "cr:fileProperty",
    "fileObject": "cr:fileObject",
    "fileSet": "cr:fileSet",
    "format": "cr:format",
    "includes": "cr:includes",
    "isLiveDataset": "cr:isLiveDataset",
    "jsonPath": "cr:jsonPath",
    "key": "cr:key",
    "md5": "cr:md5",
    "parentField": "cr:parentField",
    "path": "cr:path",
    "recordSet": "cr:recordSet",
    "references": "cr:references",
    "regex": "cr:regex",
    "repeated": "cr:repeated",
    "replace": "cr:replace",
    "samplingRate": "cr:samplingRate",
    "sc": "https://schema.org/",
    "separator": "cr:separator",
    "source": "cr:source",
    "subField": "cr:subField",
    "transform": "cr:transform",
}

# file id -> (path, description, [(column, dataType, description)])
CROISSANT_TABLES = [
    ("uci-clients", "data/uci_2014_clients.csv", "All 370 UCI clients: 2014 completeness, design load on the system-peak day, pool and family membership.", [
        ("client", "sc:Text", "UCI client id (MT_001..MT_370)"),
        ("first_nonzero_label", "sc:Text", "first time label with a positive reading (yyyy-mm-dd hh:mm:ss)"),
        ("bad_readings_2014_excl_dst", "sc:Integer", "zero or missing 15-min readings in 2014, excluding the 4 DST labels"),
        ("complete_2014", "sc:Integer", "1 if bad_readings_2014_excl_dst == 0"),
        ("design_load_W", "sc:Integer", "max hourly demand on the system-peak day, W (complete clients only)"),
        ("small_pool", "sc:Integer", "1 if design_load_W <= median over complete clients"),
        ("families", "sc:Text", "instance families using this client, ';'-separated"),
    ]),
    ("uci-system-hourly", "data/uci_2014_system_hourly.csv", "Hourly summed demand of the complete UCI clients in 2014 (used to find the system peak hour). Two rows are daylight-saving artifacts, flagged in dst_note.", [
        ("hour_start", "sc:Text", "hour start label (yyyy-mm-ddThh:mm); the source labels are in Portuguese time"),
        ("demand_W", "sc:Integer", "sum over complete clients of hourly mean demand, W"),
        ("dst_note", "sc:Text", "empty, or dst_march_hour_absent (2014-03-30 01:00: this local hour does not exist) or "
                                "dst_october_two_hours (2014-10-26 01:00: the source sums two hours)"),
    ]),
    ("uci-peakday-hourly", "data/uci_peakday_hourly.csv", "Hourly demand of every complete UCI client on the system-peak day.", [
        ("client", "sc:Text", "UCI client id"),
        ("date", "sc:Date", "the system-peak day"),
    ] + [(f"h{h:02d}_W", "sc:Integer", f"mean demand in hour {h:02d}:00-{h:02d}:59, W") for h in range(24)]),
    ("bdg2-buildings", "data/bdg2_panther_lodging_buildings.csv", "BDG2 site Panther, Lodging/residential buildings with an electricity meter.", [
        ("building_id", "sc:Text", "BDG2 building id"),
        ("site_id", "sc:Text", "BDG2 site"),
        ("primaryspaceusage", "sc:Text", "primary use (metadata.csv)"),
        ("sub_primaryspaceusage", "sc:Text", "sub-use (metadata.csv, whitespace stripped)"),
        ("sqm", "sc:Float", "floor area, m2 (metadata.csv)"),
        ("yearbuilt", "sc:Text", "year built (metadata.csv; may be empty)"),
        ("timezone", "sc:Text", "site timezone (metadata.csv)"),
        ("complete_days_2016_2017", "sc:Integer", "days with 24 non-null positive hourly readings"),
        ("selected", "sc:Integer", "1 if in the 24-building selection"),
    ]),
    ("bdg2-days", "data/bdg2_panther_lodging_days.csv", "Daily completeness and summed consumption of the Panther lodging group, 2016-2017.", [
        ("date", "sc:Date", "calendar day"),
        ("n_complete", "sc:Integer", "buildings with 24 non-null positive readings that day"),
        ("all_complete", "sc:Integer", "1 if every building in the group is complete"),
        ("group_Wh", "sc:Integer", "summed consumption over the group, Wh (non-null readings)"),
    ]),
    ("bdg2-peakday-hourly", "data/bdg2_panther_peakday_hourly.csv", "Hourly consumption of each Panther lodging building on the selected day.", [
        ("building_id", "sc:Text", "BDG2 building id"),
        ("date", "sc:Date", "the selected day"),
    ] + [(f"h{h:02d}_W", "sc:Integer", f"consumption in hour {h:02d}:00, Wh = mean W over the hour") for h in range(24)]),
    ("instances-index", "data/instances_index.csv", "One row per qtl.instance/v1 file with its tolerance, reference result and sha256.", [
        ("id", "sc:Text", "instance id"),
        ("file", "sc:Text", "path of the instance JSON"),
        ("family", "sc:Text", "instance family"),
        ("rung", "sc:Text", "tolerance rung: loose, medium, opt, infeasible"),
        ("source", "sc:Text", "UCI or BDG2"),
        ("day", "sc:Date", "measurement day"),
        ("n_trits", "sc:Integer", "number of loads (trits)"),
        ("T", "sc:Integer", "number of time steps"),
        ("tol_W", "sc:Integer", "tolerance on max_t (max - min phase load), W"),
        ("feasible", "sc:Boolean", "whether a phase plan meets tol_W"),
        ("optimum_W", "sc:Integer", "CP-SAT optimum of max_t (max - min), W"),
        ("lower_bound_W", "sc:Integer", "CP-SAT lower bound, W"),
        ("optimal", "sc:Boolean", "optimum proven"),
        ("round_robin_W", "sc:Integer", "imbalance of the round-robin plan, W"),
        ("greedy_W", "sc:Integer", "imbalance of the greedy plan, W"),
        ("status", "sc:Text", "CP-SAT status for this instance"),
        ("sha256", "sc:Text", "sha256 of the instance file"),
    ]),
]


def render_croissant(stats: dict, files: dict) -> bytes:
    dist = []
    for s in stats["sources"]:
        if s["role"] != "data":
            continue
        enc = {"bdg2-electricity": "text/csv", "bdg2-electricity-cleaned": "text/csv", "bdg2-metadata": "text/csv",
               "uci-ld2011-2014": "application/zip"}[s["id"]]
        dist.append({"@type": "cr:FileObject", "@id": s["id"], "name": s["id"], "description": s["notes"],
                     "contentUrl": s["url"], "contentSize": f"{s['bytes']} B", "encodingFormat": enc, "sha256": s["sha256"]})
    for fid, path, desc, _cols in CROISSANT_TABLES:
        dist.append({"@type": "cr:FileObject", "@id": fid, "name": path, "description": desc, "contentUrl": path,
                     "contentSize": f"{len(files[path])} B", "encodingFormat": "text/csv", "sha256": sha256_bytes(files[path])})
    dist.append({"@type": "cr:FileObject", "@id": "stats", "name": "stats.json",
                 "description": "Every summary number quoted by the dataset card.", "contentUrl": "stats.json",
                 "contentSize": f"{len(files['stats.json'])} B", "encodingFormat": "application/json",
                 "sha256": sha256_bytes(files["stats.json"])})
    dist.append({"@type": "cr:FileSet", "@id": "instance-files", "name": "instances",
                 "description": "qtl.instance/v1 JSON files (template balancedWithin), one per instance.",
                 "encodingFormat": "application/json", "includes": "instances/*.json"})
    record_sets = []
    for fid, path, desc, cols in CROISSANT_TABLES:
        record_sets.append({
            "@type": "cr:RecordSet", "@id": fid + "-records", "name": fid + "-records", "description": desc,
            "field": [{"@type": "cr:Field", "@id": f"{fid}-records/{c}", "name": c, "description": d, "dataType": t,
                       "source": {"fileObject": {"@id": fid}, "extract": {"column": c}}} for c, t, d in cols],
        })
    record_sets.append({
        "@type": "cr:RecordSet", "@id": "instances", "name": "instances",
        "description": ("Instance files: id, tolerance, loads (N x T integer W), feasibility and reference optimum. "
                        "The reference phase plan is at $.reference.witness (trits: -1 phase A, 0 phase B, +1 phase C) "
                        "and is absent on proven-infeasible rungs, so it is not declared as a field here."),
        "field": [
            {"@type": "cr:Field", "@id": "instances/id", "name": "id", "dataType": "sc:Text",
             "source": {"fileSet": {"@id": "instance-files"}, "extract": {"jsonPath": "$.id"}}},
            {"@type": "cr:Field", "@id": "instances/tol", "name": "tol", "dataType": "sc:Integer",
             "description": "tolerance on max_t (max - min phase load), W",
             "source": {"fileSet": {"@id": "instance-files"}, "extract": {"jsonPath": "$.data.tol"}}},
            {"@type": "cr:Field", "@id": "instances/loads", "name": "loads", "dataType": "sc:Integer", "repeated": True,
             "description": "loads[i][t], integer W (row i = one client/building, column t = one time step)",
             "source": {"fileSet": {"@id": "instance-files"}, "extract": {"jsonPath": "$.data.loads"}}},
            {"@type": "cr:Field", "@id": "instances/feasible", "name": "feasible", "dataType": "sc:Boolean",
             "description": "whether a phase plan meets tol (false = CP-SAT proved infeasibility)",
             "source": {"fileSet": {"@id": "instance-files"}, "extract": {"jsonPath": "$.reference.feasible"}}},
            {"@type": "cr:Field", "@id": "instances/value", "name": "value", "dataType": "sc:Integer",
             "description": "CP-SAT optimum of max_t (max - min phase load), W",
             "source": {"fileSet": {"@id": "instance-files"}, "extract": {"jsonPath": "$.reference.value"}}},
        ],
    })
    cro = {
        "@context": CROISSANT_CONTEXT,
        "@type": "sc:Dataset",
        "conformsTo": "http://mlcommons.org/croissant/1.0",
        "name": "qtl-energy",
        "alternateName": "QTL Energy: three-phase balancing instances from real metered electricity",
        "description": ("Exact three-phase load-balancing decision instances (Quantum Ternary Computing for Lean, template "
                        "balancedWithin, trit -1/0/+1 = phase A/B/C) built from real metered electricity: UCI "
                        f"ElectricityLoadDiagrams20112014 ({stats['uci']['n_clients']} clients, 15-min kW, time labels in "
                        "Portuguese time) and the Building Data Genome Project 2 (hourly kWh). Each family has a tolerance "
                        "ladder from loose to the CP-SAT-proven optimum, plus a proven-infeasible rung (optimum - 1) wherever "
                        f"the optimum is at least 1. The package is the directory {PACKAGE_PATH} of the repository at url."),
        "license": ["https://creativecommons.org/licenses/by-sa/4.0/", "https://creativecommons.org/licenses/by/4.0/"],
        "url": REPO_URL,
        "version": "1.0.0",
        "keywords": ["three-phase balancing", "phase assignment", "electricity load", "smart meter", "constraint satisfaction",
                     "CP-SAT", "ternary", "Lean"],
        "citeAs": ("Miller, C. et al. The Building Data Genome Project 2, energy meter data from the ASHRAE Great Energy "
                   "Predictor III competition. Scientific Data 7, 368 (2020). doi:10.1038/s41597-020-00712-x; "
                   "Trindade, A. ElectricityLoadDiagrams20112014. UCI Machine Learning Repository (2015). doi:10.24432/C58C86"),
        "isBasedOn": [s["url"] for s in stats["sources"] if s["role"] == "data"],
        "distribution": dist,
        "recordSet": record_sets,
    }
    return json_bytes(cro)


# =========================================================================== main
def compute(fresh_timing: bool) -> dict:
    """Run the whole pipeline; return {relative path: bytes} for every committed output."""
    prov = load_provenance()
    fetch_sources(prov)
    uci = process_uci()
    bdg = process_bdg2()
    families = uci["families"] + bdg["families"]

    old = {}
    if INST.exists():
        for p in sorted(INST.glob("*.json")):
            with open(p) as f:
                old[f"instances/{p.name}"] = json.load(f)
    insts, rows, fam_stats = build_instances(families, old, fresh_timing)

    files = {}
    files.update(uci["tables"])
    files.update(bdg["tables"])
    inst_bytes = {k: json_bytes(v) for k, v in insts.items()}
    files.update(inst_bytes)
    files["data/instances_index.csv"] = render_index(rows, inst_bytes)
    stats = make_stats(prov, uci["stats"], bdg["stats"], fam_stats, rows)
    files["stats.json"] = json_bytes(stats)
    files["croissant.json"] = render_croissant(stats, files)
    files["README.md"] = render_card(stats)
    return files


def make_stats(prov, uci_stats, bdg_stats, fam_stats, rows) -> dict:
    import numpy
    import ortools
    import pandas

    n_feas = sum(1 for r in rows if r["feasible"])
    return {
        "dataset": DATASET,
        "retrieved": RETRIEVED,
        "software": {"ortools": ortools.__version__, "pandas": pandas.__version__, "numpy": numpy.__version__,
                     "solver": solver_name()},
        "sources": [{k: s[k] for k in ("id", "role", "file", "url", "sha256", "bytes", "licence", "notes")} for s in prov["sources"]],
        "uci": uci_stats,
        "bdg2": bdg_stats,
        "ladder": {"loose_pct": LOOSE_PCT, "medium_pct": MEDIUM_PCT},
        "families": fam_stats,
        "instances": rows,
        "counts": {
            "instances": len(rows), "families": len(fam_stats), "feasible": n_feas, "infeasible": len(rows) - n_feas,
            "proven_optimal_families": sum(1 for f in fam_stats.values() if f["optimal"]),
            "min_trits": min(r["n_trits"] for r in rows), "max_trits": max(r["n_trits"] for r in rows),
        },
    }


def render_only() -> dict:
    """Re-render the card, croissant and index from committed stats.json + instances."""
    with open(HERE / "stats.json") as f:
        stats = json.load(f)
    files = {}
    for p in sorted((HERE / "data").glob("*.csv")):
        files[f"data/{p.name}"] = p.read_bytes()
    for p in sorted(INST.glob("*.json")):
        files[f"instances/{p.name}"] = p.read_bytes()
    files["data/instances_index.csv"] = render_index(stats["instances"], files)
    files["stats.json"] = (HERE / "stats.json").read_bytes()
    files["croissant.json"] = render_croissant(stats, files)
    files["README.md"] = render_card(stats)
    return files


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="rebuild in memory and compare with committed files")
    ap.add_argument("--render", action="store_true", help="re-render card/croissant/index from committed stats")
    ap.add_argument("--fresh-timing", action="store_true", help="overwrite recorded wall-clock seconds")
    a = ap.parse_args(argv)
    t0 = time.time()
    files = render_only() if a.render else compute(a.fresh_timing)
    if a.check:
        bad = []
        for rel, b in sorted(files.items()):
            p = HERE / rel
            if not p.exists() or p.read_bytes() != b:
                bad.append(rel)
        committed = {f"instances/{p.name}" for p in INST.glob("*.json")} | {f"data/{p.name}" for p in DATA.glob("*.csv")}
        stray = sorted(committed - set(files))
        for rel in bad:
            print(f"[diff] {rel}")
        for rel in stray:
            print(f"[stray] {rel}")
        print(f"[check] {len(files)} files, {len(bad)} differ, {len(stray)} stray ({time.time() - t0:.0f}s)")
        return 1 if bad or stray else 0
    DATA.mkdir(exist_ok=True)
    INST.mkdir(exist_ok=True)
    if not a.render:
        for p in INST.glob("*.json"):
            if f"instances/{p.name}" not in files:
                p.unlink()
    for rel, b in sorted(files.items()):
        p = HERE / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if not p.exists() or p.read_bytes() != b:
            p.write_bytes(b)
            print(f"[write] {rel} ({len(b)} B)")
    print(f"[done] {len(files)} files in {time.time() - t0:.0f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
