#!/usr/bin/env python3
"""Synthetic DEV FIXTURES for the web app: small instances of the four templates, generated
with a fixed seed and solved by exhaustive search with qflux.core. They are NOT real data.
build.py only uses them for a domain that has no real instances yet (or with --fixtures),
and the app labels them "fixture" wherever they appear. Usage: python3 web/make_fixtures.py
"""
from __future__ import annotations

import itertools
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from qflux import core  # noqa: E402

OUT = HERE / "fixtures" / "instances"
PROV = {"dataset": "web-fixtures", "source": "synthetic dev fixture from web/make_fixtures.py (random.Random seed in 'seed'); NOT real data"}


def exhaustive(inst: dict, metric_key=lambda c: c["metric"]) -> dict:
    """Best checker metric over all 3^n trit vectors (first in lexicographic order wins)."""
    n = core.n_trits(inst)
    best = None
    for t in itertools.product((-1, 0, 1), repeat=n):
        c = core.check(inst, list(t))
        key = metric_key(c)
        if best is None or key < best[0]:
            best = (key, list(t), c)
    return {"key": best[0], "witness": best[1], "check": best[2]}


def finish(inst: dict, seed: int) -> dict:
    inst["fixture"] = True
    inst["provenance"] = dict(PROV, seed=seed)
    w = inst["reference"].get("witness")
    if w is not None:
        assert core.check(inst, w)["valid"] == inst["reference"]["feasible"]
    return inst


def base(domain, template, name, title, meaning):
    return {"schema": core.SCHEMA, "id": f"{domain}/{name}", "template": template, "domain": domain,
            "title": f"FIXTURE: {title}", "trit_meaning": meaning, "units": {}}


def telecom(seed=11):
    rng = random.Random(seed)
    n = 8
    edges = [[i, j, rng.randint(1, 5)] for i in range(n) for j in range(i + 1, n) if rng.random() < 0.55]
    out = []
    probe = base("telecom", "noClashWithin", "fixture-n8-opt", "", {"-1": "channel 1", "0": "channel 6", "1": "channel 11"})
    probe["data"] = {"n": n, "edges": edges, "budget": 10 ** 9}
    best = exhaustive(probe)
    for rung, budget in (("opt", best["key"]), ("loose", best["key"] + 4)):
        inst = base("telecom", "noClashWithin", f"fixture-n8-{rung}", f"8 synthetic access points, budget {budget}", probe["trit_meaning"])
        inst["data"] = {"n": n, "edges": edges, "budget": budget}
        inst["reference"] = {"method": "exhaustive", "feasible": True, "optimal": True, "value": best["key"], "lower_bound": best["key"], "witness": best["witness"], "status": "OPTIMAL"}
        out.append(finish(inst, seed))
    return out


def energy(seed=12):
    rng = random.Random(seed)
    loads = [[rng.randint(5_000, 90_000) for _ in range(4)] for _ in range(7)]
    meaning = {"-1": "phase A", "0": "phase B", "1": "phase C"}
    probe = base("energy", "balancedWithin", "fixture-7x4h-opt", "", meaning)
    probe["data"] = {"loads": loads, "tol": 10 ** 12}
    best = exhaustive(probe)
    out = []
    for rung, tol in (("opt", best["key"]), ("loose", 2 * best["key"])):
        inst = base("energy", "balancedWithin", f"fixture-7x4h-{rung}", f"7 synthetic loads x 4 hours, tol {tol} W", meaning)
        inst["units"] = {"loads": "W", "tol": "W"}
        inst["data"] = {"loads": loads, "tol": tol}
        inst["reference"] = {"method": "exhaustive", "feasible": True, "optimal": True, "value": best["key"], "lower_bound": best["key"], "witness": best["witness"], "status": "OPTIMAL"}
        out.append(finish(inst, seed))
    return out


def finance(seed=13):
    rng = random.Random(seed)
    n = 8
    beta = [rng.randint(40, 170) for _ in range(n)]
    meaning = {"-1": "short", "0": "flat", "1": "long"}
    out = []
    for k, tol in ((6, 5), (8, 0)):
        inst = base("finance", "hedgedWithin", f"fixture-n8-k{k}-tol{tol}", f"8 synthetic betas, dollar + beta neutral, >= {k} open, beta tol {tol}", meaning)
        inst["data"] = {"factors": [{"name": "dollars", "coef": [1] * n, "tol": 0, "lambda": 100},
                                    {"name": "beta", "coef": beta, "tol": tol, "lambda": 1}], "k": k, "mu": 100,
                        "tickers": [f"FX{i}" for i in range(n)]}
        best = exhaustive(inst, lambda c: (not c["valid"], abs(c["exposures"]["beta"]) if c["metric"] is not None else 1e18))
        feas = best["check"]["valid"]
        inst["reference"] = {"method": "exhaustive", "feasible": feas, "optimal": True, "status": "OPTIMAL" if feas else "INFEASIBLE",
                             "value": abs(best["check"]["exposures"]["beta"]) if feas else None, "lower_bound": 0}
        if feas:
            inst["reference"]["witness"] = best["witness"]
        out.append(finish(inst, seed))
    return out


def math():
    # the deck's example: x*y + 2x = 1, x = y  |-  x*y = -2y + 1, certificate h1 - 2*h2
    meaning = {"-1": "balanced-ternary digit -1", "0": "balanced-ternary digit 0", "1": "balanced-ternary digit +1"}
    inst = base("math", "lincomb", "fixture-deck-example", "x*y + 2x = 1, x = y |- x*y = -2y + 1 (the deck's example)", meaning)
    inst["data"] = {
        "vars": ["x", "y"], "field": "Q",
        "hyps": [{"name": "h1", "lhs": [[1, 1, {"x": 1, "y": 1}], [2, 1, {"x": 1}]], "rhs": [[1, 1, {}]]},
                 {"name": "h2", "lhs": [[1, 1, {"x": 1}]], "rhs": [[1, 1, {"y": 1}]]}],
        "goal": {"lhs": [[1, 1, {"x": 1, "y": 1}]], "rhs": [[-2, 1, {"y": 1}], [1, 1, {}]]},
        "exp": 1, "multipliers": [{}], "digits": 2,
    }
    best = exhaustive(inst)
    inst["reference"] = {"method": "exhaustive", "feasible": best["key"] == 0, "optimal": True, "status": "OPTIMAL",
                         "value": best["key"], "lower_bound": 0, "witness": best["witness"]}
    return [finish(inst, 0)]


def main():
    for domain, insts in (("telecom", telecom()), ("energy", energy()), ("finance", finance()), ("math", math())):
        d = OUT / domain
        d.mkdir(parents=True, exist_ok=True)
        for inst in insts:
            name = inst["id"].split("/", 1)[1]
            (d / f"{name}.json").write_text(json.dumps(inst, indent=1, sort_keys=True) + "\n")
            print(f"{domain}/{name}: reference {inst['reference'].get('value')}")


if __name__ == "__main__":
    main()
