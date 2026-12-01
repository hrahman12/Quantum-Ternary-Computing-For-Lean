# Quantum LEAN web app ("the link")

A static page that runs entirely in the browser: pick a domain and a real instance, compile it
to a Blume–Emery–Griffiths (BEG) energy, run the simulated fluxon chip live, check the answer
exactly, and read the Lean theorem with the witness. A guided demo runs the deck's six demos on
the real data. No server code and no network calls beyond the page's own data files.

## Layout

| Path | What |
|---|---|
| `src/index.html` | page shell and all CSS (colour tokens, light/dark, phone layout) |
| `src/core.js` | exact port of `qflux/core.py`: checkers, BEG compilers, BEG energy (BigInt), Lean text |
| `src/engine.js` | the chip of SPEC §5 as a Web Worker; follows `qflux/engine.py` (constants, β end points, read-out points, pair-hop fractions, device model) |
| `src/app.js` | the app and the guided demo |
| `build.py` | assembles `dist/` (see below); deterministic |
| `make_fixtures.py` | synthetic **dev fixtures** in `fixtures/instances/` (not real data; used only for a domain without real instances, or with `build.py --fixtures`, and labelled "fixture" in the page) |
| `test/parity.mjs`, `test/e2e.mjs` | node and Chromium harnesses driven by `tests/test_web.py` |
| `screens/` | screenshots written by the end-to-end test (1280 and 400 px, light and dark). `overview-*`, `demo<k>-*` and `app-energy-*` are taken at the real demo settings (1000 sweeps per try, seed 0), so they show what the guided demo shows. `test-demo3-1280-light.png` comes from `?test=1` (200 sweeps; its outcome differs) and carries the page's own "test mode" flag; `standalone-demo1-1280-light.png` is `dist/standalone.html` opened from `file://` (also `?test=1`). |

SPEC §7 names `web/index.html`, `web/app.js`, `web/engine.js`, `web/core.js` and
`web/data/instances/*.json`. Here the hand-written sources are in `src/` and `build.py` writes
the page in `dist/`: `src/index.html` + `src/app.js` + `src/core.js` + `src/engine.js` become
`dist/index.html` (everything inlined), and the data are `dist/data/catalog.json` and
`dist/data/instances/<domain>/<name>.json`. `dist/` is generated and can be rebuilt at any time.

## Build and run

```sh
python3 web/build.py                 # -> web/dist/
cd web/dist && python3 -m http.server 8000   # open http://127.0.0.1:8000/
python3 -m pytest -q tests/test_web.py       # parity, engine, build, browser end to end
```

`dist/index.html` is one file with the CSS, core, engine and app inlined; the engine worker is
created from an inline script through a Blob URL (if a sandbox refuses workers, the engine runs
on the main thread instead). It reads its data over HTTP, so opened from `file://` it asks to be
served. `dist/standalone.html` is the same page with every data file carried inside it (a JSON
map of relative URL to file text, byte for byte, about 3 MB) and the render as a `data:` URI: it
works from `file://` and is the file to publish when the link must be a single page. To publish
the multi-file site instead, ship all of `dist/`. Data are fetched relatively: `dist/data/catalog.json`,
`dist/data/instances/<domain>/<name>.json` (copied byte for byte from
`datasets/qtl-<domain>/instances/`, with their sha256 in the catalog) and
`dist/data/stats/<domain>.json` (copied from each dataset's `stats.json`). The overview uses one
of our own renders, `design/assets/hero_cell.jpg`, copied to `dist/assets/`.

URL options: `#app`, `#telecom` / `#energy` / `#finance` / `#math`, `#demo-1` … `#demo-6`;
`?test=1` lowers the sweeps to 200 and turns off the display pacing (the page shows a "test mode"
flag in the top bar while it is on);
`?theme=light|dark` forces a theme.

## What is computed where

- Every instance is compiled and checked in the page by `core.js`; `tests/test_web.py` runs it
  under node on every instance (real and fixtures) and on random trits and compares the BEG
  coefficients, checker results and energies with `qflux/core.py` exactly.
- The chip's answer is re-checked on the main thread; its energy is recomputed exactly (BigInt).
- The reference column (value, method, proof, baselines) is read from each instance's
  `reference`; the reference witness is re-checked live.
- The engine uses a different random stream from `qflux/engine.py`, so the browser and the
  CLI give statistically similar, not identical, runs for the same seed.
- The Lean text uses the same imports as `qflux/lean_emit.py` (`import QFlux.Basic`, or
  `import Mathlib.Tactic.LinearCombination` + `import Mathlib.Data.Real.Basic` for math, which
  some goals state over ℝ); the test compares the headers for every instance. For math goals the
  statement is the one recorded in the instance's `provenance.lean_source`. Lean does not run in
  the page or in this repository's tests, so "the kernel should accept it" is inferred from the
  exact checker, not observed.
- Finance: `core.check`'s metric is worst |exposure| / max(tol, 1), which is not a pass threshold
  (a factor with tol 0 and |exposure| 1 gives metric 1 and fails). The page shows how many limits
  a book breaks and the worst one instead, and the metric only as a side note.
- "Lowest E" and the trace are float64 (the engine's normalised energy times its scale), rounded
  for display; the exact BigInt energy of an answer is in the Check card.

Honesty: the chip is a stochastic model of phase-slip kinetics with a tunnelling-rate term
(Caldeira–Leggett style). It is not a simulation of quantum dynamics, and no speedup over
classical solvers is claimed.
