"""Benchmark the QFlux engine on every dataset instance, beside the classical reference.

    python3 -m qflux.bench [--root DIR] [--out DIR] [--physics tunnelling,thermal]
                           [--protocols deck,end] [--seed 7] [--sweeps 1000] [--restarts 6]
                           [--jobs 4] [--datasets qtl-energy,...] [--match SUBSTRING] [--limit N]
    python3 -m qflux.bench --tune [--jobs 4] [--out DIR]     # re-run the engine's tuning sweeps

For each ``datasets/*/instances/*.json`` under ``--root`` (default: the quantum-lean directory),
each physics and each read-out protocol, the engine runs once with a fixed seed
(``engine.solve_instance``: the exact checker ``core.check`` judges the read-outs; a try stops when
it accepts). The two protocols (``engine.PROTOCOLS``, module docstring of ``qflux/engine.py``):

* ``deck`` (the engine default): 32 read points per try (every sweeps // 32 sweeps and at the end),
  up to 3 distinct read-outs offered to the checker at each. A try can stop mid-schedule, so
  "sweeps" is quantised to the read interval (31 sweeps at 1000 sweeps per try).
* ``end``: one read-out per try (the lowest-energy one at the end of the schedule); every try runs
  all its sweeps. The strictest reading of SPEC section 5.

Each row records the engine's answer (valid, check metric, exact BEG energy, sweeps, slips,
tunnelled fraction, tries, checker calls, wall time) beside the instance's ``reference`` block
(method, feasible, optimal, value) and the check metric and exact BEG energy of the reference
witness, recomputed here. Status:

* ``solved``          the reference says feasible and the engine's answer passes the check;
* ``missed``          the reference says feasible and the engine's best answer fails the check;
* ``infeasible``      the reference proves no plan exists and the engine's answer fails (as it must);
* ``CONTRADICTION``   the engine's answer passes a check the reference proved infeasible, or its
                      metric is below a proven optimum of the same metric: a bug somewhere.

Tuning disclosure. The engine's defaults (``BETA0_FACTOR``, ``BETA1_FACTOR``,
``PAIR_MOVES_DEFAULT``) were chosen from runs on instances of these same datasets, with tunnelling
physics only and seeds 0, 1, 2 (the benchmark uses seed 7). Thermal physics uses the same schedule:
it is an ablation of the A_q term, not a separately tuned thermal annealer. Each row says whether
its instance was used by a tuning sweep (``tuning_set``); the summary also reports the held-out
instances alone. ``--tune`` re-runs those sweeps on the current datasets and writes
``tuning.json`` / ``tuning.md`` with the exact instance list and each file's sha256.

Datasets that do not exist (yet) are skipped. Output: ``<out>/results.json`` (settings,
environment, instance snapshot, per-dataset summary, rows) and ``<out>/results.md`` (summary and
per-instance tables). Everything except wall-clock times is deterministic given the seed, the
settings and the instance files.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import glob
import hashlib
import json
import os
import platform
import statistics
import sys
import time
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from . import core, engine

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# templates whose check metric is exactly the reference objective (so a lower metric than a proven
# optimum would be a contradiction)
SAME_OBJECTIVE = {"noClashWithin", "balancedWithin"}
EXPECTED = ["qtl-energy", "qtl-finance", "qtl-math", "qtl-telecom"]
TUNING_SEEDS = (0, 1, 2)
# tight rungs: the instances the beta-factor sweep used (feasible ones only)
TIGHT = {"qtl-telecom": ("opt", "best"), "qtl-energy": ("opt",), "qtl-finance": ("tol0",), "qtl-math": ("mathlib",)}
# the pair-hop sweep used every feasible instance of these datasets
PAIR_SWEEP = {"qtl-finance": (0.0, 0.25, 0.5, 0.75), "qtl-energy": (0.0, 0.25, 0.5)}
BETA0_SWEEP = (0.2, 1.0, 4.0)  # with BETA1 factor 8
TELECOM_COMBOS = ((4.0, 8.0), (8.0, 8.0), (4.0, 4.0), (4.0, 20.0))  # (beta0, beta1) factors, telecom n <= 40


def discover(root: str = ROOT, datasets=None, match=None) -> list[tuple[str, str]]:
    """[(dataset name, instance path)] sorted; missing datasets are skipped."""
    out = []
    for d in sorted(glob.glob(os.path.join(root, "datasets", "*"))):
        name = os.path.basename(d)
        if datasets and name not in datasets:
            continue
        inst_dir = os.path.join(d, "instances")
        if not os.path.isdir(inst_dir):
            continue
        for p in sorted(glob.glob(os.path.join(inst_dir, "*.json"))):
            if match and match not in os.path.basename(p):
                continue
            out.append((name, p))
    return out


def _sha256(path: str) -> str:
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def snapshot(found: list[tuple[str, str]], root: str) -> dict:
    """{relative path: sha256} of the instance files used, plus one digest over all of them."""
    files = {os.path.relpath(p, root): _sha256(p) for _, p in found}
    h = hashlib.sha256("".join(f"{k} {v}\n" for k, v in sorted(files.items())).encode()).hexdigest()
    return {"files": files, "digest": h, "count": len(files)}


def rung(path: str) -> str:
    return os.path.basename(path)[:-5].rsplit("-", 1)[-1]


def tuning_set(dataset: str, path: str, inst: dict) -> list[str]:
    """Which tuning sweeps used this instance (empty list: held out from all tuning)."""
    ref = inst.get("reference") or {}
    if ref.get("feasible") is False:
        return []
    used = []
    if rung(path) in TIGHT.get(dataset, ()):
        used.append("beta")
    if dataset in PAIR_SWEEP:
        used.append("pair")
    return used


def _metric(x):
    if isinstance(x, float):
        return round(x, 6)
    return x


def run_one(job: tuple) -> dict:
    dataset, path, physics, protocol, seed, sweeps, restarts, root = job
    inst = core.load(path)
    ref = inst.get("reference", {}) or {}
    beg = core.compile_beg(inst)
    t0 = time.perf_counter()
    res = engine.solve_instance(inst, physics=physics, seed=seed, sweeps=sweeps, restarts=restarts,
                                protocol=protocol, trace=False)
    secs = time.perf_counter() - t0
    chk = res["check"]
    ref_metric = ref_energy = None
    if ref.get("witness") is not None:
        rc = core.check(inst, ref["witness"])
        ref_metric = _metric(rc.get("metric"))
        ref_energy = beg.energy(ref["witness"])
    feasible = ref.get("feasible")
    valid = bool(chk["valid"])
    status = "solved" if valid else "missed"
    if feasible is False:
        status = "CONTRADICTION" if valid else "infeasible"
    elif (inst["template"] in SAME_OBJECTIVE and ref.get("optimal") and ref.get("value") is not None
          and chk.get("metric") is not None and chk["metric"] < ref["value"]):
        status = "CONTRADICTION"
    return {
        "dataset": dataset,
        "file": os.path.relpath(path, root),
        "id": inst.get("id"),
        "template": inst["template"],
        "n": core.n_trits(inst),
        "physics": physics,
        "protocol": protocol,
        "seed": seed,
        "status": status,
        "valid": valid,
        "metric": _metric(chk.get("metric")),
        "energy": res["energy"],
        "trits": res["trits"],
        "sweeps": res["sweeps"],
        "slips": res["slips"],
        "tries": res["tries_run"],
        "restarts": res["restarts"],
        "checker_calls": res["checker_calls"],
        "pair_moves": res["pair_moves"],
        "tunnelled_fraction": round(res["tunnelled_fraction"], 6),
        "seconds": round(secs, 3),
        "tuning_set": tuning_set(dataset, path, inst),
        "ref_method": ref.get("method"),
        "ref_feasible": feasible,
        "ref_optimal": ref.get("optimal"),
        "ref_value": ref.get("value"),
        "ref_seconds": ref.get("seconds"),
        "ref_metric": ref_metric,
        "ref_energy": ref_energy,
    }


def summarise(rows: list[dict]) -> list[dict]:
    out = []
    order = {p: k for k, p in enumerate(engine.PROTOCOLS)}
    keys = sorted({(r["dataset"], r["physics"], r["protocol"]) for r in rows},
                  key=lambda k: (k[0], k[1] != "tunnelling", order.get(k[2], 99), k[2]))
    for ds, ph, pr in keys:
        rs = [r for r in rows if (r["dataset"], r["physics"], r["protocol"]) == (ds, ph, pr)]
        feas = [r for r in rs if r["ref_feasible"] is not False]
        solved = [r for r in feas if r["valid"]]
        held = [r for r in feas if not r["tuning_set"]]
        infe = [r for r in rs if r["ref_feasible"] is False]
        ref_match = [r for r in solved if r["ref_metric"] is not None and r["metric"] is not None
                     and r["metric"] <= r["ref_metric"]]
        out.append({
            "dataset": ds,
            "physics": ph,
            "protocol": pr,
            "instances": len(rs),
            "feasible": len(feas),
            "solved": len(solved),
            "missed": len(feas) - len(solved),
            "held_out_feasible": len(held),
            "held_out_solved": sum(1 for r in held if r["valid"]),
            "infeasible_instances": len(infe),
            "infeasible_correctly_unsolved": sum(1 for r in infe if not r["valid"]),
            "contradictions": sum(1 for r in rs if r["status"] == "CONTRADICTION"),
            "metric_at_or_below_reference_witness": len(ref_match),
            "median_sweeps_solved": statistics.median([r["sweeps"] for r in solved]) if solved else None,
            "median_checker_calls": statistics.median([r["checker_calls"] for r in rs]) if rs else None,
            "checker_calls": sum(r["checker_calls"] for r in rs),
            "slips": sum(r["slips"] for r in rs),
            "mean_tunnelled_fraction": round(statistics.mean([r["tunnelled_fraction"] for r in rs]), 4) if rs else None,
            "seconds": round(sum(r["seconds"] for r in rs), 2),
        })
    return out


def _protocol_text(settings: dict) -> str:
    sw = settings["sweeps"]
    parts = []
    for p in settings["protocols"]:
        rp, c = engine.PROTOCOLS[p]["read_points"], engine.PROTOCOLS[p]["candidates"]
        every = max(1, sw // rp)
        if rp == 1:
            parts.append(f"`{p}`: the checker sees {c} read-out per try, at the end of its {sw:,}-sweep schedule")
        else:
            npts = sum(1 for k in range(sw) if (k + 1) % every == 0 or k == sw - 1)
            parts.append(f"`{p}`: read-out every {every:,} sweeps and at sweep {sw:,} ({npts} read points per try), "
                         f"up to {c} distinct read-outs checked at each, and a try stops at the first accepted one, "
                         f"so its sweep counts are multiples of {every:,} (or {sw:,}) per try")
    return "; ".join(parts)


def _md(settings: dict, summary: list[dict], rows: list[dict]) -> str:
    main = settings["protocols"][0]
    L = ["# QFlux engine benchmark", "",
         f"Generated by `python3 -m qflux.bench` on {settings['date']} "
         f"(seed {settings['seed']}, {settings['sweeps']:,} sweeps per try, up to {settings['restarts']} tries, "
         f"{settings['replicas']} replicas, ideal chip, pair-hop fraction per template "
         f"{', '.join(f'{k} {v:g}' for k, v in settings['pair_moves'].items())}; "
         f"{settings['snapshot']['count']} instance files, sha256 digest `{settings['snapshot']['digest'][:16]}…` "
         "in results.json). Every answer was checked exactly by `qflux.core.check`; "
         "the reference columns come from each instance's `reference` block (classical exact solvers).",
         "This is a stochastic model of phase-slip kinetics; no speedup over the classical solvers is claimed.", "",
         f"**Read-out protocols.** {_protocol_text(settings)}. \"checker calls\" counts the distinct read-outs "
         "the exact checker judged. Under `deck`, \"median sweeps (solved)\" is quantised to the read interval: "
         "an instance solved at the first read point reports one interval.", "",
         "**Tuning disclosure.** " + settings["tuning_disclosure"] + " \"held-out\" counts only the feasible "
         "instances no tuning sweep used.", "",
         "## Summary", "",
         "| dataset | physics | protocol | instances | feasible | solved | missed | held-out solved | proven infeasible (engine unsolved) | contradictions | median sweeps (solved) | median checker calls | tunnelled | engine s |",
         "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for s in summary:
        ms = "–" if s["median_sweeps_solved"] is None else f"{s['median_sweeps_solved']:,.0f}"
        mc = "–" if s["median_checker_calls"] is None else f"{s['median_checker_calls']:,.0f}"
        ho = f"{s['held_out_solved']}/{s['held_out_feasible']}" if s["held_out_feasible"] else "–"
        L.append(f"| {s['dataset']} | {s['physics']} | {s['protocol']} | {s['instances']} | {s['feasible']} | {s['solved']} | "
                 f"{s['missed']} | {ho} | {s['infeasible_instances']} ({s['infeasible_correctly_unsolved']}) | "
                 f"{s['contradictions']} | {ms} | {mc} | {100 * (s['mean_tunnelled_fraction'] or 0):.1f}% | {s['seconds']:.1f} |")
    others = [p for p in settings["protocols"] if p != main]
    other_status = {(r["id"], r["physics"], r["protocol"]): r["status"] for r in rows if r["protocol"] in others}
    L += ["", f"## Instances (protocol `{main}`" + (f"; status under {', '.join(f'`{p}`' for p in others)} beside it)" if others else ")"), "",
          "| instance | n | physics | status | " + "".join(f"status `{p}` | " for p in others)
          + "engine metric | reference witness metric | reference (method, value, optimal) | tuning | tries | sweeps | checker calls | slips | s |",
          "|---|---:|---|---|" + "---|" * len(others) + "---:|---:|---|---|---:|---:|---:|---:|---:|"]
    for r in rows:
        if r["protocol"] != main:
            continue
        ref = f"{r['ref_method']}, {r['ref_value']}, {'proven' if r['ref_optimal'] else 'best known'}"
        if r["ref_feasible"] is False:
            ref += ", infeasible"
        extra = "".join(f"{other_status.get((r['id'], r['physics'], p), '–')} | " for p in others)
        tun = ", ".join(r["tuning_set"]) or "held out"
        L.append(f"| {r['id']} | {r['n']} | {r['physics']} | {r['status']} | {extra}{r['metric']} | {r['ref_metric']} | {ref} | "
                 f"{tun} | {r['tries']} | {r['sweeps']:,} | {r['checker_calls']:,} | {r['slips']:,} | {r['seconds']:.2f} |")
    return "\n".join(L) + "\n"


TUNING_DISCLOSURE = ("The engine defaults (beta0/beta1 factors and pair-hop fractions, `qflux/engine.py`) were tuned on "
                     "instances of these same datasets with tunnelling physics only and seeds 0, 1, 2; this benchmark "
                     "uses seed {seed}. Thermal physics uses the same schedule: it is an ablation of the A_q term, not "
                     "a separately tuned thermal annealer. `python3 -m qflux.bench --tune` re-runs the tuning sweeps.")


def _env() -> dict:
    return {"python": platform.python_version(), "numpy": np.__version__, "platform": platform.platform()}


def _pool_map(fn, jobs_list, jobs: int, on_row=None):
    rows = []
    if jobs > 1 and len(jobs_list) > 1:
        with ProcessPoolExecutor(max_workers=jobs) as ex:
            for r in ex.map(fn, jobs_list, chunksize=1):
                rows.append(r)
                if on_row:
                    on_row(r)
    else:
        for j in jobs_list:
            r = fn(j)
            rows.append(r)
            if on_row:
                on_row(r)
    return rows


def run(root: str = ROOT, out_dir: str = None, physics=("tunnelling", "thermal"), seed: int = 7,
        sweeps: int = engine.DEFAULTS["sweeps"], restarts: int = engine.DEFAULTS["restarts"], jobs: int = 1,
        datasets=None, match=None, limit=None, quiet: bool = False, protocols=("deck", "end")) -> dict:
    out_dir = out_dir or os.path.join(root, "bench")
    protocols = tuple(protocols)
    for p in protocols:
        if p not in engine.PROTOCOLS:
            raise ValueError(f"unknown protocol {p!r}; known: {sorted(engine.PROTOCOLS)}")
    found = discover(root, datasets, match)
    if limit:
        found = found[:limit]
    present = sorted({d for d, _ in found})
    skipped = [d for d in EXPECTED if d not in present and (not datasets or d in datasets)]
    job_list = [(d, p, ph, pr, seed, sweeps, restarts, root) for pr in protocols for d, p in found for ph in physics]
    t0 = time.perf_counter()

    def show(r):
        if not quiet:
            print(f"{r['id']:<44} {r['physics']:<10} {r['protocol']:<4} {r['status']:<13} metric {r['metric']} "
                  f"(ref {r['ref_metric']}) {r['seconds']:.2f}s", flush=True)

    rows = _pool_map(run_one, job_list, jobs, show)
    settings = {
        "seed": seed, "sweeps": sweeps, "restarts": restarts, "replicas": engine.DEFAULTS["replicas"],
        "physics": list(physics), "protocols": list(protocols),
        "protocol_definitions": {p: dict(engine.PROTOCOLS[p], check_every=max(1, sweeps // engine.PROTOCOLS[p]["read_points"]))
                                 for p in protocols},
        "device": "ideal", "jobs": jobs,
        "pair_moves": dict(engine.PAIR_MOVES_DEFAULT),
        "beta_factors": {"beta0": engine.BETA0_FACTOR, "beta1": engine.BETA1_FACTOR},
        "tuning_disclosure": TUNING_DISCLOSURE.format(seed=seed),
        "tuning_seeds": list(TUNING_SEEDS),
        "date": _dt.date.today().isoformat(),
        "datasets_present": present, "datasets_skipped": skipped,
        "snapshot": snapshot(found, root),
        "constants": {"U_K_per_s": engine.U_SLOPE_K, "kT_K": engine.KT_K, "E_q_K": engine.E_Q_K, "A_q": engine.A_Q_DEFAULT},
        "environment": _env(),
        "wall_seconds": round(time.perf_counter() - t0, 1),
    }
    summary = summarise(rows)
    result = {"schema": "qtl.bench/v2", "settings": settings, "summary": summary, "rows": rows}
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "results.json"), "w") as f:
        json.dump(result, f, indent=1, sort_keys=True)
        f.write("\n")
    with open(os.path.join(out_dir, "results.md"), "w") as f:
        f.write(_md(settings, summary, rows))
    if not quiet:
        if skipped:
            print(f"skipped (no instances yet): {', '.join(skipped)}")
        for s in summary:
            print(f"{s['dataset']:<12} {s['physics']:<10} {s['protocol']:<4} solved {s['solved']}/{s['feasible']} feasible · "
                  f"{s['infeasible_correctly_unsolved']}/{s['infeasible_instances']} infeasible unsolved · "
                  f"{s['contradictions']} contradictions · {s['checker_calls']:,} checker calls")
        print(f"wrote {os.path.join(out_dir, 'results.json')} and results.md")
    return result


# --------------------------------------------------------------------------- tuning sweeps (--tune)
def tuning_jobs(found: list[tuple[str, str]]) -> tuple[list[tuple], dict]:
    """The recorded tuning sweeps as job tuples (path, seed, beta0 factor, beta1 factor, pair or None)
    and, per sweep, which jobs and instances belong to it."""
    sweeps = {"beta0": {}, "telecom_combos": {}, "pair": {}}
    insts = {}
    for d, p in found:
        inst = core.load(p)
        if (inst.get("reference") or {}).get("feasible") is False:
            continue
        insts[p] = (d, inst)
    for p, (d, inst) in insts.items():
        if rung(p) in TIGHT.get(d, ()):
            for f0 in BETA0_SWEEP:
                sweeps["beta0"].setdefault(f"{f0:g}/8", []).extend((p, s, f0, 8.0, None) for s in TUNING_SEEDS)
            if d == "qtl-telecom" and core.n_trits(inst) <= 40:
                for f0, f1 in TELECOM_COMBOS:
                    sweeps["telecom_combos"].setdefault(f"{f0:g}/{f1:g}", []).extend((p, s, f0, f1, None) for s in TUNING_SEEDS)
        if d in PAIR_SWEEP:
            for frac in PAIR_SWEEP[d]:
                sweeps["pair"].setdefault(f"{d} {frac:g}", []).extend((p, s, engine.BETA0_FACTOR, engine.BETA1_FACTOR, frac)
                                                                      for s in TUNING_SEEDS)
    unique = sorted({j for sw in sweeps.values() for js in sw.values() for j in js},
                    key=lambda j: (j[0], j[1], j[2], j[3], -1 if j[4] is None else j[4]))
    return unique, sweeps


def tune_one(job: tuple) -> dict:
    path, seed, f0, f1, pair = job
    inst = core.load(path)
    old = engine.BETA0_FACTOR, engine.BETA1_FACTOR
    engine.BETA0_FACTOR, engine.BETA1_FACTOR = f0, f1  # read by engine.default_betas at call time
    try:
        t0 = time.perf_counter()
        r = engine.solve_instance(inst, physics="tunnelling", seed=seed, pair_moves=pair, trace=False)
    finally:
        engine.BETA0_FACTOR, engine.BETA1_FACTOR = old
    return {"job": list(job), "valid": bool(r["check"]["valid"]), "sweeps": r["sweeps"],
            "checker_calls": r["checker_calls"], "seconds": round(time.perf_counter() - t0, 3)}


def tune(root: str = ROOT, out_dir: str = None, jobs: int = 1, quiet: bool = False) -> dict:
    """Re-run the tuning sweeps recorded in the engine docstrings on the current datasets."""
    out_dir = out_dir or os.path.join(root, "bench")
    found = discover(root)
    unique, sweeps = tuning_jobs(found)
    t0 = time.perf_counter()
    done = [0]

    def show(r):
        done[0] += 1
        if not quiet and done[0] % 50 == 0:
            print(f"{done[0]}/{len(unique)} runs, {time.perf_counter() - t0:.0f}s", flush=True)

    res = _pool_map(tune_one, unique, jobs, show)
    by_job = {tuple(r["job"]): r for r in res}
    table = {}
    for name, sw in sweeps.items():
        table[name] = {}
        for key, js in sw.items():
            rs = [by_job[j] for j in js]
            table[name][key] = {"runs": len(rs), "solved": sum(r["valid"] for r in rs),
                                "sweeps": sum(r["sweeps"] for r in rs),
                                "instances": sorted({os.path.relpath(j[0], root) for j in js})}
    used = sorted({j[0] for j in unique})
    result = {
        "schema": "qtl.tuning/v1",
        "settings": {"physics": "tunnelling", "seeds": list(TUNING_SEEDS), "sweeps": engine.DEFAULTS["sweeps"],
                     "max_tries": engine.DEFAULTS["restarts"], "protocol": "deck", "success": "core.check accepts",
                     "selection": {"beta0 and telecom_combos": "feasible instances of the tight rungs "
                                   + "; ".join(f"{d}: {', '.join('*-' + x for x in v)}" for d, v in TIGHT.items())
                                   + " (telecom_combos: n <= 40)",
                                   "pair": "every feasible instance of " + ", ".join(PAIR_SWEEP)},
                     "date": _dt.date.today().isoformat(), "environment": _env(),
                     "wall_seconds": round(time.perf_counter() - t0, 1)},
        "snapshot": snapshot([(None, p) for p in used], root),
        "sweeps": table,
        "runs": res,
    }
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "tuning.json"), "w") as f:
        json.dump(result, f, indent=1, sort_keys=True)
        f.write("\n")
    L = ["# QFlux engine tuning sweeps", "",
         f"Generated by `python3 -m qflux.bench --tune` on {result['settings']['date']}: tunnelling physics, seeds "
         f"{', '.join(map(str, TUNING_SEEDS))}, {engine.DEFAULTS['sweeps']:,} sweeps x up to {engine.DEFAULTS['restarts']} tries, "
         f"deck read-out protocol; success = `core.check` accepts. {len(used)} instance files "
         f"(sha256 digest `{result['snapshot']['digest'][:16]}…`, list in tuning.json).", ""]
    for name, rows in table.items():
        L += [f"## {name}", "", "| setting | solved / runs | total sweeps | instances |", "|---|---:|---:|---:|"]
        for key, v in rows.items():
            L.append(f"| {key} | {v['solved']} / {v['runs']} | {v['sweeps']:,} | {len(v['instances'])} |")
        L.append("")
    with open(os.path.join(out_dir, "tuning.md"), "w") as f:
        f.write("\n".join(L))
    if not quiet:
        print("\n".join(L))
    return result


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m qflux.bench", description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", default=ROOT)
    ap.add_argument("--out", default=None, help="output directory (default <root>/bench)")
    ap.add_argument("--physics", default="tunnelling,thermal")
    ap.add_argument("--protocols", default="deck,end", help="read-out protocols, the first is the main table")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--sweeps", type=int, default=engine.DEFAULTS["sweeps"])
    ap.add_argument("--restarts", type=int, default=engine.DEFAULTS["restarts"], help="maximum tries")
    ap.add_argument("--jobs", type=int, default=1)
    ap.add_argument("--datasets", default=None, help="comma-separated, e.g. qtl-energy,qtl-math")
    ap.add_argument("--match", default=None, help="only instance files whose name contains this")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--tune", action="store_true", help="re-run the engine's tuning sweeps instead")
    a = ap.parse_args(argv)
    if a.tune:
        tune(root=a.root, out_dir=a.out, jobs=a.jobs, quiet=a.quiet)
        return 0
    res = run(root=a.root, out_dir=a.out, physics=tuple(a.physics.split(",")), seed=a.seed, sweeps=a.sweeps,
              restarts=a.restarts, jobs=a.jobs, datasets=a.datasets.split(",") if a.datasets else None,
              match=a.match, limit=a.limit, quiet=a.quiet, protocols=tuple(a.protocols.split(",")))
    return 1 if any(s["contradictions"] for s in res["summary"]) else 0


if __name__ == "__main__":
    sys.exit(main())
