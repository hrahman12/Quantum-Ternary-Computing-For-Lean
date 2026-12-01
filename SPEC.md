# Quantum LEAN: Quantum Ternary Computing for Lean (QTL), the build spec

One sentence: **fluxon physics proposes, Lean proves.** Each superconducting loop holds a trit
n ∈ {−1, 0, +1} (flux quanta). A Lean goal of the form “there is a plan whose check is true”
compiles to a ternary Blume–Emery–Griffiths (BEG) energy. A simulated fluxon chip searches for a
low-energy plan by phase slips, thermal and tunnelling. An exact checker decides the answer; the
Lean kernel decides it with `decide`. The engine is never trusted.

This file is the contract between the parts. `qflux/core.py` is its executable form and is
**owned by the lead**. Do not edit it; report problems instead.

**Repository.** `https://github.com/hrahman12/Quantum-Ternary-Computing-For-Lean`, branch `main`.
All paths below are relative to the repository root (a dataset lives at
`datasets/qtl-<domain>/`, so its URL is `<repository>/tree/main/datasets/qtl-<domain>`).
The code is MIT-licensed (`LICENSE`); each dataset keeps its sources' licences.

**Lean status.** No Lean toolchain is installed where this is built, and `lean/` does not exist
yet. Until `lake build` has run on a generated theorem, every surface (README, cards, CLI, web)
says **"not yet kernel-checked"** and never states in the present tense that the kernel checked
something. What is checked today is the exact checker (`qflux/core.py`, ported to `web/src/core.js`).

## 1. Layout and ownership

| Path | What | Owner |
|---|---|---|
| `qflux/core.py` | instance schema, exact checkers, BEG compilers (integer, exact) | lead |
| `qflux/engine.py`, `qflux/cli.py`, `qflux/lean_emit.py`, `tests/test_engine.py` | fluxon engine, CLI, Lean witness emitter | engine |
| `datasets/qtl-energy/` | real metered electricity → phase-balancing instances | energy data |
| `datasets/qtl-finance/` | real S&P 500 prices → market-neutral-book instances | finance data |
| `datasets/qtl-telecom/` | real Wi-Fi measurements (UJIIndoorLoc) → channel-plan instances | telecom data |
| `datasets/qtl-math/` | real Mathlib goal shapes → linear-combination certificate instances | math data |
| `lean/` | Lake package `QFlux`: templates, physics theorems, generated data, demos, `qflux` tactic | lean |
| `web/` | the site: front page, the working public tier (app), the guided demo | web |
| `design/` | design brief (`BRIEF.md`) and our own image and 3D assets | lead |

Python: `python3` with numpy, pandas, pyarrow and OR-Tools are installed. Node 22 is available.
Playwright and Chromium are pre-installed (`require('playwright')`). Raw downloads go in a
`raw/` folder inside the owner's directory and are git-ignored.

## 2. Trits

| Template | −1 | 0 | +1 |
|---|---|---|---|
| `noClashWithin` (telecom) | channel 1 | channel 6 | channel 11 |
| `balancedWithin` (energy) | phase A | phase B | phase C |
| `hedgedWithin` (finance) | short | flat | long |
| `lincomb` (math) | balanced-ternary digit −1 | 0 | +1 |

## 3. Instance schema `qtl.instance/v1` (one JSON file per instance)

```json
{
  "schema": "qtl.instance/v1",
  "id": "energy/bdg2-panther-24x24h",
  "template": "balancedWithin",
  "domain": "energy",
  "title": "24 real buildings, 24 hourly loads, three phases",
  "trit_meaning": {"-1": "phase A", "0": "phase B", "1": "phase C"},
  "units": {"loads": "W"},
  "data": { "...": "template-specific, below" },
  "provenance": {"dataset": "qtl-energy", "source": "BDG2", "selection": "exact rule used", "rows": "..."},
  "reference": {"method": "cp-sat", "optimal": true, "value": 1234, "witness": [0, 1, -1], "seconds": 2.1,
                "lower_bound": 1234, "notes": "..."}
}
```

`data` per template (all numbers are integers; the checker is exact):
- `noClashWithin`: `{"n": N, "edges": [[i, j, w], ...], "budget": B}`; valid iff the total weight of
  edges whose ends share a trit is ≤ B.
- `balancedWithin`: `{"loads": [[w_i,t for t in 0..T-1] for i in 0..N-1], "tol": τ}` in watts; valid iff
  for every t, max − min of the three phase loads is ≤ τ.
- `hedgedWithin`: `{"factors": [{"name", "coef": [N ints], "tol": int, "lambda": int?}], "k": int, "mu": int?}`;
  valid iff every |Σ coef·s| ≤ tol and at least k positions are open.
- `lincomb`: polynomials are lists of `[num, den, {var: exp}]`. Fields: `vars`, `field` ("Q" or "R"),
  `hyps: [{name, lhs, rhs}]`, `goal: {lhs, rhs}`, `exp`, `multipliers: [{var: exp}]`, `digits`. Trits
  encode one balanced-ternary integer per (hypothesis, multiplier), `digits` trits each, least
  significant first. Valid iff (goal.lhs − goal.rhs)^exp − Σ cⱼ·mⱼ·(hypⱼ.lhs − hypⱼ.rhs) is the zero
  polynomial. Lean closes it with `linear_combination (exp := e) Σ (c·m) * h`.

Real data rarely has a perfect (zero-tolerance) answer. Every real instance therefore states its
tolerance or budget, and `reference` records what a classical exact solver (OR-Tools CP-SAT or
exhaustive search) proved. That covers: the optimum, or the best value found plus a lower bound,
and a witness the checker accepts. Pick tolerances so that a family of instances goes from easy
(loose) to tight (at the proven optimum). Where a tolerance is infeasible, say so; never invent a
solution.

## 4. Dataset packages (“Claude Science style”)

Each `datasets/qtl-<domain>/` is a self-describing scientific dataset:
- `README.md`: a dataset card with YAML front matter. The front matter carries `pretty_name`,
  `license`, `source_datasets`, `size_categories`, `task_categories`, `tags` and `configs`. The
  sections are: Summary; Sources and licences; Collection (what was measured, by whom, when);
  Processing (every step, reproducible); Schema (every column/field, units); Instances (the table of
  instance ids, size, tolerance, reference optimum, method); Known limitations and biases; Intended
  use; Citation (BibTeX of the original sources).
- `croissant.json`: MLCommons Croissant 1.0 JSON-LD (`@context`, `@type: sc:Dataset`, `name`,
  `description`, `license`, `url`, `citeAs`, `distribution` with `cr:FileObject` sha256 and
  contentUrl, `recordSet` with `cr:Field`s and dataTypes). Hand-written; must be valid JSON-LD.
- `provenance.json`: one entry per source: url, sha256, bytes, retrieved (ISO date), licence, notes.
- `build.py`: downloads with sha256 check (into `raw/`, git-ignored). It rebuilds every processed
  table and instance deterministically and runs the reference solver. Re-running it reproduces
  the committed files byte for byte (fixed seeds, sorted keys).
- `data/`: processed tables (CSV, or Parquet if large, < 20 MB total committed).
- `instances/`: `qtl.instance/v1` files; each must pass `qflux.core.check` with its reference witness.
- `stats.json`: summary numbers the card and the web app quote, so no number is typed by hand.

## 5. Engine (`qflux/engine.py`)

It works on a BEG model (`BEG.to_json()`), with coefficients converted to float and divided by a
scale (the median absolute non-zero coefficient). It implements the deck's “engine, exactly”:
- **Phase-slip kinetics.** P(slip) = v(s) / (1 + e^{β(s)·ΔE}), where
  v(s) = [e^{−U(s)/kT} + A_q·e^{−U(s)/E_q}] / (1 + A_q).
  - U(s) = 0.15 K·s, with s rising from 0+ to 1 over the schedule;
  - kT = 15 mK (the bath), E_q = ħω_p/7.2 = 66.7 mK (ω_p/2π = 10 GHz), A_q = 30;
  - physics="thermal" sets A_q = 0.
- **Moves.** A single slip changes one trit by ±1 (−1↔0↔+1; no direct −1↔+1). An optional pair hop
  (n_i+1, n_j−1) conserves Σn and is used by balance and hedge.
- **Schedule.** β(s) is geometric. There are 32 replicas and up to 6 tries (so at most 5
  restarts); the best read-out is kept.
- **Read-out protocol.** `deck` (default): the chip is read every 31 sweeps and at the end of the
  schedule, up to 3 distinct read-outs are offered to the checker at each read point, and a try
  stops at the first accepted one. `end`: one read-out per try, at the end of its schedule. The
  benchmark reports both. Every result carries `checker_calls`.
- **Statistics.** Count every slip and how many were tunnelling events (the fraction of v
  contributed by the A_q term).
- **Chip model** (`device` options):
  - `trapped=p`: each loop is frozen at a random n with probability p;
  - `flux_noise=σ`: a static Gaussian bias plus a slow drift added to h, in units of the scale;
  - `readout=p`: each read reports a different n with probability p;
  - `reads=R`: plurality vote, ties to the smallest |n|;
  - `spares=S`: a hot self-test (always 32 replicas, whatever the run uses) flags loops that never
    slip and remaps up to S of them to spare loops.
- **API.** `solve(beg_json, *, physics, sweeps, replicas, restarts, seed, device, pair_moves,
  protocol, check=callable, trace=True)` returns the best trits, energy, sweeps, slips, the
  tunnelled fraction, the best-energy trace (downsampled to at most 500 points) and the number of
  tries. `restarts` is the maximum number of tries. With `check`, the engine tries again until the
  checker accepts or the tries run out, like “try 1, try 2 …” in the deck. The Python engine and
  the web port use the same field names with the same meaning.

Honesty: this is a stochastic model of phase-slip kinetics with a tunnelling-rate term
(Caldeira–Leggett style). It is not a simulation of quantum dynamics, and no speedup over
classical solvers is claimed. Benchmarks report the classical reference beside it.

## 6. Lean (`lean/`)

A Lake package `QFlux` on the installed Lean toolchain (`~/.elan/bin`), core Lean only for
the industry templates.
- `QFlux/Basic.lean`: Bool checkers that mirror `core.py` exactly (noClashWithin, balancedWithin,
  hedgedWithin) on `List Int` trits.
- `QFlux/Physics.lean`: the BEG energy, `potts_on_fluxons` and the per-template energy identities
  (`by decide` on trits). Also the vote theorem in `QFlux/Faults.lean`.
- **Exact signatures** (the emitter and the package must agree on these, namespace `QFlux`):
  ```lean
  def isTrit (x : Int) : Bool := x == -1 || x == 0 || x == 1
  def clashWeight (edges : List (Nat × Nat × Nat)) (c : List Int) : Nat      -- Σ w over i,j with c[i] = c[j]
  def noClashWithin (n : Nat) (edges : List (Nat × Nat × Nat)) (budget : Nat) (c : List Int) : Bool
      -- c.length == n && c.all isTrit && clashWeight edges c ≤ budget
  def balancedWithin (loads : List (List Nat)) (tol : Nat) (p : List Int) : Bool
      -- p.length == loads.length && p.all isTrit && ∀ t < T, (max − min of the 3 phase sums at t) ≤ tol
  def hedgedWithin (factors : List (List Int × Nat)) (k : Nat) (s : List Int) : Bool
      -- s.all isTrit && every (coef, tol): coef.length == s.length && |Σ coef·s| ≤ tol && k ≤ #(s ≠ 0)
  ```
  The data literals are `[(i, j, w), …]`, `[[w_t, …], …]` and `[([c, …], tol), …]`.
  A demo theorem reads `theorem <name> : ∃ c : List Int, QFlux.noClashWithin <n> <edges> <budget> c = true := ⟨[…], by decide⟩`,
  and likewise for the other templates. Big data goes in a `def` in `QFlux/Data/<domain>.lean` and is referred to by name.
- `QFlux/Data/*.lean`: generated from the instances by `qflux/lean_emit.py`.
- `Demo/*.lean`: one theorem per demo instance, `∃ plan, plan.length = N ∧ check data plan = true`,
  closed by the engine's witness and `decide`. Also a `qflux` tactic that runs the engine
  (`python3 -m qflux.cli`) through `IO.Process`, reads the witness and closes the goal with
  `decide`. The math template needs Mathlib's `linear_combination`; it is emitted as text and
  checked by `core.check_lincomb` unless Mathlib is available.

## 7. The site (`web/`): the link

A static site that runs entirely in the browser. The design contract is `design/BRIEF.md`.

**Sources and build.** Hand-written sources are in `web/src/` (`index.html`, CSS, `core.js`,
`engine.js`, `app.js` and any further modules). `python3 web/build.py` writes `web/dist/`:
- `dist/index.html`: the page with its CSS and JS inlined, in the Artifact page format (no
  `<!doctype>`, `<html>`, `<head>` or `<body>` tags of its own; `<title>` and `<style>` first);
- `dist/data/`: `catalog.json`, the dataset stats and the instances (bundled per domain, at most 60
  files in all, each under 16 MB), fetched by relative URL;
- `dist/assets/`: our images and the 3D model.
`web/core.js` is a port of the `core.py` checkers and compilers (BigInt where integers can exceed
2^53); `web/engine.js` is a Web-Worker port of `qflux/engine.py`.

**External resources.** Scripts only from cdnjs.cloudflare.com, cdn.jsdelivr.net/npm/ or
unpkg.com, pinned to an exact version; fonts only from Google Fonts. Everything else is inline or
a file beside the page. The page must still work when a CDN script fails to load.

**Front page.** Explains the product and leads into the app (see the brief).

**Public tier (the app). It must really work, with no sign-in:**
- pick a domain and one of the real instances and see the real data (map/graph, load curves,
  betas, goal), then
  1. compile, showing the Δ, h, J and K counts;
  2. run the chip live, with an energy trace, slip counter and tunnelled %;
  3. check exactly, beside the classical reference;
  4. get the Lean theorem and its witness (copy, and save as a file where the page may);
- **bring your own problem**: build an instance of any of the four templates from pasted numbers
  (an edge list; a loads table; a factor table; equations) or paste a `qtl.instance/v1` JSON; it
  is validated, compiled, run and checked like a dataset instance, and never leaves the browser;
- controls for physics (tunnelling/thermal) and the device (trapped, flux_noise, readout, spares,
  reads);
- **stated limits, enforced in code**: at most 128 loops (trits plus spares), 20,000 sweeps per
  try, 6 tries, 32 replicas. A larger problem is refused with a clear message;
- datasets: each card's sources, licences, sizes and stats, read from the dataset files, with
  links to the repository;
- tiers: Public (live), Cloud + templates and Fluxon hardware (both **not available yet**; no
  prices, no dates, no customer or partner claims). A viewer can register interest; that is the
  only thing the site stores about anyone, and it works without it.

**Guided demo.** A step-by-step tour that runs the deck's six demos on real data:
  1. telecom;
  2. energy;
  3. finance;
  4. math;
  5. a noisy chip, then with fault tolerance;
  6. tunnelling off.

Every number shown comes from a computation or a dataset file, never typed by hand. Works at
phone width (400 px, no horizontal scroll) and in light and dark themes.

## 8. Rules for every part

- Real data only for the industry datasets; every number traces to a source file and a build step.
- No invented results. If something cannot be done (a host is blocked, a solve times out), record
  it in the card or README and move on.
- Tests: `python3 -m pytest -q` from the repository root must pass. Each owner adds tests in `tests/`
  named after their part (`test_energy.py`, `test_engine.py`, ...).
