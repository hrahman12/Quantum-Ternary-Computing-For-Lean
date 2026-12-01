"""Toy problems for the stage demo, in the shapes the pitch deck states (slides 18-20):

  telecom  30 access points, overlap under 12 m, 62 overlaps, channels 1 / 6 / 11
  energy   24 apartments, 650 to 3,150 W, 15,600 W on every phase
  finance  16 stocks, factors [dollars, betas], at least 12 open, exposures [0, 0]

These are TOY data, like the deck's own (its files gen/problems.py and QFlux/Data.lean are not in
this repository), generated here from fixed seeds. Every instance is checked with qflux.core, and
the finance count of exact books is an exhaustive count over all 3^16 books.

    python3 demo/make_toy.py        # writes web/src/toy.json
"""
import itertools
import json
import math
import os
import random
import sys

import numpy as np

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, ROOT)
from qflux import core  # noqa: E402


def three_colouring(n, edges):
    adj = [[] for _ in range(n)]
    for i, j in edges:
        adj[i].append(j)
        adj[j].append(i)
    order = sorted(range(n), key=lambda v: -len(adj[v]))
    col = [None] * n

    def go(k):
        if k == n:
            return True
        v = order[k]
        for c in (-1, 0, 1):
            if all(col[u] != c for u in adj[v]):
                col[v] = c
                if go(k + 1):
                    return True
                col[v] = None
        return False

    return col if go(0) else None


def telecom():
    W, H, R, N, WANT = 64.0, 40.0, 12.0, 30, 62
    for seed in range(1, 200000):
        rng = random.Random(seed)
        pts = []
        while len(pts) < N:
            p = (round(rng.uniform(3, W - 3), 1), round(rng.uniform(3, H - 3), 1))
            if all(math.dist(p, q) >= 5.0 for q in pts):
                pts.append(p)
        edges = [(i, j) for i in range(N) for j in range(i + 1, N) if math.dist(pts[i], pts[j]) < R]
        if len(edges) != WANT:
            continue
        deg = [0] * N
        for i, j in edges:
            deg[i] += 1
            deg[j] += 1
        if min(deg) < 1:
            continue
        tri = sum(1 for a, b, c in itertools.combinations(range(N), 3)
                  if (a, b) in edges and (a, c) in edges and (b, c) in edges)
        if tri < 8:  # frustrated enough to be a real search
            continue
        sol = three_colouring(N, edges)
        if sol is None:
            continue
        inst = {"schema": core.SCHEMA, "id": "toy-telecom", "template": "noClashWithin",
                "data": {"n": N, "edges": [[i, j, 1] for i, j in edges], "budget": 0},
                "view": {"points": pts, "floor": [W, H], "overlap_m": R},
                "toy": {"seed": seed, "recipe": "30 access points placed at random on a 64 m x 40 m floor, at least 5 m apart; two overlap when closer than 12 m", "triangles": tri}}
        assert core.check(inst, sol)["valid"]
        return inst
    raise SystemExit("no telecom layout found")


def energy():
    rng = random.Random(7)
    target, per = 15600, 8
    while True:
        groups = []
        for _ in range(3):
            g = [rng.randrange(650, 3151, 50) for _ in range(per - 1)]
            last = target - sum(g)
            if not (650 <= last <= 3150):
                break
            g.append(last)
            groups.append(g)
        if len(groups) == 3:
            loads = [w for g in groups for w in g]
            if min(loads) == 650 and max(loads) == 3150 and len(set(loads)) >= 18:
                break
    order = list(range(24))
    rng.shuffle(order)
    phase = [None] * 24
    out = [None] * 24
    for pos, src in enumerate(order):
        out[pos] = loads[src]
        phase[pos] = src // per - 1
    inst = {"schema": core.SCHEMA, "id": "toy-energy", "template": "balancedWithin",
            "data": {"loads": [[w] for w in out], "tol": 0},
            "view": {"per_phase_w": target, "total_w": sum(out), "min_w": min(out), "max_w": max(out)},
            "toy": {"seed": 7, "recipe": "24 apartment loads in steps of 50 W between 650 W and 3,150 W, drawn so that three equal phases of 15,600 W exist"}}
    assert sum(out) == 3 * target and core.check(inst, phase)["valid"]
    return inst


def finance():
    rng = random.Random(11)
    N, K = 16, 12
    while True:
        betas = [rng.randrange(55, 176) for _ in range(N)]  # beta x 100
        if len(set(betas)) < N:
            continue
        # exhaustive count of books with dollars = 0, beta = 0 and at least K open
        count, best = 0, None
        b = np.array(betas, dtype=np.int64)
        pw = 3 ** np.arange(N, dtype=np.int64)
        total = 3 ** N
        for start in range(0, total, 1 << 22):
            idx = np.arange(start, min(total, start + (1 << 22)), dtype=np.int64)
            s = (idx[:, None] // pw[None, :]) % 3 - 1
            ok = (s.sum(1) == 0) & ((s * b).sum(1) == 0) & ((s != 0).sum(1) >= K)
            c = int(ok.sum())
            if c and best is None:
                best = s[np.argmax(ok)].tolist()
            count += c
        if 2000 <= count <= 12000:
            break
    tick = ["STK%02d" % (i + 1) for i in range(N)]
    inst = {"schema": core.SCHEMA, "id": "toy-finance", "template": "hedgedWithin",
            "data": {"factors": [{"name": "dollars", "coef": [1] * N, "tol": 0}, {"name": "betas", "coef": betas, "tol": 0}], "k": K},
            "view": {"names": tick, "beta_scale": 100, "exact_books": count, "all_books": 3 ** N},
            "toy": {"seed": 11, "recipe": "16 betas between 0.55 and 1.75, in hundredths; the count of exact books is exhaustive over 3^16"}}
    assert core.check(inst, best)["valid"]
    return inst


def main():
    out = {"telecom": telecom(), "energy": energy(), "finance": finance()}
    for k, inst in out.items():
        beg = core.compile_beg(inst)
        inst["toy"]["trits"] = core.n_trits(inst)
    p = os.path.join(ROOT, "web", "src", "toy.json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
        f.write("\n")
    print("telecom: n", out["telecom"]["data"]["n"], "overlaps", len(out["telecom"]["data"]["edges"]), "seed", out["telecom"]["toy"]["seed"], "triangles", out["telecom"]["toy"]["triangles"])
    print("energy: loads", len(out["energy"]["data"]["loads"]), out["energy"]["view"])
    print("finance: exact books", out["finance"]["view"]["exact_books"], "of", 3 ** 16, "betas", out["finance"]["data"]["factors"][1]["coef"])


if __name__ == "__main__":
    main()
