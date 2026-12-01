# Quantum Ternary Computing for Lean

This is **Quantum LEAN**: fluxon physics for Lean, any industry.

**Physics proposes. Lean proves.**

**▶ Live demo: https://claude.ai/artifact/QDqLt2MMUt8XBmX9CMWexN**

The fluxon chip pulled apart layer by layer, with the Lean that belongs to each layer. Then
telecom, energy and finance run live in the browser, beside their Lean lines.

To run the same page from this repository:

```sh
python3 web/build_demo.py
cd web/dist && python3 -m http.server 8000     # open http://127.0.0.1:8000/demo_preview.html
```

A Lean goal of the form `∃ plan, check plan = true` is compiled to a ternary
Blume–Emery–Griffiths (BEG) energy over trits (−1, 0, +1 flux quanta in rf-SQUID loops). A
simulated fluxon chip searches that energy landscape with thermal and quantum (tunnelling)
phase slips. Each answer it reads out goes to an exact checker, and then to Lean, which proves
the theorem with the witness. The chip is never trusted: a wrong answer is rejected, not
proven.

The data is real, not toy: building energy meters, S&P 500 prices, indoor Wi-Fi scans and
Mathlib's own `linear_combination` tests. Each dataset comes with classical reference optima
from OR-Tools CP-SAT.

> Simulated fluxon chip. No speedup over classical solvers is claimed.

## What's in here

| Path | What |
|---|---|
| `SPEC.md` | The build contract: templates, instance schema, dataset package format, engine, Lean signatures, web app |
| `qflux/core.py` | Shared core: exact checkers, BEG compilers and BEG energy for the four templates |
| `qflux/engine.py` | The simulated fluxon chip: phase-slip kinetics, replicas, restarts and the device model (trapped flux, flux noise, read-out error, spares, majority reads) |
| `qflux/cli.py` | `solve`, `witness`, `lean` and `compile` commands |
| `qflux/lean_emit.py` | Writes the Lean theorem for a witness |
| `qflux/bench.py` | Benchmark over every instance, both physics modes; results in `bench/` |
| `datasets/qtl-energy` | Three-phase load balancing (`balancedWithin`) from BDG2 meters and UCI ElectricityLoadDiagrams |
| `datasets/qtl-finance` | Market-neutral long/flat/short books (`hedgedWithin`) from S&P 500 daily prices |
| `datasets/qtl-telecom` | Wi-Fi channels 1/6/11 (`noClashWithin`) from the UJIIndoorLoc scans |
| `datasets/qtl-math` | `linear_combination` certificates (`lincomb`) from Mathlib's own tests |
| `web/` | The browser app (the "link") with a guided demo; see `web/README.md` |
| `web/build_demo.py`, `web/src/chip.*`, `web/src/live.*` | The stage demo page linked above: the exploded chip view and the three live demos |
| `demo/make_toy.py` | The three toy problems the stage demo runs (telecom, energy, finance), checked with `qflux.core` |
| `design/` | Design brief for the web app, plus our own render assets |
| `tests/` | pytest suite: brute-force energy and checker equivalence, datasets, engine, web parity |

Every dataset is packaged in the same way:
- a dataset card (`README.md` with YAML front matter);
- Croissant 1.0 metadata (`croissant.json`);
- `provenance.json` with sha256 hashes of every source;
- a deterministic `build.py` (`--check` rebuilds and compares byte for byte);
- `stats.json`.

## Templates

| Template | Domain | Trit meaning | Checker |
|---|---|---|---|
| `noClashWithin` | Telecom | Wi-Fi channel 1 / 6 / 11 per access point | Clash weight ≤ budget |
| `balancedWithin` | Energy | Phase A / B / C per load | Worst hourly imbalance ≤ tolerance |
| `hedgedWithin` | Finance | Short / flat / long per stock | Factor exposures within tolerance, exactly k positions |
| `lincomb` | Math | Balanced-ternary digits of each hypothesis's multiplier | The residual polynomial is identically zero |

## Quick start

```sh
pip install ortools pandas pyarrow pytest
python3 -m pytest -q                                     # full test suite

python3 -m qflux.cli solve datasets/qtl-telecom/instances/uji-b0-n60-best.json --seed 0
python3 -m qflux.cli solve datasets/qtl-telecom/instances/uji-b0-n60-best.json --physics thermal
python3 -m qflux.cli lean  datasets/qtl-telecom/instances/uji-b0-n60-best.json --witness engine

python3 -m qflux.bench                                   # writes bench/results.{json,md}

python3 web/build.py && (cd web/dist && python3 -m http.server 8000)
```

Raw downloads are not committed. Each `datasets/*/build.py` fetches its sources again into
`raw/` and checks them against the sha256 hashes in `provenance.json`.

## Status

- **Exact checkers, compilers, engine, datasets, benchmark, web app:** built and tested. The
  benchmark tables (solved, missed, proven infeasible, tunnelled share) are in
  `bench/results.md`. The engine defaults were tuned on these same datasets; the benchmark says
  which instances were held out.
- **Lean kernel check:** the theorems are generated (`qflux.cli lean`) but have not yet been run
  through the Lean kernel. Until `lake build` passes on them, treat every generated theorem as
  "not yet kernel-checked".
- **Web app look:** being restyled to the brief in `design/BRIEF.md`.

## Licence

The code is MIT-licensed (see `LICENSE`). Each dataset keeps its source's licence, as listed in
its dataset card. Mathlib-derived material is Apache-2.0; see
`datasets/qtl-math/LICENSE-mathlib.txt`.
