#!/usr/bin/env python3
"""Build qtl-finance: real S&P 500 daily prices -> market-neutral book instances (hedgedWithin).

End to end and deterministic:

  1. download the sources into raw/ (git-ignored) from commit-pinned URLs and verify sha256;
  2. drop one-day spike-and-revert bad prints, then compute 2016 (formation) and 2017
     (out-of-sample) daily simple returns, an equal-weighted market, OLS betas and 2016 average
     dollar volume;
  3. flag constituents.csv rows that cannot describe the company in the price file (rule in
     constituent_check), then pick nested universes of N = 16, 24, 32, 48 names by a fixed
     liquidity rule;
  4. build hedgedWithin instances (trit -1/0/+1 = short/flat/long) for two families
     (dollar+beta neutral, dollar+beta+sector neutral), k in {N/2, 3N/4} (and k = N, fully
     invested, for dollar+beta), a tolerance ladder from loose to the proven optimum, and
     provably infeasible instances of two kinds: tol = v* - 1 where the beta constraint binds,
     and k above the sector-parity bound, which no beta tolerance can fix;
  5. solve every instance exactly: an exhaustive count of all 3^16 books for N = 16 (cross-checked
     with CP-SAT), OR-Tools CP-SAT optimality/infeasibility proofs for N >= 24, and an exact
     meet-in-the-middle count for fully invested books (cross-checked with CP-SAT). The witness is
     canonical (the lexicographically smallest optimal book), so it does not depend on solver luck;
  6. measure out-of-sample (2017) beta (with its OLS standard error) and market correlation of the
     reference books against 1,000 random dollar-neutral books with the same number of open
     positions, against the exact N = 16 populations, and against the market; measure how much
     six unadjusted corporate-action drops move the market and the betas;
  7. write data/, instances/, stats.json, provenance.json, croissant.json and README.md
     (README.md is rendered from card_template.md + stats.json, so no number is typed by hand).

Re-running reproduces every committed file byte for byte. The only measured quantity that is not
reproducible is wall-clock time (reference.seconds); it is kept from the committed instance file
when the solution is unchanged, unless --retime is given.

Usage:  python3 build.py [--retime] [--offline]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import shutil
import sys
import time
import urllib.request
from collections import Counter, OrderedDict

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, ROOT)
from qflux import core  # noqa: E402

RAW = os.path.join(HERE, "raw")
DATA = os.path.join(HERE, "data")
INST = os.path.join(HERE, "instances")
RETRIEVED = "2026-11-30"
# Where this package lives (the checkout's git remote is github.com/hrahman12/EE143-Silicon-Qubits;
# tests/test_finance.py compares this with `git remote get-url origin` when git is available).
REPO_URL = "https://github.com/hrahman12/EE143-Silicon-Qubits"
DATASET_URL = f"{REPO_URL}/tree/main/quantum-lean/datasets/qtl-finance"

PLOTLY_COMMIT = "0c447c47b757ad74edecab31f0d72f849d2e67c2"
SP500_COMMIT = "b810910b88f2959c93223efebd94ffdb78eb3e3a"

SOURCES = [
    {
        "key": "prices",
        "file": "all_stocks_5yr.csv",
        "url": f"https://raw.githubusercontent.com/plotly/datasets/{PLOTLY_COMMIT}/all_stocks_5yr.csv",
        "sha256": "6aea253cd19de60b568143991aaf1fa482456565c389205658d236e595e716cf",
        "bytes": 29580549,
        "licence": "MIT (licence of the plotly/datasets repository, LICENSE file, 'Copyright (c) 2019-2024 "
                   "Plotly Technologies Inc.'). The repository README does not document the origin of this "
                   "file; the licence of the original upstream dataset could not be verified from the build "
                   "environment.",
        "notes": "Daily open/high/low/close/volume for 505 tickers, 2013-02-08 to 2018-02-07, columns "
                 "date,open,high,low,close,volume,Name. File name, columns and date range match the Kaggle "
                 "dataset 'S&P 500 stock data' (Cam Nugent), which is the usual attribution, but that page was "
                 "not reachable from the build environment, so the attribution is not verified here. "
                 f"Pinned to plotly/datasets commit {PLOTLY_COMMIT} (HEAD of master on {RETRIEVED}).",
    },
    {
        "key": "constituents",
        "file": "constituents.csv",
        "url": f"https://raw.githubusercontent.com/datasets/s-and-p-500-companies/{SP500_COMMIT}/data/constituents.csv",
        "sha256": "5307d7ebfe868913b59c53463993b4ce4544a9bd031cf9d4fe4f093d743c4995",
        "bytes": 53594,
        "licence": "CC-BY-SA-4.0 (datapackage.json 'licenses' and README 'Source and licence': derived from "
                   "Wikipedia's 'List of S&P 500 companies').",
        "notes": "S&P 500 constituents as of the pinned commit (retrieved 2026-11-30), with GICS sector, "
                 "sub-industry and SEC CIK, scraped from Wikipedia by the datasets/s-and-p-500-companies "
                 "GitHub Action. It is NOT a 2016 "
                 "membership list: tickers that left the index or changed symbol after 2016 have no row "
                 f"(survivorship), and sectors are today's GICS labels. Pinned to commit {SP500_COMMIT} "
                 f"(HEAD of main on {RETRIEVED}).",
    },
    {
        "key": "plotly_license",
        "file": "plotly_datasets_LICENSE",
        "url": f"https://raw.githubusercontent.com/plotly/datasets/{PLOTLY_COMMIT}/LICENSE",
        "sha256": "842e29495d9d99eef9b6d5f2e442785cdd0ab39d81792b2c6302d17bb0cc6030",
        "bytes": 1086,
        "licence": "MIT",
        "notes": "Licence text of the plotly/datasets repository (evidence for the prices licence).",
    },
    {
        "key": "constituents_datapackage",
        "file": "s-and-p-500-companies_datapackage.json",
        "url": f"https://raw.githubusercontent.com/datasets/s-and-p-500-companies/{SP500_COMMIT}/datapackage.json",
        "sha256": "d2ff46bdf2ac7b713f04aaca3021d8a11f500e5abd6b2866aee5b86b2651b565",
        "bytes": 4694,
        "licence": "CC-BY-SA-4.0",
        "notes": "Frictionless datapackage descriptor of the constituents data (licence and source fields).",
    },
    {
        "key": "constituents_readme",
        "file": "s-and-p-500-companies_README.md",
        "url": f"https://raw.githubusercontent.com/datasets/s-and-p-500-companies/{SP500_COMMIT}/README.md",
        "sha256": "0bfca71aa389c9de900d57ebc0029b4fb4073f9bfae36df552058c9b110fcbac",
        "bytes": 3207,
        "licence": "CC-BY-SA-4.0",
        "notes": "README of the constituents repository ('Source and licence' section).",
    },
]

YEAR_FORM, YEAR_OOS = 2016, 2017
NS = (16, 24, 32, 48)
FAMILIES = OrderedDict([
    ("db", "dollar + beta neutral"),
    ("dbs", "dollar + beta + sector neutral"),
])
LADDER = (25, 5, 0)          # tol = v* + step, loose -> tight (v* = proven minimum |beta exposure|)
LAMBDA_UNIT = 100            # BEG penalty weight of 0/1 factors (dollars, sectors)
LAMBDA_BETA = 1              # BEG penalty weight of the beta factor
MU = 100                     # BEG penalty weight of the open-position term
TIME_LIMIT = 60.0            # CP-SAT seconds per solve
SPIKE_JUMP, SPIKE_REVERT = 0.25, 0.05   # bad-print rule (see load_market)
BIG_MOVE = 0.20              # |daily return| above this is listed as a large move (stats only)
# Large one-day drops that do NOT revert (so the bad-print rule keeps them) and whose dates coincide
# with publicly reported spin-offs/separations. The source files record no corporate actions, so
# this list cannot be derived from them: it comes from an independent review of the |r| > 20 %
# moves. They are KEPT as returns (the file does not adjust for spin-offs); the build only measures
# how much they move the market and the betas (stats.json corporate_action_sensitivity).
CORPORATE_ACTION_CANDIDATES = (("ARNC", "2016-11-01"), ("YUM", "2016-11-01"), ("CAG", "2016-11-10"),
                               ("XRX", "2017-01-03"), ("HPE", "2017-04-03"), ("HPE", "2017-09-01"))
OBJECTIVE = "min |beta exposure| s.t. dollars (and sectors) within tol, >= k open"
Z95 = 1.96                   # two-sided 5 % critical value for the book-beta t statistic
NORM_Q75 = 0.6744897501960817   # median of |Z| for Z ~ N(0, 1): median |beta_hat| when the true beta is 0
PCT_BAND_SE = 2.0            # a book is "at the random median" if |pct - 50| <= 2 binomial SE
N_RANDOM = 1000
SEED = 20161231
N_EXHAUSTIVE = 16


# ----------------------------------------------------------------------------------- helpers
def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch(src: dict, offline: bool) -> str:
    os.makedirs(RAW, exist_ok=True)
    path = os.path.join(RAW, src["file"])
    if not os.path.exists(path):
        if offline:
            raise SystemExit(f"missing {path} and --offline given")
        print(f"  downloading {src['url']}")
        tmp = path + ".part"
        with urllib.request.urlopen(src["url"], timeout=600) as r, open(tmp, "wb") as f:
            shutil.copyfileobj(r, f)
        os.replace(tmp, path)
    return path


def dumps(obj, indent=0) -> str:
    """Deterministic, readable JSON: lists of scalars on one line, everything else indented."""
    pad, pad1 = "  " * indent, "  " * (indent + 1)
    if isinstance(obj, dict):
        if not obj:
            return "{}"
        items = [f"{pad1}{json.dumps(k)}: {dumps(v, indent + 1)}" for k, v in obj.items()]
        return "{\n" + ",\n".join(items) + "\n" + pad + "}"
    if isinstance(obj, (list, tuple)):
        if all(not isinstance(x, (dict, list, tuple)) for x in obj):
            return "[" + ", ".join(json.dumps(x, ensure_ascii=False) for x in obj) + "]"
        return "[\n" + ",\n".join(pad1 + dumps(x, indent + 1) for x in obj) + "\n" + pad + "]"
    return json.dumps(obj, ensure_ascii=False)


def write_text(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def r6(x) -> float:
    return float(round(float(x), 6))


def iround(x: float) -> int:
    """Round half up (deterministic, documented): floor(x + 0.5)."""
    return int(math.floor(x + 0.5))


# ----------------------------------------------------------------------------------- market data
def load_market():
    prices = pd.read_csv(os.path.join(RAW, "all_stocks_5yr.csv"), dtype={"Name": str, "date": str})
    cons = pd.read_csv(os.path.join(RAW, "constituents.csv"), dtype=str)
    assert not prices.duplicated(["date", "Name"]).any()
    dates = sorted(prices["date"].unique())
    # Bad prints: a close that jumps more than SPIKE_JUMP from the previous close and is followed by
    # a close within SPIKE_REVERT of that previous close (a one-day spike that fully reverts) is
    # treated as missing. OHLC-inconsistent rows (close outside [low, high]) are only counted.
    srt = prices.sort_values(["Name", "date"], kind="mergesort")
    g = srt.groupby("Name")["close"]
    prev, nxt = g.shift(1), g.shift(-1)
    spike = ((srt["close"] / prev - 1).abs() > SPIKE_JUMP) & ((nxt / prev - 1).abs() < SPIKE_REVERT)
    flagged = srt.loc[spike, ["Name", "date", "close"]].assign(prev_close=prev[spike], next_close=nxt[spike])
    ohlc_bad = int(((prices["close"] < prices["low"]) | (prices["close"] > prices["high"])).sum())
    clean = prices.copy()
    clean.loc[spike.reindex(clean.index), "close"] = np.nan
    close = clean.pivot(index="date", columns="Name", values="close").sort_index()
    close = close[sorted(close.columns)]

    def year_returns(y):
        dy = [d for d in dates if d.startswith(str(y))]
        i0 = dates.index(dy[0])
        need = dates[i0 - 1: i0 + len(dy)]          # previous close + every close of the year
        P = close.loc[need]
        ok = P.notna().all()
        P = P.loc[:, ok]
        R = P.values[1:] / P.values[:-1] - 1.0
        return dy, need[0], pd.DataFrame(R, index=dy, columns=P.columns)

    d16, prev16, r16 = year_returns(YEAR_FORM)
    d17, prev17, r17 = year_returns(YEAR_OOS)
    m16 = r16.mean(axis=1).values
    m17 = r17.mean(axis=1).values

    def ols(R, m):
        mc = m - m.mean()
        X = R.values - R.values.mean(axis=0)
        beta = (X * mc[:, None]).sum(axis=0) / (mc * mc).sum()
        alpha = R.values.mean(axis=0) - beta * m.mean()
        resid = R.values - alpha - np.outer(m, beta)
        r2 = 1.0 - (resid ** 2).sum(axis=0) / (X ** 2).sum(axis=0)
        return beta, alpha, r2

    b16, a16, q16 = ols(r16, m16)
    b17, a17, q17 = ols(r17, m17)
    sub = prices[prices["date"].isin(d16)]
    adv = (sub["close"] * sub["volume"]).groupby(sub["Name"]).mean()
    hist = prices.groupby("Name")["date"].agg(["min", "max"]).sort_index()   # price history per ticker
    big = []
    for y, R in ((YEAR_FORM, r16), (YEAR_OOS, r17)):
        st = R.stack()
        st = st[st.abs() > BIG_MOVE]
        big += [(y, d, t, float(v)) for (d, t), v in st.items()]
    big.sort(key=lambda x: (x[1], x[2]))

    return dict(prices=prices, cons=cons, dates=dates, flagged=flagged, ohlc_bad=ohlc_bad, d16=d16, d17=d17, prev16=prev16, prev17=prev17,
                r16=r16, r17=r17, m16=m16, m17=m17,
                b16=pd.Series(b16, index=r16.columns), a16=pd.Series(a16, index=r16.columns),
                q16=pd.Series(q16, index=r16.columns),
                b17=pd.Series(b17, index=r17.columns), q17=pd.Series(q17, index=r17.columns),
                adv=adv, hist=hist, big=big, ols=ols)


CONSTITUENT_RULE = ("a constituents.csv row is flagged when its 'Founded' year is later than the year of the "
                    "ticker's first close in the price file, or its 'Date added' is later than the price "
                    "file's last date (the file only holds names in the index on that date). Either way the "
                    "row may describe a different, later company that reuses the ticker (or a company that "
                    "left the index and re-joined it); the rule cannot tell which. Flagged names keep their "
                    "row in universe_2016.csv but are not eligible for the universes.")


def constituent_check(M) -> dict:
    """{ticker: reason} for price-file tickers whose constituents.csv row fails CONSTITUENT_RULE."""
    import re
    cons = M["cons"].set_index("Symbol")
    last = M["dates"][-1]
    out = {}
    for t, (first, _) in M["hist"].iterrows():
        if t not in cons.index:
            continue
        why = []
        m = re.match(r"\s*(\d{4})", str(cons.loc[t, "Founded"]))
        if m and int(m.group(1)) > int(first[:4]):
            why.append(f"Founded {m.group(1)} but prices from {first}")
        added = cons.loc[t, "Date added"]
        if isinstance(added, str) and added > last:
            why.append(f"Date added {added} is after the price file's last date {last}")
        if why:
            out[t] = "; ".join(why)
    return out


def select_universe(M, flagged_cons):
    """Rank names with complete 2016 data by 2016 average daily dollar volume (close*volume),
    keep those whose ticker is in constituents.csv and whose row passes constituent_check, keep one
    ticker per SEC CIK (the more liquid share class). The first N of this list form universe N
    (nested)."""
    cons = M["cons"].set_index("Symbol")
    names16 = list(M["r16"].columns)
    adv = M["adv"][names16].sort_values(ascending=False, kind="mergesort")
    ranked, skipped, seen_cik = [], [], {}
    for t in adv.index:
        if t not in cons.index:
            skipped.append((t, "ticker not in current constituents.csv"))
            continue
        if t in flagged_cons:
            skipped.append((t, f"constituents.csv row flagged ({flagged_cons[t]})"))
            continue
        cik = cons.loc[t, "CIK"]
        if cik in seen_cik:
            skipped.append((t, f"same CIK as {seen_cik[cik]} (second share class)"))
            continue
        seen_cik[cik] = t
        ranked.append(t)
    return adv, ranked, skipped


# ----------------------------------------------------------------------------------- CP-SAT
def cpsat(beta, others, k, *, mode, tol_beta=None, fix=None, time_limit=TIME_LIMIT):
    """mode 'min': minimise |sum beta*s| s.t. others and >= k open.
    mode 'feas': find s with |sum beta*s| <= tol_beta.  mode 'maxopen': maximise open count
    with |sum beta*s| <= tol_beta.  others: list of (coef, tol)."""
    from ortools.sat.python import cp_model

    N = len(beta)
    m = cp_model.CpModel()
    L = [m.NewBoolVar(f"l{i}") for i in range(N)]
    S = [m.NewBoolVar(f"s{i}") for i in range(N)]
    for i in range(N):
        m.AddBoolOr([L[i].Not(), S[i].Not()])
    s = [L[i] - S[i] for i in range(N)]
    for coef, tol in others:
        e = sum(c * s[i] for i, c in enumerate(coef) if c)
        m.Add(e <= tol)
        m.Add(e >= -tol)
    opened = sum(L) + sum(S)
    m.Add(opened >= k)
    if others and others[0] == ([1] * N, 0):
        # redundant: exact dollar neutrality (#long = #short) makes the open count even
        z = m.NewIntVar(0, N // 2, "half_open")
        m.Add(opened == 2 * z)
    eb = sum(b * s[i] for i, b in enumerate(beta) if b)
    if fix:
        for i, v in fix.items():
            m.Add(L[i] == (1 if v == 1 else 0))
            m.Add(S[i] == (1 if v == -1 else 0))
    if mode == "min":
        t = m.NewIntVar(0, sum(abs(b) for b in beta), "t")
        m.Add(t >= eb)
        m.Add(t >= -eb)
        m.Minimize(t)
    else:
        m.Add(eb <= tol_beta)
        m.Add(eb >= -tol_beta)
        if mode == "maxopen":
            m.Maximize(opened)
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = time_limit
    solver.parameters.num_search_workers = 8
    solver.parameters.random_seed = 0
    t0 = time.perf_counter()
    st = solver.Solve(m)
    secs = time.perf_counter() - t0
    name = solver.StatusName(st)
    sol = None
    if st in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        sol = [int(solver.Value(L[i])) - int(solver.Value(S[i])) for i in range(N)]
    val = bound = None
    if mode in ("min", "maxopen") and sol is not None:
        val = int(round(solver.ObjectiveValue()))
        bound = int(round(solver.BestObjectiveBound()))
    return dict(status=name, value=val, bound=bound, sol=sol, seconds=secs)


def lexmin_book(beta, others, k, tol_beta):
    """Lexicographically smallest book (order -1 < 0 < +1, name 0 most significant) satisfying
    all constraints, by fixing one trit at a time (each step a CP-SAT feasibility proof)."""
    fix, t0 = {}, time.perf_counter()
    for i in range(len(beta)):
        for v in (-1, 0, 1):
            r = cpsat(beta, others, k, mode="feas", tol_beta=tol_beta, fix={**fix, i: v})
            if r["status"] in ("OPTIMAL", "FEASIBLE"):
                fix[i] = v
                break
            if r["status"] != "INFEASIBLE":
                raise RuntimeError(f"lexmin: undecided at trit {i} value {v}: {r['status']}")
        else:
            raise RuntimeError("lexmin: no value fits")
    return [fix[i] for i in range(len(beta))], time.perf_counter() - t0


def allopen_mitm(beta):
    """Exact answer for fully invested dollar-neutral books (every trit +-1, N/2 long, N/2 short):
    minimum |sum beta*s|, the number of books attaining it and the lexicographically smallest one.
    Meet in the middle over the 2^(N/2) sign vectors of each half (code bit 1 = long; name 0 is
    the most significant bit, so integer order = lexicographic order)."""
    t0 = time.perf_counter()
    beta = np.asarray(beta, dtype=np.int64)
    N = len(beta)
    h = N // 2
    assert N == 2 * h

    def half(b):
        q = len(b) // 2
        parts = []
        for bb in (b[:q], b[q:]):                  # high bits = first names
            n = len(bb)
            codes = np.arange(1 << n, dtype=np.int64)
            bits = (codes[:, None] >> np.arange(n - 1, -1, -1)) & 1
            parts.append(((2 * bits - 1) @ bb, bits.sum(axis=1)))
        (s_hi, p_hi), (s_lo, p_lo) = parts
        sums = (s_hi[:, None] + s_lo[None, :]).ravel()
        pops = (p_hi[:, None] + p_lo[None, :]).ravel()
        return sums, pops

    sA, pA = half(beta[:h])
    sB, pB = half(beta[h:])
    best, per_class = None, []
    for la in range(h + 1):
        ca = np.nonzero(pA == la)[0]
        cb = np.nonzero(pB == h - la)[0]
        if len(ca) == 0 or len(cb) == 0:
            continue
        sa, sb = sA[ca], sB[cb]
        order = np.argsort(sb, kind="stable")
        sbs = sb[order]
        pos = np.searchsorted(sbs, -sa)
        cand = []
        for off in (-1, 0):
            j = np.clip(pos + off, 0, len(sbs) - 1)
            cand.append(np.abs(sa + sbs[j]))
        v = int(np.minimum(*cand).min())
        best = v if best is None else min(best, v)
        per_class.append((ca, cb, sa, sbs, order))
    count, lex = 0, None
    for ca, cb, sa, sbs, order in per_class:
        targets = [-best] if best == 0 else [-best, best]   # sa + sb = +-best
        hit_any = np.zeros(len(ca), dtype=bool)
        for t in targets:
            lo = np.searchsorted(sbs, t - sa, side="left")
            hi = np.searchsorted(sbs, t - sa, side="right")
            count += int((hi - lo).sum())
            hit_any |= hi > lo
        if hit_any.any():
            i = int(np.nonzero(hit_any)[0][0])           # ca is increasing: first = lex smallest A
            a_code = int(ca[i])
            b_codes = []
            for t in targets:
                lo = np.searchsorted(sbs, t - sa[i], side="left")
                hi = np.searchsorted(sbs, t - sa[i], side="right")
                b_codes += [int(cb[order[j]]) for j in range(lo, hi)]
            cand = (a_code, min(b_codes))
            lex = cand if lex is None or cand < lex else lex
    a_code, b_code = lex
    wit = [1 if (a_code >> (h - 1 - j)) & 1 else -1 for j in range(h)]
    wit += [1 if (b_code >> (h - 1 - j)) & 1 else -1 for j in range(h)]
    return dict(value=best, count=count, witness=wit, seconds=time.perf_counter() - t0)


# ----------------------------------------------------------------------------------- exhaustive
def exhaustive16(beta, sec_matrix, b17, cov17, Sig17, var_m17):
    """All 3^16 books by meet in the middle. Returns, for every dollar-neutral book (the only
    books any instance can accept): lexicographic index, |beta exposure|, open count, sector-
    neutral flag, out-of-sample 2017 beta, correlation with the 2017 market and the 2017 daily
    return variance of the book with weights s / sum|s| (for the beta's standard error)."""
    N = len(beta)
    assert N == N_EXHAUSTIVE
    h = N // 2
    import itertools
    H = np.array(list(itertools.product((-1, 0, 1), repeat=h)), dtype=np.int64)  # lex order
    nH = H.shape[0]
    beta = np.asarray(beta, dtype=np.int64)
    A_idx, B_idx = slice(0, h), slice(h, N)
    out = dict(idx=[], abse=[], opened=[], sn=[], b17=[], c17=[], q17=[])
    halves = {}
    for nm, sl in (("A", A_idx), ("B", B_idx)):
        halves[nm] = dict(
            d=H.sum(axis=1), e=H @ beta[sl], o=np.abs(H).sum(axis=1), sec=H @ sec_matrix[sl],
            b=H @ b17[sl], c=H @ cov17[sl], q=np.einsum("ij,jk,ik->i", H, Sig17[sl, sl], H))
    cross = Sig17[A_idx, B_idx]
    A, B = halves["A"], halves["B"]
    t0 = time.perf_counter()
    step = 243
    for a0 in range(0, nH, step):
        a1 = min(nH, a0 + step)
        D = A["d"][a0:a1, None] + B["d"][None, :]
        mask = D == 0
        ia, ib = np.nonzero(mask)              # row-major: increasing lexicographic index
        ga = ia + a0
        e = A["e"][ga] + B["e"][ib]
        o = A["o"][ga] + B["o"][ib]
        sec = A["sec"][ga] + B["sec"][ib]
        sn = np.all(sec == 0, axis=1)
        bsum = A["b"][ga] + B["b"][ib]
        csum = A["c"][ga] + B["c"][ib]
        q = A["q"][ga] + B["q"][ib] + 2.0 * np.einsum("ij,ij->i", H[ga] @ cross, H[ib])
        with np.errstate(invalid="ignore", divide="ignore"):
            b_book = np.where(o > 0, bsum / np.maximum(o, 1), np.nan)
            c_book = np.where(q > 0, csum / np.sqrt(np.maximum(q, 1e-300) * var_m17), np.nan)
        out["idx"].append(ga.astype(np.int64) * nH + ib)
        out["abse"].append(np.abs(e))
        out["opened"].append(o)
        out["sn"].append(sn)
        out["b17"].append(b_book)
        out["c17"].append(c_book)
        out["q17"].append(q / np.maximum(o, 1) ** 2)       # variance of the weight-normalised book
    res = {k_: np.concatenate(v) for k_, v in out.items()}
    res["seconds"] = time.perf_counter() - t0
    res["total"] = nH * nH
    return res


def idx_to_book(idx: int, N: int) -> list[int]:
    s = []
    for _ in range(N):
        s.append(idx % 3 - 1)
        idx //= 3
    return s[::-1]


# ----------------------------------------------------------------------------------- science
def beta_se(q, b, var_m, n):
    """OLS standard error of the slope of a book's daily return on the market, from the book's
    return variance q, its slope b and the market variance var_m (all ddof 1) over n returns:
    SE^2 = (q - b^2 var_m) / ((n - 2) var_m)  (homoskedastic, independent days)."""
    return np.sqrt(np.maximum(q - b * b * var_m, 0.0) / ((n - 2) * var_m))


def book_metrics(s, b16, b17, cov17, Sig17, var_m17, n17):
    s = np.asarray(s, dtype=float)
    g = np.abs(s).sum()
    w = s / g
    q = float(w @ Sig17 @ w)
    b = float(w @ b17)
    se = float(beta_se(q, b, var_m17, n17))
    return dict(beta_2016=float(w @ b16), beta_2017=b, beta_2017_se=se, beta_2017_t=b / se,
                corr_2017=float((w @ cov17) / math.sqrt(q * var_m17)) if q > 0 else float("nan"))


def random_books(N, k, rng):
    """N_RANDOM dollar-neutral books with exactly k open positions (k/2 long, k/2 short), names
    drawn uniformly without replacement."""
    books = np.zeros((N_RANDOM, N), dtype=np.int64)
    for r in range(N_RANDOM):
        p = rng.permutation(N)[:k]
        books[r, p[: k // 2]] = 1
        books[r, p[k // 2:]] = -1
    return books


def summary(x) -> dict:
    x = np.asarray(x, dtype=float)
    return {"mean": r6(x.mean()), "median": r6(np.median(x)), "p10": r6(np.percentile(x, 10)),
            "p90": r6(np.percentile(x, 90))}


def corporate_action_sensitivity(M, U):
    """Re-estimate the market and the betas of the selected names with the CORPORATE_ACTION_CANDIDATES
    returns treated as missing (the market is then the mean of the remaining names that day).
    Returns the stats block and the 2017 beta changes of the names in U (for the reference books)."""
    big = {(t, d): v for _, d, t, v in M["big"]}
    events = []
    for t, d in CORPORATE_ACTION_CANDIDATES:
        assert (t, d) in big and big[(t, d)] < -BIG_MOVE, (t, d)
        events.append(OrderedDict([("ticker", t), ("date", d), ("return", r6(big[(t, d)])),
                                   ("in_universes", t in U)]))
    out = OrderedDict([
        ("rule", "returns listed in events treated as missing; market = mean of the remaining names that "
                 "day; betas of the selected names re-estimated by OLS on that market"),
        ("events", events),
    ])
    d17 = None
    for y, R, m, b, key in ((YEAR_FORM, M["r16"], M["m16"], M["b16"], "2016"),
                            (YEAR_OOS, M["r17"], M["m17"], M["b17"], "2017")):
        R2 = R.copy()
        for t, d in CORPORATE_ACTION_CANDIDATES:
            if d.startswith(str(y)):
                R2.loc[d, t] = np.nan
        m2 = R2.mean(axis=1).values
        b2 = pd.Series(M["ols"](R[U], m2)[0], index=U)
        db = b2 - b[U]
        changes = [OrderedDict([("ticker", t), ("coef", iround(100 * b[t])), ("coef_if_missing", iround(100 * b2[t]))])
                   for t in U if iround(100 * b[t]) != iround(100 * b2[t])]
        out[key] = OrderedDict([
            ("events", sum(1 for _, d in CORPORATE_ACTION_CANDIDATES if d.startswith(str(y)))),
            ("market_max_abs_change", r6(np.abs(m2 - m).max())),
            ("max_abs_beta_change_n48", r6(db.abs().max())),
            ("coef_changes_n48", changes),
        ])
        if key == "2017":
            d17 = db
    return out, d17


# ----------------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--retime", action="store_true", help="overwrite committed solve times")
    ap.add_argument("--offline", action="store_true", help="never download")
    args = ap.parse_args()

    print("1. sources")
    prov = []
    for src in SOURCES:
        path = fetch(src, args.offline)
        h, n = sha256_file(path), os.path.getsize(path)
        assert h == src["sha256"], f"sha256 mismatch for {src['file']}: {h}"
        assert n == src["bytes"], f"size mismatch for {src['file']}"
        prov.append(OrderedDict([("key", src["key"]), ("file", f"raw/{src['file']}"), ("url", src["url"]),
                                 ("sha256", h), ("bytes", n), ("retrieved", RETRIEVED),
                                 ("licence", src["licence"]), ("notes", src["notes"])]))

    print("2. returns, market, betas")
    M = load_market()
    prices, cons = M["prices"], M["cons"].set_index("Symbol")
    r16, r17, m16, m17 = M["r16"], M["r17"], M["m16"], M["m17"]
    b16, b17 = M["b16"], M["b17"]

    print("3. universes")
    flagged_cons = constituent_check(M)
    adv, ranked, skipped = select_universe(M, flagged_cons)
    U = ranked[: max(NS)]
    assert not set(U) & set(flagged_cons)
    sel_rank = {t: i + 1 for i, t in enumerate(ranked)}
    adv_rank = {t: i + 1 for i, t in enumerate(adv.index)}

    # ---------- data tables
    os.makedirs(DATA, exist_ok=True)
    rows = []
    for t in adv.index:
        in_c = t in cons.index
        rows.append(OrderedDict([
            ("ticker", t), ("in_constituents", int(in_c)),
            ("gics_sector", cons.loc[t, "GICS Sector"] if in_c else ""),
            ("security", cons.loc[t, "Security"] if in_c else ""),
            ("cik", cons.loc[t, "CIK"] if in_c else ""),
            ("constituent_check", flagged_cons.get(t, "")),
            ("adv_2016_usd", f"{adv[t]:.2f}"), ("adv_rank_2016", adv_rank[t]),
            ("selection_rank", sel_rank.get(t, "")),
            ("beta_2016", f"{b16[t]:.10f}"), ("alpha_2016_daily", f"{M['a16'][t]:.8f}"),
            ("r2_2016", f"{M['q16'][t]:.6f}"), ("beta_coef_x100", iround(100 * b16[t])),
            ("complete_2017", int(t in b17.index)),
            ("beta_2017", f"{b17[t]:.10f}" if t in b17.index else ""),
        ]))
    fl = M["flagged"]
    pd.DataFrame(OrderedDict([
        ("ticker", fl["Name"].values), ("date", fl["date"].values),
        ("close", [f"{x:.4f}" for x in fl["close"]]), ("prev_close", [f"{x:.4f}" for x in fl["prev_close"]]),
        ("next_close", [f"{x:.4f}" for x in fl["next_close"]]),
        ("rule", [f"|close/prev-1| > {SPIKE_JUMP} and |next/prev-1| < {SPIKE_REVERT}"] * len(fl)),
    ])).to_csv(os.path.join(DATA, "flagged_prices.csv"), index=False, lineterminator="\n")
    assert all(t in b17.index for t in U), "a selected name lacks complete 2017 closes"
    uni_df = pd.DataFrame(rows)
    uni_df.to_csv(os.path.join(DATA, "universe_2016.csv"), index=False, lineterminator="\n")

    dates_all = list(M["d16"]) + list(M["d17"])
    ret = OrderedDict()
    ret["date"] = dates_all
    ret["mkt_ew"] = [f"{x:.8f}" for x in list(m16) + list(m17)]
    for t in U:
        ret[t] = [f"{x:.8f}" for x in list(r16[t].values) + list(r17[t].values)]
    pd.DataFrame(ret).to_csv(os.path.join(DATA, "returns_2016_2017.csv"), index=False, lineterminator="\n")

    # ---------- per-universe arrays
    n17 = len(m17)
    S17 = r17[U].values
    cov17_all = ((S17 - S17.mean(0)) * (m17 - m17.mean())[:, None]).sum(0) / (n17 - 1)
    Sig17_all = np.cov(S17, rowvar=False, ddof=1)
    var_m17 = float(np.var(m17, ddof=1))

    old = {}
    if os.path.isdir(INST):
        for fn in os.listdir(INST):
            if fn.endswith(".json"):
                with open(os.path.join(INST, fn)) as f:
                    old[fn] = json.load(f)
    os.makedirs(INST, exist_ok=True)   # stale files are removed only after a successful build

    instances, stats_inst, science_books, exhaustive_stats = [], [], [], {}
    random_stats, long_only, capacity = {}, OrderedDict(), OrderedDict()
    count_rows = []
    for N in NS:
        T = U[:N]
        coef = [iround(100 * b16[t]) for t in T]
        sectors = [cons.loc[t, "GICS Sector"] for t in T]
        sec_names = sorted(set(sectors))
        sec_coef = {s_: [1 if x == s_ else 0 for x in sectors] for s_ in sec_names}
        b16v = np.array([b16[t] for t in T])
        b17v = np.array([b17[t] for t in T])
        cov17 = cov17_all[:N]
        Sig17 = Sig17_all[:N, :N]
        assets = [OrderedDict([("ticker", t), ("security", cons.loc[t, "Security"]),
                               ("sector", cons.loc[t, "GICS Sector"]),
                               ("beta_2016", r6(b16[t])), ("beta_2017", r6(b17[t])),
                               ("adv_2016_usd", float(round(adv[t], 2)))]) for t in T]

        ex = None
        if N == N_EXHAUSTIVE:
            print(f"   exhaustive 3^{N} books")
            ex = exhaustive16(coef, np.array([[sec_coef[s_][i] for s_ in sec_names] for i in range(N)],
                                             dtype=np.int64), b17v, cov17, Sig17, var_m17)
            print(f"   ... {ex['total']} books, {len(ex['idx'])} dollar-neutral, {ex['seconds']:.1f} s")
            ex["se17"] = beta_se(ex["q17"], ex["b17"], var_m17, n17)

        def baseline(o):
            """1,000 random dollar-neutral books with exactly o open positions (seed fixed per N, o)."""
            key = f"n{N}-open{o}"
            if key not in random_stats:
                rb = random_books(N, o, np.random.default_rng([SEED, N, o]))
                met = [book_metrics(b, b16v, b17v, cov17, Sig17, var_m17, n17) for b in rb]
                random_stats[key] = OrderedDict([
                    ("N", N), ("open", o), ("books", N_RANDOM), ("seed", [SEED, N, o]),
                    ("abs_beta_2016", summary([abs(x["beta_2016"]) for x in met])),
                    ("abs_beta_2017", summary([abs(x["beta_2017"]) for x in met])),
                    ("abs_corr_2017", summary([abs(x["corr_2017"]) for x in met])),
                    ("beta_2017_se", summary([x["beta_2017_se"] for x in met])),
                    ("share_abs_t_2017_below_1_96", r6(np.mean([abs(x["beta_2017_t"]) < Z95 for x in met]))),
                    ("_abs_b17", np.array([abs(x["beta_2017"]) for x in met])),
                    ("_abs_c17", np.array([abs(x["corr_2017"]) for x in met])),
                ])
            return random_stats[key]

        lo = book_metrics([1] * N, b16v, b17v, cov17, Sig17, var_m17, n17)
        long_only[str(N)] = OrderedDict([("beta_2016", r6(lo["beta_2016"])), ("beta_2017", r6(lo["beta_2017"])),
                                         ("corr_2017", r6(lo["corr_2017"]))])

        for fam in FAMILIES:
            others = [([1] * N, 0)]
            factors_other = [OrderedDict([("name", "dollars"), ("coef", [1] * N), ("tol", 0),
                                          ("lambda", LAMBDA_UNIT)])]
            if fam == "dbs":
                for s_ in sec_names:
                    others.append((sec_coef[s_], 0))
                    factors_other.append(OrderedDict([("name", f"sector:{s_}"), ("coef", sec_coef[s_]),
                                                      ("tol", 0), ("lambda", LAMBDA_UNIT)]))

            def make(k, tol, ref, kind):
                factors = [factors_other[0],
                           OrderedDict([("name", "beta"), ("coef", coef), ("tol", tol), ("lambda", LAMBDA_BETA)])]
                factors += factors_other[1:]
                iid = f"sp500-n{N}-{fam}-k{k}-tol{tol}"
                title = (f"{N} liquid S&P 500 stocks, {FAMILIES[fam]}, at least {k} open, "
                         f"net beta within +-{tol / 100:.2f}")
                inst = OrderedDict([
                    ("schema", core.SCHEMA), ("id", f"finance/{iid}"), ("template", "hedgedWithin"),
                    ("domain", "finance"), ("title", title),
                    ("trit_meaning", {"-1": "short", "0": "flat", "1": "long"}),
                    ("units", OrderedDict([
                        ("dollars", "equal-notional positions (+1 long, -1 short)"),
                        ("beta", "0.01 beta per unit notional; coef_i = floor(100*beta_i,2016 + 0.5)"),
                        ("sector", "equal-notional positions within one GICS sector"),
                    ])),
                    ("data", OrderedDict([("factors", factors), ("k", k), ("mu", MU),
                                          ("tickers", list(T))])),
                    ("assets", assets),
                    ("provenance", OrderedDict([
                        ("dataset", "qtl-finance"),
                        ("source", "plotly/datasets all_stocks_5yr.csv (daily S&P 500 OHLCV 2013-02-08..2018-02-07) "
                                   "+ datasets/s-and-p-500-companies constituents.csv (GICS sector, CIK)"),
                        ("selection", f"top {N} by 2016 average daily dollar volume (close*volume) among the "
                                      f"{len(r16.columns)} names with complete 2016 closes whose ticker is in "
                                      "constituents.csv (row not flagged by the constituent check), one ticker "
                                      "per CIK"),
                        ("rows", f"close prices {M['prev16']}..{M['d16'][-1]} ({len(M['d16'])} daily returns per "
                                 f"name); market = equal-weighted mean of {len(r16.columns)} names; beta by OLS"),
                        ("family", fam),
                    ])),
                    ("reference", ref),
                ])
                ok = core.check(inst, ref["witness"])["valid"] if ref.get("witness") is not None else None
                if ref["feasible"]:
                    assert ok, f"{iid}: reference witness rejected by qflux.core.check"
                fn = f"{iid}.json"
                prev = old.get(fn)
                if prev is not None and not args.retime:
                    a = {k_: v for k_, v in prev.get("reference", {}).items() if k_ != "seconds"}
                    b = {k_: v for k_, v in ref.items() if k_ != "seconds"}
                    if json.loads(json.dumps(a)) == json.loads(json.dumps(b)):
                        ref["seconds"] = prev["reference"]["seconds"]
                write_text(os.path.join(INST, fn), dumps(inst) + "\n")
                instances.append(inst)
                stats_inst.append(OrderedDict([
                    ("id", inst["id"]), ("file", f"instances/{fn}"), ("N", N), ("family", fam), ("k", k),
                    ("tol", tol), ("kind", kind), ("feasible", ref["feasible"]), ("method", ref["method"]),
                    ("status", ref["status"]), ("optimal", ref["optimal"]), ("value", ref["value"]),
                    ("lower_bound", ref["lower_bound"]), ("count", ref.get("count")),
                    ("witness_open", (sum(1 for x in ref["witness"] if x) if ref.get("witness") else None)),
                ]))
                return inst

            def count_of(k, tol):
                m = (ex["abse"] <= tol) & (ex["opened"] >= k)
                if fam == "dbs":
                    m &= ex["sn"]
                return m

            # ------- which k: N/2, 3N/4 (db also gets k = N: fully invested, every name long or short).
            # dbs: dollar neutrality makes the open count even and every sector (tol 0) must be half
            # long, half short, so at most k_par = sum over sectors of (size - size mod 2) positions can
            # be open whatever the beta tolerance. dbs also gets the group k = k_par when the beta
            # constraint binds there (v* > 0): its tol = v* - 1 rung is the beta capacity boundary.
            if fam == "dbs":
                sizes = OrderedDict((s_, sum(sec_coef[s_])) for s_ in sec_names)
                k_par = sum(n_ - n_ % 2 for n_ in sizes.values())
                rp = cpsat(coef, others, 0, mode="maxopen", tol_beta=sum(abs(c) for c in coef))
                r0 = cpsat(coef, others, 0, mode="maxopen", tol_beta=0)
                rv = cpsat(coef, others, k_par, mode="min")
                assert rp["status"] == r0["status"] == rv["status"] == "OPTIMAL", (rp, r0, rv)
                assert rp["value"] == k_par, ("parity bound", rp["value"], k_par)
                kmax0, v_par = r0["value"], rv["value"]
                assert (kmax0 < k_par) == (v_par > 0)
                if ex is not None:
                    assert int(ex["opened"][ex["sn"]].max()) == k_par
                    assert int(ex["opened"][ex["sn"] & (ex["abse"] == 0)].max()) == kmax0
                    assert int(ex["abse"][ex["sn"] & (ex["opened"] >= k_par)].min()) == v_par
                capacity[str(N)] = OrderedDict([
                    ("sector_sizes", sizes), ("parity_bound", k_par), ("max_open_beta_tol0", kmax0),
                    ("vstar_at_parity_bound", v_par), ("beta_binds", bool(v_par > 0)),
                    ("method", "exhaustive + cp-sat" if ex is not None else "cp-sat"),
                ])
                print(f"   n{N}-dbs: parity bound {k_par}, max open at beta tol 0 = {kmax0}, "
                      f"v* at the bound = {v_par}")
                sizes_txt = ", ".join(f"{s_} {n_}" for s_, n_ in sizes.items())
                ks = [N // 2, 3 * N // 4] + ([k_par] if v_par > 0 else [])
            else:
                ks = [N // 2, 3 * N // 4, N]
            ks = sorted(set(ks))

            def make_parity(k, rr=None):
                """k above the dollar+sector parity bound: infeasible at any beta tolerance."""
                rr = rr or cpsat(coef, others, k, mode="min")
                assert fam == "dbs" and k > k_par and rr["status"] == "INFEASIBLE", (fam, k, rr)
                tol = LADDER[0]
                ref = OrderedDict([
                    ("method", "exhaustive" if ex is not None else "cp-sat"), ("feasible", False),
                    ("status", "INFEASIBLE"), ("optimal", False), ("value", None), ("lower_bound", None),
                    ("witness", None), ("seconds", r6(ex["seconds"] if ex is not None else rr["seconds"])),
                    ("objective", OBJECTIVE),
                    ("notes", f"Infeasible at ANY beta tolerance (marked at the loosest rung, tol {tol}); the "
                              "beta constraint plays no part. Dollar neutrality (#long = #short) makes the "
                              "number of open positions even, and every sector (tol 0) must be half long and "
                              "half short, so a sector of n names holds at most n - (n mod 2) open positions. "
                              f"Sector sizes ({sizes_txt}) allow at most {k_par} open positions, fewer than "
                              f"k = {k}. CP-SAT proves INFEASIBLE"
                              + (" and the exhaustive count over all 3^16 books is 0" if ex is not None else "")
                              + ". The objective has no feasible point, so value is null and optimal is false."),
                    ("parity_bound", k_par),
                ])
                if ex is not None:
                    ref["count"] = int(count_of(k, tol).sum())
                    assert ref["count"] == 0 and int(count_of(k, 10 ** 9).sum()) == 0
                make(k, tol, ref, "infeasible-parity")

            for k in ks:
                group = f"n{N}-{fam}-k{k}"
                allopen = fam == "db" and k == N
                if allopen:
                    mm = allopen_mitm(coef)
                    rc = cpsat(coef, others, k, mode="min")
                    assert rc["status"] == "OPTIMAL" and rc["value"] == mm["value"], (group, rc, mm["value"])
                    r = dict(status="OPTIMAL", value=mm["value"], bound=mm["value"], seconds=mm["seconds"])
                    method = "exhaustive" if ex is not None else "meet-in-the-middle"
                    print(f"   {group}: meet-in-the-middle value={r['value']} books={mm['count']} "
                          f"({r['seconds']:.2f} s); CP-SAT agrees ({rc['seconds']:.2f} s)")
                else:
                    r = cpsat(coef, others, k, mode="min")
                    method = "exhaustive" if ex is not None else "cp-sat"
                    print(f"   {group}: CP-SAT {r['status']} value={r['value']} ({r['seconds']:.2f} s)")
                if ex is not None:
                    m_any = count_of(k, 10 ** 9)
                    vstar_ex = int(ex["abse"][m_any].min()) if m_any.any() else None
                    assert (vstar_ex is None) == (r["status"] == "INFEASIBLE"), group
                    if vstar_ex is not None:
                        assert r["status"] == "OPTIMAL" and r["value"] == vstar_ex, (group, r, vstar_ex)
                if r["status"] == "INFEASIBLE":
                    make_parity(k, r)
                    continue
                if r["status"] != "OPTIMAL":
                    raise RuntimeError(f"{group}: not proven optimal ({r['status']})")
                vstar = r["value"]
                wit, lsecs = lexmin_book(coef, others, k, vstar)
                if allopen:
                    assert wit == mm["witness"], (group, wit, mm["witness"])
                if ex is not None:
                    m_opt = count_of(k, vstar)
                    lex_ex = idx_to_book(int(ex["idx"][m_opt].min()), N)
                    assert lex_ex == wit, (group, lex_ex, wit)
                    if allopen:
                        assert int(m_opt.sum()) == mm["count"], (group, int(m_opt.sum()), mm["count"])
                met = book_metrics(wit, b16v, b17v, cov17, Sig17, var_m17, n17)
                n_open = int(sum(1 for x in wit if x))
                rs = baseline(n_open)
                pct_b = float(np.mean(rs["_abs_b17"] < abs(met["beta_2017"])) * 100)
                pct_c = float(np.mean(rs["_abs_c17"] < abs(met["corr_2017"])) * 100)
                pse = 100.0 * math.sqrt(max(pct_b / 100 * (1 - pct_b / 100), 0.0) / N_RANDOM)
                side = ("below" if pct_b + PCT_BAND_SE * pse < 50 else
                        "above" if pct_b - PCT_BAND_SE * pse > 50 else "at")
                sb = OrderedDict([
                    ("group", group), ("N", N), ("family", fam), ("k", k), ("vstar", vstar),
                    ("open", n_open), ("witness", wit),
                    ("longs", [T[i] for i in range(N) if wit[i] == 1]),
                    ("shorts", [T[i] for i in range(N) if wit[i] == -1]),
                    ("beta_2016", r6(met["beta_2016"])), ("beta_2017", r6(met["beta_2017"])),
                    ("beta_2017_se", r6(met["beta_2017_se"])), ("beta_2017_t", r6(met["beta_2017_t"])),
                    ("beta_2017_consistent_with_zero", bool(abs(met["beta_2017_t"]) < Z95)),
                    ("corr_2017", r6(met["corr_2017"])),
                    ("random_baseline", f"n{N}-open{n_open}"),
                    ("random_abs_beta_2017_median", rs["abs_beta_2017"]["median"]),
                    ("random_abs_corr_2017_median", rs["abs_corr_2017"]["median"]),
                    ("pct_random_with_smaller_abs_beta_2017", r6(pct_b)),
                    ("pct_random_with_smaller_abs_beta_2017_se", r6(pse)),
                    ("vs_random_median", side),
                    ("pct_random_with_smaller_abs_corr_2017", r6(pct_c)),
                ])
                if ex is not None:
                    m_opt = count_of(k, vstar)
                    pop = (ex["opened"] >= k) & (ex["sn"] if fam == "dbs" else True)
                    sb["exhaustive"] = OrderedDict()
                    for lab, msk in (("hedged", m_opt), ("population", pop)):
                        se_m = ex["se17"][msk]
                        sb["exhaustive"][f"books_{'hedged_in_sample' if lab == 'hedged' else 'population'}"] = \
                            int(msk.sum())
                        sb["exhaustive"][f"abs_beta_2017_{lab}"] = summary(np.abs(ex["b17"][msk]))
                        sb["exhaustive"][f"abs_corr_2017_{lab}"] = summary(np.abs(ex["c17"][msk]))
                        sb["exhaustive"][f"beta_2017_se_median_{lab}"] = r6(np.median(se_m))
                        sb["exhaustive"][f"noise_floor_median_abs_beta_2017_{lab}"] = r6(NORM_Q75 * np.median(se_m))
                        sb["exhaustive"][f"share_abs_t_2017_below_1_96_{lab}"] = \
                            r6(np.mean(np.abs(ex["b17"][msk]) < Z95 * se_m))
                science_books.append(sb)
                if ex is not None:
                    note = ("Exhaustive enumeration of all 3^16 = 43,046,721 books (meet in the middle); "
                            + ("the 2^16 fully invested meet-in-the-middle count and CP-SAT prove"
                               if allopen else "CP-SAT proves")
                            + " the same optimum, and the same canonical witness is found by enumeration and by "
                              "CP-SAT. seconds = enumeration wall time.")
                elif allopen:
                    note = ("Exact: meet in the middle over all 2^N fully invested sign vectors (C(N, N/2) "
                            "dollar-neutral books) gives the optimum and the number of optimal books "
                            f"({mm['count']}); CP-SAT proves the same optimum and the witness is fixed trit by "
                            "trit with CP-SAT feasibility proofs (the two methods agree on it). "
                            "seconds = meet-in-the-middle time.")
                else:
                    note = ("CP-SAT (OR-Tools) proves the optimum; the witness is fixed trit by trit with CP-SAT "
                            "feasibility proofs. seconds = optimisation + canonicalisation.")
                if vstar == 0:
                    note += (" v* = 0: an exactly beta-neutral book (in 0.01-beta units) exists, so optimality "
                             "is immediate once one is found.")
                for step in LADDER:
                    tol = vstar + step
                    ref = OrderedDict([
                        ("method", method), ("feasible", True),
                        ("status", "OPTIMAL"), ("optimal", True), ("value", vstar), ("lower_bound", r["bound"]),
                        ("witness", wit),
                        ("seconds", r6(ex["seconds"] if ex is not None else
                                       r["seconds"] + (0.0 if allopen else lsecs))),
                        ("objective", OBJECTIVE),
                        ("witness_rule", "lexicographically smallest optimal book (-1 < 0 < +1, tickers in "
                                         "data.tickers order)"),
                        ("notes", note),
                    ])
                    if ex is not None:
                        ref["count"] = int(count_of(k, tol).sum())
                    if allopen:
                        ref["optimal_books"] = mm["count"]
                    make(k, tol, ref, "ladder")
                if vstar > 0:
                    tol = vstar - 1
                    note = (f"tol = v* - 1 where v* = {vstar} is the proven minimum |beta exposure| with at least "
                            f"{k} open, so no book qualifies: here the beta constraint is what binds.")
                    if fam == "dbs" and k == k_par:
                        note += (f" This is the capacity boundary of the sector family: dollar and sector parity "
                                 f"allow {k_par} open positions, but with beta exactly neutral (tol 0) at most "
                                 f"{kmax0} can be open.")
                    ref = OrderedDict([
                        ("method", method), ("feasible", False),
                        ("status", "INFEASIBLE"), ("optimal", True), ("value", vstar), ("lower_bound", vstar),
                        ("witness", None), ("seconds", r6(ex["seconds"] if ex is not None else r["seconds"])),
                        ("objective", OBJECTIVE),
                        ("notes", note + (" The exhaustive count over all 3^16 books is 0." if ex is not None
                                          else "")),
                    ])
                    if ex is not None:
                        ref["count"] = int(count_of(k, tol).sum())
                        assert ref["count"] == 0
                    make(k, tol, ref, "infeasible-tol")

            # ------- dbs: the parity boundary itself, unless a k above it is already in the ladder
            if fam == "dbs" and k_par < N and not any(k > k_par for k in ks):
                make_parity(k_par + 1)

            if ex is not None:
                for k in ks:
                    for tol in range(0, 51):
                        count_rows.append((fam, k, tol, int(count_of(k, tol).sum())))

        if ex is not None:
            exhaustive_stats.update(OrderedDict([
                ("N", N), ("books_total", int(ex["total"])), ("books_dollar_neutral", int(len(ex["idx"]))),
                ("books_dollar_sector_neutral", int(ex["sn"].sum())),
            ]))

    pd.DataFrame(count_rows, columns=["family", "k_min", "tol", "books"]).to_csv(
        os.path.join(DATA, "n16_exhaustive_counts.csv"), index=False, lineterminator="\n")

    written = {os.path.basename(s["file"]) for s in stats_inst}
    for fn in sorted(set(old) - written):
        os.remove(os.path.join(INST, fn))

    # ---------- validate every instance with the shared checker (also asserted in tests)
    for inst in instances:
        ref = inst["reference"]
        if ref["feasible"]:
            assert core.check(inst, ref["witness"])["valid"]
        assert core.n_trits(inst) == len(inst["data"]["tickers"])
        assert 12 <= core.n_trits(inst) <= 64

    print("4. science + stats")
    for v in random_stats.values():
        v.pop("_abs_b17")
        v.pop("_abs_c17")
    # distinct reference books (several k groups share the same canonical book)
    uniq, seen = [], set()
    for b in science_books:
        key = (b["N"], tuple(b["witness"]))
        if key not in seen:
            seen.add(key)
            uniq.append(b)
    n_ref = len(uniq)
    side = Counter(b["vs_random_median"] for b in uniq)
    below_c = sum(1 for b in uniq if b["pct_random_with_smaller_abs_corr_2017"] < 50)
    zero_ok = [b["group"] for b in uniq if b["beta_2017_consistent_with_zero"]]
    signif = [b["group"] for b in uniq if not b["beta_2017_consistent_with_zero"]]
    mean_ref_b = float(np.mean([abs(b["beta_2017"]) for b in uniq]))
    mean_rnd_b = float(np.mean([b["random_abs_beta_2017_median"] for b in uniq]))
    mean_ref_c = float(np.mean([abs(b["corr_2017"]) for b in uniq]))
    mean_rnd_c = float(np.mean([b["random_abs_corr_2017_median"] for b in uniq]))
    max_ref_b = float(np.max([abs(b["beta_2017"]) for b in uniq]))
    max_ref_b16 = float(np.max([abs(b["beta_2016"]) for b in uniq]))
    se_ref = [b["beta_2017_se"] for b in uniq]
    rnd_share_t = float(np.mean([random_stats[b["random_baseline"]]["share_abs_t_2017_below_1_96"] for b in uniq]))
    ex_groups = [b for b in science_books if "exhaustive" in b]
    ex_all_lower = all(b["exhaustive"]["abs_beta_2017_hedged"]["median"]
                       < b["exhaustive"]["abs_beta_2017_population"]["median"] for b in ex_groups)
    ex_ratio = {b["group"]: b["exhaustive"]["abs_beta_2017_hedged"]["median"]
                / b["exhaustive"]["abs_beta_2017_population"]["median"] for b in ex_groups}
    # groups whose hedged set is a single book and its mirror image (2 books) are one observation,
    # not a distribution; the population comparison is summarised over the other groups
    ex_many = [b for b in ex_groups if b["exhaustive"]["books_hedged_in_sample"] > 2]
    ex_pair = [b for b in ex_groups if b["exhaustive"]["books_hedged_in_sample"] <= 2]
    sh_h = [b["exhaustive"]["share_abs_t_2017_below_1_96_hedged"] for b in ex_many]
    sh_p = [b["exhaustive"]["share_abs_t_2017_below_1_96_population"] for b in ex_many]
    nf_ratio = [b["exhaustive"]["abs_beta_2017_hedged"]["median"]
                / b["exhaustive"]["noise_floor_median_abs_beta_2017_hedged"] for b in ex_many]
    both = [t for t in b16.index if t in b17.index]
    beta_corr = float(np.corrcoef(b16[both].values, b17[both].values)[0, 1])
    groups_v0 = [b["group"] for b in science_books if b["vstar"] == 0]
    groups_vpos = OrderedDict((b["group"], b["vstar"]) for b in science_books if b["vstar"] > 0)
    sens, d17 = corporate_action_sensitivity(M, U)
    sens["2017"]["max_abs_reference_book_beta_2017_change"] = r6(max(
        abs(float(np.asarray(b["witness"], float) @ d17[U[:b["N"]]].values) / b["open"]) for b in uniq))
    hist = M["hist"]
    first_2017 = OrderedDict((t, d) for t, d in sorted(hist["min"].items(), key=lambda kv: (kv[1], kv[0]))
                             if d.startswith(str(YEAR_OOS)))

    counts = Counter(s["kind"] for s in stats_inst)
    stats = OrderedDict()
    stats["schema"] = "qtl.stats/v1"
    stats["dataset"] = "qtl-finance"
    stats["sources"] = OrderedDict([
        ("price_rows", int(len(prices))), ("price_tickers", int(prices["Name"].nunique())),
        ("price_first_date", M["dates"][0]), ("price_last_date", M["dates"][-1]),
        ("tickers_ending_before_last_date", int((hist["max"] < M["dates"][-1]).sum())),
        ("tickers_starting_after_first_date", int((hist["min"] > M["dates"][0]).sum())),
        ("tickers_first_traded_in_2017", first_2017),
        ("flagged_bad_prints", int(len(M["flagged"]))),
        ("flagged_tickers", sorted(set(M["flagged"]["Name"]))),
        ("ohlc_inconsistent_rows", M["ohlc_bad"]),
        ("big_moves_abs_return_above", BIG_MOVE),
        ("big_moves_2016", sum(1 for x in M["big"] if x[0] == YEAR_FORM)),
        ("big_moves_2017", sum(1 for x in M["big"] if x[0] == YEAR_OOS)),
        ("big_moves_in_universes", sum(1 for x in M["big"] if x[2] in U)),
        ("constituents_rows", int(len(cons))),
        ("constituents_sectors", int(cons["GICS Sector"].nunique())),
    ])
    stats["formation"] = OrderedDict([
        ("year", YEAR_FORM), ("first_close", M["prev16"]), ("last_close", M["d16"][-1]),
        ("trading_days", len(M["d16"])), ("names_complete", int(len(r16.columns))),
        ("market", "equal-weighted mean of daily simple returns of the names with complete closes"),
        ("market_mean_daily", r6(m16.mean())), ("market_sd_daily", r6(m16.std(ddof=1))),
        ("beta_mean", r6(b16.mean())), ("beta_median", r6(b16.median())), ("beta_sd", r6(b16.std(ddof=1))),
        ("beta_min", r6(b16.min())), ("beta_max", r6(b16.max())),
    ])
    stats["out_of_sample"] = OrderedDict([
        ("year", YEAR_OOS), ("first_close", M["prev17"]), ("last_close", M["d17"][-1]),
        ("trading_days", len(M["d17"])), ("names_complete", int(len(r17.columns))),
        ("formation_names_also_complete", int(len(set(r16.columns) & set(r17.columns)))),
        ("corr_beta2016_beta2017_across_names", r6(beta_corr)), ("corr_beta_names", len(both)),
        ("market_beta_on_itself", r6(np.polyfit(m17, m17, 1)[0])),
        ("market_corr_with_itself", r6(np.corrcoef(m17, m17)[0, 1])),
    ])
    n_skip_top = {}
    for N in NS:
        cutoff = adv_rank[U[N - 1]]
        n_skip_top[str(N)] = [t for t, why in skipped if adv_rank[t] < cutoff]
    stats["selection"] = OrderedDict([
        ("rule", "rank by 2016 average daily dollar volume (close*volume); keep tickers present in "
                 "constituents.csv whose row passes the constituent check; one ticker per CIK; universe N = "
                 "first N (nested)"),
        ("names_complete_2016", int(len(r16.columns))),
        ("names_with_sector", int(sum(1 for t in r16.columns if t in cons.index))),
        ("names_without_sector", int(sum(1 for t in r16.columns if t not in cons.index))),
        ("names_eligible", len(ranked)),
        ("constituent_check_rule", CONSTITUENT_RULE),
        ("constituent_flagged", OrderedDict(sorted(flagged_cons.items()))),
        ("constituent_flagged_complete_2016", sorted(t for t in flagged_cons if t in r16.columns)),
        # would any flagged name have made the N = 48 universe without the check? (liquidity rank)
        ("constituent_flagged_above_n48_cutoff", sorted(t for t in flagged_cons
                                                        if t in adv_rank and adv_rank[t] < adv_rank[U[-1]])),
        ("skipped_above_cutoff", n_skip_top),
        ("skipped_reasons", {t: why for t, why in skipped if adv_rank[t] < adv_rank[U[-1]]}),
    ])
    stats["universes"] = OrderedDict()
    for N in NS:
        T = U[:N]
        coefs = [iround(100 * b16[t]) for t in T]
        stats["universes"][str(N)] = OrderedDict([
            ("tickers", T), ("sectors", dict(sorted(Counter(cons.loc[t, "GICS Sector"] for t in T).items()))),
            ("beta_coef_min", min(coefs)), ("beta_coef_max", max(coefs)),
            ("beta_coef_sum", sum(coefs)),
        ])
    stats["instances"] = OrderedDict([
        ("count", len(stats_inst)), ("feasible", sum(1 for s in stats_inst if s["feasible"])),
        ("infeasible", sum(1 for s in stats_inst if not s["feasible"])),
        ("by_kind", dict(sorted(counts.items()))),
        ("trits_min", min(s["N"] for s in stats_inst)), ("trits_max", max(s["N"] for s in stats_inst)),
        ("ladder_steps", list(LADDER)), ("lambda_unit", LAMBDA_UNIT), ("lambda_beta", LAMBDA_BETA), ("mu", MU),
        ("cp_sat_time_limit_s", TIME_LIMIT),
        ("feasible_groups", len(science_books)),
        ("feasible_groups_vstar_zero", len(groups_v0)),
        ("vstar_nonzero_groups", groups_vpos),
        ("list", stats_inst),
    ])
    stats["capacity_dbs"] = capacity
    stats["exhaustive_n16"] = exhaustive_stats
    stats["corporate_action_sensitivity"] = sens
    stats["science"] = OrderedDict([
        ("metric", "book weights w = s / sum|s| (equal notional); beta_Y = sum w_i beta_i,Y (equals the OLS "
                   "beta of the book's daily return on the year-Y market); beta_2017_se = OLS standard error of "
                   "that slope (homoskedastic, independent days, n - 2 degrees of freedom); corr_2017 = "
                   "cov(book, mkt) / (sd(book) sd(mkt)) from the 2017 daily covariance matrix"),
        ("random_books", N_RANDOM), ("random_seed_base", SEED), ("z_critical", Z95),
        ("random_median_band_se", PCT_BAND_SE),
        ("random_median_rule", f"pct = share of the {N_RANDOM} random books with smaller 2017 |beta|; binomial "
                               f"SE = sqrt(p(1-p)/{N_RANDOM}); 'at' the random median if |pct - 50| <= "
                               f"{PCT_BAND_SE:g} SE, else 'below' or 'above'"),
        ("random_baseline", OrderedDict(sorted(random_stats.items(), key=lambda kv: (kv[1]["N"], kv[1]["open"])))),
        ("long_only_universe", long_only),
        ("reference_books", science_books),
        ("summary", OrderedDict([
            ("reference_groups", len(science_books)),
            ("reference_books", n_ref),
            ("distinct_books", [b["group"] for b in uniq]),
            ("below_random_median", side.get("below", 0)),
            ("at_random_median", side.get("at", 0)),
            ("above_random_median", side.get("above", 0)),
            ("at_random_median_books", [b["group"] for b in uniq if b["vs_random_median"] == "at"]),
            ("with_abs_corr_2017_below_random_median", below_c),
            ("beta_2017_consistent_with_zero", len(zero_ok)),
            ("beta_2017_significant", signif),
            ("beta_2017_se_min", r6(min(se_ref))), ("beta_2017_se_max", r6(max(se_ref))),
            ("beta_2017_se_mean", r6(np.mean(se_ref))),
            ("noise_floor_mean_abs_beta_2017", r6(math.sqrt(2 / math.pi) * np.mean(se_ref))),
            ("random_share_abs_t_2017_below_1_96_mean", r6(rnd_share_t)),
            ("mean_abs_beta_2017_reference", r6(mean_ref_b)),
            ("mean_random_median_abs_beta_2017", r6(mean_rnd_b)),
            ("max_abs_beta_2017_reference", r6(max_ref_b)),
            ("mean_abs_corr_2017_reference", r6(mean_ref_c)),
            ("mean_random_median_abs_corr_2017", r6(mean_rnd_c)),
            ("max_abs_beta_2016_reference", r6(max_ref_b16)),
            ("exhaustive_groups", len(ex_groups)),
            ("exhaustive_hedged_median_below_population_all", ex_all_lower),
            ("exhaustive_groups_many_books", [b["group"] for b in ex_many]),
            ("exhaustive_median_ratio_min", r6(min(ex_ratio[b["group"]] for b in ex_many))),
            ("exhaustive_median_ratio_max", r6(max(ex_ratio[b["group"]] for b in ex_many))),
            ("exhaustive_share_consistent_hedged_min", r6(min(sh_h))),
            ("exhaustive_share_consistent_hedged_max", r6(max(sh_h))),
            ("exhaustive_share_consistent_population_min", r6(min(sh_p))),
            ("exhaustive_share_consistent_population_max", r6(max(sh_p))),
            ("exhaustive_hedged_median_over_noise_floor_min", r6(min(nf_ratio))),
            ("exhaustive_hedged_median_over_noise_floor_max", r6(max(nf_ratio))),
            ("exhaustive_pair_groups", OrderedDict((b["group"], r6(ex_ratio[b["group"]])) for b in ex_pair)),
            ("market_beta", r6(np.polyfit(m17, m17, 1)[0])), ("market_corr", r6(np.corrcoef(m17, m17)[0, 1])),
            ("long_only_beta_2017_min", r6(min(v["beta_2017"] for v in long_only.values()))),
            ("long_only_corr_2017_min", r6(min(v["corr_2017"] for v in long_only.values()))),
        ])),
    ])
    print("   distinct books", n_ref, dict(side), "consistent with 0:", len(zero_ok), "ex ratios",
          {g: round(x, 3) for g, x in ex_ratio.items()})
    # The card's prose makes these qualitative claims; fail loudly if the data ever stops supporting them.
    assert ex_all_lower, "card claim: hedged N=16 books have lower median 2017 |beta| than the population"
    assert mean_ref_b < mean_rnd_b, "card claim: reference books beat random books on average"
    assert side.get("below", 0) > 0 and side.get("above", 0) > 0, "card claim: the books split around the random median"
    assert 2 * len(zero_ok) > n_ref and signif, "card claim: most, not all, 2017 book betas are consistent with 0"
    assert ex_many and all(ex_ratio[b["group"]] < 0.6 for b in ex_many), "card claim: hedge roughly halves |beta|"
    assert all(h > p_ + 0.2 for h, p_ in zip(sh_h, sh_p)) and max(sh_h) < 0.95, \
        "card claim: hedged books are far more often, but not always, consistent with zero beta"
    assert min(nf_ratio) > 1, "card claim: hedged median |beta| is above the pure-noise level"
    assert all(b["beta_2017_t"] < 0 for b in uniq if b["group"] in signif), "card claim: significant ones are negative"
    assert math.sqrt(2 / math.pi) * np.mean(se_ref) < mean_ref_b, "card claim: mean |beta| above the noise level"
    assert list(groups_vpos) == [f"n16-dbs-k{capacity['16']['parity_bound']}"], "card: v* > 0 only at N16 dbs k_par"
    assert [s_["id"] for s_ in stats_inst if s_["kind"] == "infeasible-tol"] == \
        [f"finance/sp500-n16-dbs-k{capacity['16']['parity_bound']}-tol0"], "card: one beta-binding infeasible instance"
    assert {"FOX", "FOXA", "IR"} <= set(flagged_cons), "card names FOX, FOXA and IR as flagged reuse cases"
    assert not stats["selection"]["constituent_flagged_above_n48_cutoff"], "card: none would have ranked inside"
    assert not any(e["in_universes"] for e in sens["events"])
    write_text(os.path.join(HERE, "stats.json"), dumps(stats) + "\n")

    print("5. provenance, croissant, card")
    write_text(os.path.join(HERE, "provenance.json"),
               dumps(OrderedDict([("dataset", "qtl-finance"), ("sources", prov)])) + "\n")
    write_croissant(stats)
    render_card(stats, instances)
    print(f"done: {len(instances)} instances")


def write_croissant(stats):
    files = [
        ("universe_2016.csv", "data/universe_2016.csv", "text/csv",
         "All names with complete 2016 closes: sector, liquidity, ranks and OLS betas."),
        ("returns_2016_2017.csv", "data/returns_2016_2017.csv", "text/csv",
         "Daily simple returns 2016-2017 of the 48 selected names and the equal-weighted market."),
        ("n16_exhaustive_counts.csv", "data/n16_exhaustive_counts.csv", "text/csv",
         "Exact number of the 3^16 books on the N=16 universe meeting each (family, k, tol)."),
        ("flagged_prices.csv", "data/flagged_prices.csv", "text/csv",
         "Closes treated as missing by the one-day spike-and-revert bad-print rule."),
        ("stats.json", "stats.json", "application/json", "Every summary number quoted by the card."),
    ]
    dist = []
    for fid, path, fmt, desc in files:
        dist.append(OrderedDict([
            ("@type", "cr:FileObject"), ("@id", fid), ("name", fid), ("description", desc),
            ("contentUrl", path), ("encodingFormat", fmt), ("sha256", sha256_file(os.path.join(HERE, path))),
        ]))
    dist.append(OrderedDict([
        ("@type", "cr:FileSet"), ("@id", "instance-files"), ("name", "instance-files"),
        ("description", "qtl.instance/v1 JSON files (template hedgedWithin), one per instance."),
        ("encodingFormat", "application/json"), ("includes", "instances/*.json"),
    ]))

    def field(rs, name, dtype, desc, fo, col=None, jsonpath=None):
        ext = OrderedDict([("column", col or name)]) if jsonpath is None else OrderedDict([("jsonPath", jsonpath)])
        src_key = "fileSet" if fo == "instance-files" else "fileObject"
        return OrderedDict([("@type", "cr:Field"), ("@id", f"{rs}/{name}"), ("name", name), ("description", desc),
                            ("dataType", dtype), ("source", OrderedDict([(src_key, {"@id": fo}), ("extract", ext)]))])

    uni = [("ticker", "sc:Text", "Ticker symbol as in the price file"),
           ("in_constituents", "sc:Integer", "1 if the ticker is in the 2026 constituents.csv"),
           ("gics_sector", "sc:Text", "GICS sector from constituents.csv (empty if absent)"),
           ("security", "sc:Text", "Security name from constituents.csv"),
           ("cik", "sc:Text", "SEC Central Index Key from constituents.csv"),
           ("constituent_check", "sc:Text", "Empty, or why the constituents.csv row may describe a different "
                                            "(later) company than the price history; flagged names are not "
                                            "eligible for the universes"),
           ("adv_2016_usd", "sc:Float", "Mean of close*volume over 2016 trading days (US dollars)"),
           ("adv_rank_2016", "sc:Integer", "Rank by adv_2016_usd among names with complete 2016 closes"),
           ("selection_rank", "sc:Integer", "Rank after the sector, constituent-check and one-per-CIK filters "
                                            "(empty if excluded)"),
           ("beta_2016", "sc:Float", "OLS slope of daily 2016 returns on the equal-weighted market"),
           ("alpha_2016_daily", "sc:Float", "OLS intercept (daily)"),
           ("r2_2016", "sc:Float", "OLS R^2"),
           ("beta_coef_x100", "sc:Integer", "floor(100*beta_2016 + 0.5), the instance coefficient"),
           ("complete_2017", "sc:Integer", "1 if the name has complete 2017 closes"),
           ("beta_2017", "sc:Float", "OLS slope of daily 2017 returns on the 2017 equal-weighted market")]
    ret = [("date", "sc:Date", "Trading date (return from the previous close to this close)"),
           ("mkt_ew", "sc:Float", "Equal-weighted market daily simple return")]
    ret += [(t, "sc:Float", f"Daily simple return of {t}") for t in stats["universes"]["48"]["tickers"]]
    cnt = [("family", "sc:Text", "db = dollar+beta neutral, dbs = dollar+beta+sector neutral"),
           ("k_min", "sc:Integer", "Minimum number of open positions"),
           ("tol", "sc:Integer", "Beta-exposure tolerance in 0.01-beta units"),
           ("books", "sc:Integer", "Number of the 3^16 books satisfying the constraints")]
    flg = [("ticker", "sc:Text", "Ticker"), ("date", "sc:Date", "Date of the flagged close"),
           ("close", "sc:Float", "Flagged close (US dollars)"), ("prev_close", "sc:Float", "Previous close"),
           ("next_close", "sc:Float", "Next close"), ("rule", "sc:Text", "Rule that flagged it")]
    ins = [("id", "sc:Text", "Instance id", "$.id"),
           ("title", "sc:Text", "Instance title", "$.title"),
           ("k", "sc:Integer", "Minimum open positions", "$.data.k"),
           ("feasible", "sc:Boolean", "Whether a book satisfying the instance exists", "$.reference.feasible"),
           ("value", "sc:Integer", "Proven minimum |beta exposure| v* (null when the non-beta constraints admit "
                                   "no book)", "$.reference.value"),
           ("method", "sc:Text", "Reference solver", "$.reference.method")]
    record_sets = [
        OrderedDict([("@type", "cr:RecordSet"), ("@id", "universe_2016"), ("name", "universe_2016"),
                     ("description", "One record per name with complete 2016 closes."),
                     ("key", {"@id": "universe_2016/ticker"}),
                     ("field", [field("universe_2016", n, d, s, "universe_2016.csv") for n, d, s in uni])]),
        OrderedDict([("@type", "cr:RecordSet"), ("@id", "returns_2016_2017"), ("name", "returns_2016_2017"),
                     ("description", "One record per trading day of 2016 and 2017."),
                     ("field", [field("returns_2016_2017", n, d, s, "returns_2016_2017.csv") for n, d, s in ret])]),
        OrderedDict([("@type", "cr:RecordSet"), ("@id", "n16_exhaustive_counts"), ("name", "n16_exhaustive_counts"),
                     ("description", "Exact book counts on the 16-name universe."),
                     ("field", [field("n16_exhaustive_counts", n, d, s, "n16_exhaustive_counts.csv")
                                for n, d, s in cnt])]),
        OrderedDict([("@type", "cr:RecordSet"), ("@id", "flagged_prices"), ("name", "flagged_prices"),
                     ("description", "Closes removed as bad prints."),
                     ("field", [field("flagged_prices", n, d, s, "flagged_prices.csv") for n, d, s in flg])]),
        OrderedDict([("@type", "cr:RecordSet"), ("@id", "instances"), ("name", "instances"),
                     ("description", "One record per qtl.instance/v1 file."),
                     ("field", [field("instances", n, d, s, "instance-files", jsonpath=j) for n, d, s, j in ins])]),
    ]
    ctx = OrderedDict([
        ("@language", "en"), ("@vocab", "https://schema.org/"), ("sc", "https://schema.org/"),
        ("cr", "http://mlcommons.org/croissant/"), ("rai", "http://mlcommons.org/croissant/RAI/"),
        ("dct", "http://purl.org/dc/terms/"),
        ("citeAs", "cr:citeAs"), ("column", "cr:column"), ("conformsTo", "dct:conformsTo"),
        ("data", {"@id": "cr:data", "@type": "@json"}), ("dataType", {"@id": "cr:dataType", "@type": "@vocab"}),
        ("equivalentProperty", "cr:equivalentProperty"),
        ("examples", {"@id": "cr:examples", "@type": "@json"}), ("extract", "cr:extract"), ("field", "cr:field"),
        ("fileProperty", "cr:fileProperty"), ("fileObject", "cr:fileObject"), ("fileSet", "cr:fileSet"),
        ("format", "cr:format"), ("includes", "cr:includes"), ("isLiveDataset", "cr:isLiveDataset"),
        ("jsonPath", "cr:jsonPath"), ("key", "cr:key"), ("md5", "cr:md5"), ("parentField", "cr:parentField"),
        ("path", "cr:path"), ("recordSet", "cr:recordSet"), ("references", "cr:references"), ("regex", "cr:regex"),
        ("repeated", "cr:repeated"), ("replace", "cr:replace"), ("samplingRate", "cr:samplingRate"),
        ("separator", "cr:separator"),
        ("source", "cr:source"), ("subField", "cr:subField"), ("transform", "cr:transform"),
    ])
    doc = OrderedDict([
        ("@context", ctx), ("@type", "sc:Dataset"), ("conformsTo", "http://mlcommons.org/croissant/1.0"),
        ("name", "qtl-finance"),
        ("description", "Market-neutral long/flat/short book instances (template hedgedWithin, trits -1/0/+1) built "
                        "from real daily S&P 500 prices (2016 formation, 2017 out of sample), with exact reference "
                        "solutions (exhaustive 3^16 count or OR-Tools CP-SAT) and an out-of-sample neutrality test."),
        ("license", "https://creativecommons.org/licenses/by-sa/4.0/"),
        ("url", DATASET_URL),
        ("version", "1.0.0"), ("datePublished", RETRIEVED),
        ("citeAs", "@misc{qtl_finance, title={qtl-finance: market-neutral book instances from S\\&P 500 daily "
                   "prices}, note={Quantum LEAN dataset package, built " + RETRIEVED + "; sources: plotly/datasets "
                   "all\\_stocks\\_5yr.csv and datasets/s-and-p-500-companies constituents.csv}}"),
        ("isBasedOn", [s["url"] for s in SOURCES[:2]]),
        ("keywords", ["finance", "S&P 500", "market neutral", "beta", "ternary", "constraint satisfaction",
                      "Lean", "benchmark"]),
        ("distribution", dist), ("recordSet", record_sets),
    ])
    write_text(os.path.join(HERE, "croissant.json"), json.dumps(doc, indent=2, ensure_ascii=False) + "\n")


def render_card(stats, instances):
    write_text(os.path.join(HERE, "README.md"), card_text(stats, instances))


def card_text(stats, instances) -> str:
    """README.md = card_template.md with {{key}} placeholders filled from stats.json + tables."""
    tpl_path = os.path.join(HERE, "card_template.md")
    with open(tpl_path, encoding="utf-8") as f:
        tpl = f.read()
    flat = {}

    def walk(prefix, obj):
        if isinstance(obj, dict):
            for k, v in obj.items():
                walk(f"{prefix}.{k}" if prefix else k, v)
        elif not isinstance(obj, list):
            flat[prefix] = obj

    walk("", stats)
    for bk in stats["science"]["reference_books"]:
        walk(f"book.{bk['group']}", bk)
    for it in stats["instances"]["list"]:
        walk(f"inst.{it['id'].split('/')[1]}", it)
    flat["exhaustive_n16.share_dollar_neutral_pct"] = 100.0 * stats["exhaustive_n16"]["books_dollar_neutral"] / \
        stats["exhaustive_n16"]["books_total"]
    flat["table.instances"] = instances_table(instances)
    flat["table.science"] = science_table(stats)
    flat["table.universes"] = universe_table(stats)
    flat["table.counts"] = counts_table(stats)
    why = stats["selection"]["skipped_reasons"]
    flat["list.skipped48"] = "; ".join(f"{t} ({why[t]})" for t in stats["selection"]["skipped_above_cutoff"]["48"])
    flat["list.skipped48_nosector"] = ", ".join(t for t in stats["selection"]["skipped_above_cutoff"]["48"]
                                               if why[t].startswith("ticker not in"))
    flat["list.tickers16"] = ", ".join(stats["universes"]["16"]["tickers"])
    flat["list.flagged"] = ", ".join(stats["sources"]["flagged_tickers"])
    flat["list.first2017"] = ", ".join(f"{t} {d}" for t, d in stats["sources"]["tickers_first_traded_in_2017"].items())
    flat["count.first2017"] = len(stats["sources"]["tickers_first_traded_in_2017"])
    cf = stats["selection"]["constituent_flagged"]
    flat["count.constituent_flagged"] = len(cf)
    flat["list.constituent_flagged"] = "; ".join(f"{t}: {why}" for t, why in cf.items())
    ca = stats["corporate_action_sensitivity"]
    flat["list.ca_events"] = ", ".join(f"{e['ticker']} {e['date']} ({100 * e['return']:+.1f} %)" for e in ca["events"])
    flat["count.ca_events"] = len(ca["events"])
    flat["list.ca_coef_changes_2016"] = ", ".join(f"{c['ticker']} {c['coef']} -> {c['coef_if_missing']}"
                                                  for c in ca["2016"]["coef_changes_n48"])
    flat["count.ca_coef_changes_2016"] = len(ca["2016"]["coef_changes_n48"])
    sm = stats["science"]["summary"]
    books = {b["group"]: b for b in stats["science"]["reference_books"]}
    flat["list.beta_significant"] = ", ".join(f"{g} (t = {books[g]['beta_2017_t']:+.2f})"
                                              for g in sm["beta_2017_significant"])
    flat["count.beta_significant"] = len(sm["beta_2017_significant"])
    flat["list.at_median"] = ", ".join(f"{g} ({books[g]['pct_random_with_smaller_abs_beta_2017']:.1f} "
                                       f"+- {books[g]['pct_random_with_smaller_abs_beta_2017_se']:.1f})"
                                       for g in sm["at_random_median_books"])
    flat["list.pair_groups"] = ", ".join(f"{g} ({x:.2f})" for g, x in sm["exhaustive_pair_groups"].items())
    flat["list.many_groups"] = ", ".join(sm["exhaustive_groups_many_books"])
    vnz = stats["instances"]["vstar_nonzero_groups"]
    flat["list.vstar_nonzero"] = ", ".join(f"{g} (v* = {v})" for g, v in vnz.items()) or "none"
    flat["count.vstar_nonzero"] = len(vnz)
    cap = stats["capacity_dbs"]
    flat["list.parity_bounds"] = ", ".join(str(c["parity_bound"]) for c in cap.values())
    flat["list.kmax0"] = ", ".join(str(c["max_open_beta_tol0"]) for c in cap.values())
    flat["list.capacity_N"] = ", ".join(cap)
    flat["list.beta_binds_N"] = ", ".join(N for N, c in cap.items() if c["beta_binds"]) or "none"
    flat["list.parity_only_N"] = ", ".join(N for N, c in cap.items() if not c["beta_binds"]) or "none"
    parity = [i for i in stats["instances"]["list"] if i["kind"] == "infeasible-parity"]
    flat["list.parity_instances"] = ", ".join(f"`{i['id'].split('/')[1]}`" for i in parity)
    flat["count.parity_instances"] = len(parity)
    tolinf = [i for i in stats["instances"]["list"] if i["kind"] == "infeasible-tol"]
    flat["list.tol_instances"] = ", ".join(f"`{i['id'].split('/')[1]}`" for i in tolinf)
    flat["count.tol_instances"] = len(tolinf)
    flat["table.capacity"] = capacity_table(stats)
    flat["count.universe_max"] = max(int(N) for N in stats["universes"])
    flat["list.ladder"] = ", ".join(str(x) for x in stats["instances"]["ladder_steps"])
    flat["ladder.loose"] = stats["instances"]["ladder_steps"][0]
    flat["ladder.loose_beta"] = f"{stats['instances']['ladder_steps'][0] / 100:.2f}"
    flat["count.big_other"] = (stats["sources"]["big_moves_2016"] + stats["sources"]["big_moves_2017"]
                               - len(ca["events"]))

    def rng(lo, hi, f):
        a, b = f(sm[lo]), f(sm[hi])
        return a if a == b else f"{a} to {b}"
    pct = lambda x: f"{100 * x:.0f} %"     # noqa: E731
    flat["range.share_hedged"] = rng("exhaustive_share_consistent_hedged_min", "exhaustive_share_consistent_hedged_max", pct)
    flat["range.share_population"] = rng("exhaustive_share_consistent_population_min",
                                         "exhaustive_share_consistent_population_max", pct)
    flat["range.median_ratio"] = rng("exhaustive_median_ratio_min", "exhaustive_median_ratio_max", lambda x: f"{x:.2f}")
    flat["range.noise_ratio"] = rng("exhaustive_hedged_median_over_noise_floor_min",
                                    "exhaustive_hedged_median_over_noise_floor_max", lambda x: f"{x:.1f}")
    flat["list.reuse_fox"] = "; ".join(f"{t}: {cf[t]}" for t in ("FOX", "FOXA") if t in cf)
    flat["list.reuse_ir"] = cf.get("IR", "")
    out, i = [], 0
    while True:
        j = tpl.find("{{", i)
        if j < 0:
            out.append(tpl[i:])
            break
        e = tpl.find("}}", j)
        key = tpl[j + 2:e].strip()
        fmt = None
        if "|" in key:
            key, fmt = key.split("|", 1)
        if key not in flat:
            raise KeyError(f"card_template.md: unknown placeholder {key}")
        v = flat[key]
        out.append(tpl[i:j])
        if fmt == "pct":                       # 0.795 -> "80 %"
            out.append(f"{100 * v:.0f} %")
        else:
            out.append(format(v, fmt) if fmt else str(v))
        i = e + 2
    return "".join(out)


def instances_table(instances):
    lines = ["| id | N | family | k | tol | feasible | reference optimum (min abs beta exposure) | method | "
             "books (of 3^16) | witness open | seconds |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    for inst in instances:
        r = inst["reference"]
        fam = inst["provenance"]["family"]
        w = r.get("witness")
        lines.append("| `{}` | {} | {} | {} | {} | {} | {} | {} | {} | {} | {} |".format(
            inst["id"].split("/")[1], len(inst["data"]["tickers"]), fam, inst["data"]["k"],
            [f for f in inst["data"]["factors"] if f["name"] == "beta"][0]["tol"],
            "yes" if r["feasible"] else (f"**no** ({r['status']}: tol < v*)" if r["value"] is not None
                                         else f"**no** ({r['status']}: k > parity bound {r['parity_bound']})"),
            r["value"] if r["value"] is not None else "n/a", r["method"],
            f"{r['count']:,}" if r.get("count") is not None else "", sum(1 for x in w if x) if w else "",
            f"{r['seconds']:.3f}"))
    return "\n".join(lines)


def science_table(stats):
    lines = ["| group | open | beta 2016 (in sample) | beta 2017 | SE | t | corr 2017 | random median abs beta 2017 | "
             "% random with smaller abs beta 2017 (+- SE) | vs random median |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for b in stats["science"]["reference_books"]:
        lines.append(f"| {b['group']} | {b['open']} | {b['beta_2016']:+.4f} | {b['beta_2017']:+.4f} | "
                     f"{b['beta_2017_se']:.4f} | {b['beta_2017_t']:+.2f} | {b['corr_2017']:+.3f} | "
                     f"{b['random_abs_beta_2017_median']:.4f} | {b['pct_random_with_smaller_abs_beta_2017']:.1f} "
                     f"+- {b['pct_random_with_smaller_abs_beta_2017_se']:.1f} | {b['vs_random_median']} |")
    return "\n".join(lines)


def universe_table(stats):
    lines = ["| N | sectors (count) | beta coef range |", "|---|---|---|"]
    for N, u in stats["universes"].items():
        sec = ", ".join(f"{k} {v}" for k, v in u["sectors"].items())
        lines.append(f"| {N} | {sec} | {u['beta_coef_min']} .. {u['beta_coef_max']} |")
    return "\n".join(lines)


def capacity_table(stats):
    lines = ["| N | parity bound (most open positions with dollars and every sector neutral) | most open with beta "
             "also exactly neutral (tol 0) | min abs beta exposure at the parity bound | beta binds |",
             "|---|---|---|---|---|"]
    for N, c in stats["capacity_dbs"].items():
        lines.append(f"| {N} | {c['parity_bound']} | {c['max_open_beta_tol0']} | {c['vstar_at_parity_bound']} | "
                     f"{'yes' if c['beta_binds'] else 'no'} |")
    return "\n".join(lines)


def counts_table(stats):
    lines = ["| group | in-sample hedged books (exact) | their median abs beta 2017 | noise-only median | "
             "share with abs(t) < 1.96 | population books | population median abs beta 2017 | "
             "population share with abs(t) < 1.96 | hedged / population median |",
             "|---|---|---|---|---|---|---|---|---|"]
    for b in stats["science"]["reference_books"]:
        e = b.get("exhaustive")
        if not e:
            continue
        lines.append(f"| {b['group']} (tol {b['vstar']}) | {e['books_hedged_in_sample']:,} | "
                     f"{e['abs_beta_2017_hedged']['median']:.4f} | {e['noise_floor_median_abs_beta_2017_hedged']:.4f} | "
                     f"{e['share_abs_t_2017_below_1_96_hedged']:.2f} | {e['books_population']:,} | "
                     f"{e['abs_beta_2017_population']['median']:.4f} | "
                     f"{e['share_abs_t_2017_below_1_96_population']:.2f} | "
                     f"{e['abs_beta_2017_hedged']['median'] / e['abs_beta_2017_population']['median']:.2f} |")
    return "\n".join(lines)


if __name__ == "__main__":
    main()
