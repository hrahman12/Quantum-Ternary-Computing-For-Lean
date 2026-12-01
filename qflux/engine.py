"""QFlux engine: a stochastic phase-slip model of a ternary fluxon chip (SPEC.md section 5).

Each loop i holds a trit n_i in {-1, 0, +1} (flux quanta). The chip minimises a
Blume-Emery-Griffiths energy given as ``BEG.to_json()`` (see ``qflux/core.py``):

    E(n) = c0 + sum_i delta_i n_i^2 + sum_i h_i n_i + sum_{i<j} J_ij n_i n_j + sum_{i<j} K_ij n_i^2 n_j^2

What is modelled (and only this; it is not a simulation of quantum dynamics, and no speedup over
classical solvers is claimed):

* **Scale.** The integer coefficients are converted to float and divided by ``scale``, the median
  absolute value of the non-zero coefficients in delta, h, J and K (c0 is excluded because it
  never changes an energy difference). All dynamics use these scaled energies; the energy that
  is returned is recomputed exactly, as a Python int, with ``core.BEG.energy``.
* **Phase-slip kinetics.** A move with energy change dE (scaled units) happens with probability

      P(slip) = v(s) / (1 + exp(beta(s) * dE))
      v(s)    = [exp(-U(s)/kT) + A_q exp(-U(s)/E_q)] / (1 + A_q)

  with U(s) = 0.15 K * s, kT = 15 mK, E_q = hbar*omega_p / 7.2 where omega_p / 2pi = 10 GHz (computed
  below from the SI-exact h and k_B: 66.7 mK), A_q = 30. ``physics="thermal"`` sets A_q = 0.
  The anneal parameter s = (k+1)/sweeps runs from 0+ to 1 over the schedule, and beta(s) is
  geometric: beta(s) = beta0^(1-s) * beta1^s, with end points set from the instance by
  ``default_betas`` (or given as ``beta=(beta0, beta1)``).
* **Moves.** A single slip changes one trit by +-1 (direction chosen uniformly; -1 <-> 0 <-> +1, a
  slip that would leave {-1,0,+1} is blocked, so the proposal is symmetric). A pair hop
  (n_i + sigma, n_j - sigma), sigma = +-1, conserves sum(n); ``pair_moves`` is the fraction of move
  attempts that are pair hops (1.0 = pair hops only). A pair hop is counted as 2 slips (one in each
  loop). Each move is O(1) thanks to incremental local fields f_i = sum_j J_ij n_j and
  g_i = sum_j K_ij n_j^2 (recomputed from scratch at the end of every sweep, so float error
  cannot accumulate).
* **Statistics.** Every accepted slip is counted. The tunnelled fraction of a sweep is the share of
  v(s) contributed by the A_q term, q(s) = A_q e^{-U/E_q} / (e^{-U/kT} + A_q e^{-U/E_q}); the number
  of tunnelling events is the sum over sweeps of slips * q(s) (an expectation, so it is
  deterministic), and ``tunnelled_fraction`` = tunnelling events / slips.
* **Replicas, tries, read-out protocol.** 32 replicas anneal in parallel (vectorised). The
  ``restarts`` argument is the maximum number of tries ("try 1, try 2, ...", the deck's try 1 ... 6),
  so ``restarts=6`` allows the first try plus at most 5 restarts. Within a try the chip is read out
  at ``read_points`` evenly spaced points: every ``check_every = max(1, sweeps // read_points)``
  sweeps and at the end of the schedule (a read does not disturb the state in this model). At each
  read point every replica is read (with the read-out model below) and the ``candidates`` distinct
  read-outs with the lowest energy are offered to ``check``. A try ends as soon as ``check`` accepts
  (or the exact energy reaches ``target_energy``); otherwise the engine restarts until ``restarts``
  tries have run. The best read-out is kept: the first one the checker accepted, else the one with
  the lowest exact energy.

  Two protocols, both reported by ``qflux/bench.py``:

  - **deck** (the default, ``read_points=32, candidates=3``): reads during the anneal, so a try can
    end before its last sweep, as in the deck's "try 1 · 846 sweeps". With 1000 sweeps the read
    points are sweeps 31, 62, ..., 992 and 1000 (33 points), so a reported sweep count is a multiple
    of 31 (or 1000) per try: the "sweeps to solution" figures are quantised to the read interval.
    Up to ``candidates * (read_points + 1)`` read-outs per try are checked.
  - **end** (``read_points=1, candidates=1``): ``check`` sees exactly one read-out per try, the
    lowest-energy one at the end of the schedule; every try runs all its sweeps. This is the
    strictest reading of SPEC section 5 ("restarts until the checker accepts").

  The result reports ``checker_calls``: how many times ``check`` was called (distinct read-outs;
  a read-out already judged is not judged again), in total and per try.
* **Chip model** (``device``; a dict or a string like ``"trapped=0.1 flux_noise=0.3 readout=0.1
  spares=4 reads=5"``). The chip has N logical loops + S spare physical loops, and one set of
  defects drawn from the seed (the same chip for every replica and every try):

  - ``trapped=p``: each physical loop is frozen, with probability p, at a random n (trapped flux).
  - ``flux_noise=sigma``: a static Gaussian bias sigma*N(0,1) per loop plus a slow random-walk drift
    (per-sweep step 0.01*sigma, i.e. about 0.3*sigma after 1000 sweeps) added to h, in units of the
    scale. It changes the dynamics only; returned energies are noise-free and exact.
  - ``readout=p``: each read reports one of the two other values (uniformly) with probability p.
  - ``reads=R``: each loop is read R times; plurality vote; ties go to the smallest |n|, then the
    smallest n (so a 0 wins any tie it is part of, and a -1/+1 tie gives -1).
  - ``spares=S``: a hot self-test (couplers off, beta = 0, v = 1, so P(slip) = 1/2; 8 sweeps x 32
    self-test replicas, whatever the run's ``replicas``) counts slips per physical loop and flags
    loops that never slip. A free loop slips with probability >= 1/4 per attempt, so a healthy
    loop is flagged with probability <= (3/4)^256 ~ 1e-32. Up to S flagged logical loops are
    remapped, in index order, to spare loops that passed the test. ``reads`` and ``spares`` must
    be integers (``reads=2.7`` is an error, not 2).

API: ``solve(beg_json, physics=..., sweeps=..., replicas=..., restarts=..., seed=..., device=...,
pair_moves=..., check=callable, trace=True)`` -> dict (see ``solve``). Deterministic given ``seed``:
every random number comes from numpy Generators spawned from ``SeedSequence(seed)``.
"""
from __future__ import annotations

import math
import time
from typing import Callable, Optional, Sequence

import numpy as np

from . import core

# --------------------------------------------------------------------------- physical constants
H_PLANCK = 6.62607015e-34  # J s (SI, exact)
K_BOLTZMANN = 1.380649e-23  # J / K (SI, exact)
U_SLOPE_K = 0.15  # U(s) = 0.15 K * s  (barrier that grows over the anneal)
KT_K = 0.015  # bath temperature, 15 mK
F_PLASMA_HZ = 10e9  # omega_p / 2 pi = 10 GHz
E_Q_K = H_PLANCK * F_PLASMA_HZ / (7.2 * K_BOLTZMANN)  # hbar omega_p / 7.2 = h f_p / 7.2, in kelvin (66.7 mK)
A_Q_DEFAULT = 30.0

PHYSICS = ("tunnelling", "thermal")

DEFAULTS = {
    "sweeps": 1000,
    "replicas": 32,
    "restarts": 6,
}

READ_POINTS = 32  # read-out points per try (deck protocol); 1 = read only at the end of the try
CANDIDATES = 3  # distinct lowest-energy read-outs offered to `check` at each read point
PROTOCOLS = {"deck": {"read_points": READ_POINTS, "candidates": CANDIDATES},
             "end": {"read_points": 1, "candidates": 1}}

DRIFT_STEP = 0.01  # per-sweep random-walk step of the flux-noise drift, in units of sigma
SELFTEST_SWEEPS = 8
SELFTEST_REPLICAS = 32  # fixed, so the self-test does not weaken when a run uses few replicas
BETA0_FACTOR = 4.0  # see default_betas
BETA1_FACTOR = 8.0
TRACE_POINTS = 500
# Debug switch for the tests: track sum(dE) of accepted moves and compare it, and the incremental
# local fields, with a from-scratch recomputation at the end of every sweep.
CHECK_BOOKKEEPING = False


def kinetics(s: float, physics: str = "tunnelling", a_q: float = A_Q_DEFAULT) -> tuple[float, float]:
    """(v(s), q(s)): the slip attempt factor and the share of it that is tunnelling."""
    if physics not in PHYSICS:
        raise ValueError(f"physics must be one of {PHYSICS}, not {physics!r}")
    if physics == "thermal":
        a_q = 0.0
    u = U_SLOPE_K * s
    th = math.exp(-u / KT_K)
    qu = a_q * math.exp(-u / E_Q_K)
    v = (th + qu) / (1.0 + a_q)
    q = qu / (th + qu) if (th + qu) > 0 else 0.0
    return v, q


# --------------------------------------------------------------------------- device options
DEVICE_KEYS = {"trapped": float, "flux_noise": float, "readout": float, "reads": int, "spares": int}


def parse_device(spec) -> dict:
    """'trapped=0.1 flux_noise=0.3 readout=0.1 spares=4 reads=5' (or a dict) -> normalised dict."""
    out = {"trapped": 0.0, "flux_noise": 0.0, "readout": 0.0, "reads": 1, "spares": 0}
    if spec is None or spec == "":
        return out
    if isinstance(spec, str):
        items = {}
        for tok in spec.replace(",", " ").split():
            if "=" not in tok:
                raise ValueError(f"device option {tok!r} is not key=value")
            k, v = tok.split("=", 1)
            items[k.strip()] = v.strip()
        spec = items
    for k, v in dict(spec).items():
        if k not in DEVICE_KEYS:
            raise ValueError(f"unknown device option {k!r}; known: {sorted(DEVICE_KEYS)}")
        if isinstance(v, bool):
            raise ValueError(f"device option {k} must be a number, not {v!r}")
        try:
            x = float(v)
        except (TypeError, ValueError):
            raise ValueError(f"device option {k} must be a number, not {v!r}") from None
        if not math.isfinite(x):
            raise ValueError(f"device option {k} must be finite, not {v!r}")
        if DEVICE_KEYS[k] is int:
            if not x.is_integer():
                raise ValueError(f"device option {k} must be an integer, not {v!r}")
            out[k] = int(x)
        else:
            out[k] = x
    if not 0.0 <= out["trapped"] <= 1.0 or not 0.0 <= out["readout"] <= 1.0:
        raise ValueError("trapped and readout are probabilities in [0, 1]")
    if out["reads"] < 1 or out["spares"] < 0 or out["flux_noise"] < 0:
        raise ValueError("device options need reads >= 1, spares >= 0, flux_noise >= 0")
    return out


def device_string(dev: dict) -> str:
    d = parse_device(dev)
    return " ".join(f"{k}={d[k]:g}" for k in ("trapped", "flux_noise", "readout", "spares", "reads"))


# --------------------------------------------------------------------------- the scaled model
class Model:
    """Dense float arrays for a BEG, scaled by the median |non-zero coefficient|."""

    def __init__(self, beg_json: dict):
        self.beg = core.BEG.from_json(beg_json)
        b = self.beg
        n = self.n = b.n
        coefs = [abs(x) for x in b.delta if x] + [abs(x) for x in b.h if x]
        coefs += [abs(v) for v in b.J.values() if v] + [abs(v) for v in b.K.values() if v]
        self.scale = float(np.median(np.array(coefs, dtype=float))) if coefs else 1.0
        self.min_coef = (min(coefs) / self.scale) if coefs else 1.0
        s = self.scale
        self.c0 = b.c0 / s
        self.delta = np.array(b.delta, dtype=float) / s
        self.h = np.array(b.h, dtype=float) / s
        self.J = np.zeros((n, n))
        self.K = np.zeros((n, n))
        for (i, j), v in b.J.items():
            self.J[i, j] += v / s
            self.J[j, i] += v / s
        for (i, j), v in b.K.items():
            self.K[i, j] += v / s
            self.K[j, i] += v / s
        self.has_K = bool(np.any(self.K))
        self.n_J = sum(1 for v in b.J.values() if v)
        self.n_K = sum(1 for v in b.K.values() if v)

    def energy(self, nT: np.ndarray) -> np.ndarray:
        """Scaled energies of states nT with shape (N, R) -> (R,)."""
        sq = nT * nT
        e = self.c0 + self.delta @ sq + self.h @ nT
        e = e + 0.5 * np.einsum("ir,ir->r", nT, self.J @ nT)
        if self.has_K:
            e = e + 0.5 * np.einsum("ir,ir->r", sq, self.K @ sq)
        return e

    def exact(self, trits: Sequence[int]) -> int:
        return self.beg.energy([int(x) for x in trits])

    def move_scale(self, rng: np.random.Generator, samples: int = 8) -> tuple[float, float]:
        """Median |dE| of single slips at uniformly random states (scaled units)."""
        n = self.n
        nT = rng.integers(-1, 2, size=(n, samples)).astype(float)
        f = self.J @ nT
        g = self.K @ (nT * nT)
        des = []
        for d in (-1.0, 1.0):
            ok = nT != d
            dsq = 2.0 * nT * d + 1.0
            dE = dsq * (self.delta[:, None] + g) + d * (self.h[:, None] + f)
            des.append(np.abs(dE[ok]))
        a = np.concatenate(des)
        a = a[a > 1e-12]
        if a.size == 0:
            return 1.0, 1.0
        return float(np.median(a)), float(np.percentile(a, 5))


def default_betas(model: Model, rng: np.random.Generator) -> tuple[float, float]:
    """Geometric schedule end points (scaled units).

    beta0 = BETA0_FACTOR / D_typ  (D_typ = median |dE| of a single slip at uniformly random states;
                                   with the factor 4 a typical uphill slip is accepted with
                                   probability 1/(1+e^4) = 1.8% at the start);
    beta1 = BETA1_FACTOR / D_lo   (D_lo = the smallest non-zero |coefficient| / scale: the smallest
                                   energy quantum is accepted uphill with probability ~e^-8 at the end),
    with beta1 / beta0 clipped to [10, 1e5].

    How the factors were chosen: tunnelling physics, seeds 0, 1, 2, deck read-out protocol, on the
    feasible tight instances of the four datasets (telecom *-opt / *-best, energy *-opt, finance
    *-tol0, math *-mathlib), success = core.check accepts within 6 tries of 1000 sweeps. The factors
    were first picked on an earlier, smaller snapshot of the datasets that was not recorded (228
    runs: beta0 factors 0.2 / 1 / 4 gave 159 / 168 / 173). ``python3 -m qflux.bench --tune``
    re-runs the sweeps and writes bench/tuning.json with the instance list and each file's sha256.
    On the snapshot of 2026-11-30 (digest 9933c697a2cdba2c...): beta0 factors 0.2 / 1 / 4 gave
    199 / 208 / 210 of 243 runs (81 instances, beta1 factor 8); on the 22 telecom optimum instances
    with n <= 40, (beta0, beta1) factors 4/8, 8/8, 4/4, 4/20 gave 65, 64, 63, 66 of 66 (4/20 is one
    run ahead of the default 4/8 there; not adopted). The benchmark (qflux/bench.py) uses a
    different seed (7) from these tuning seeds, and reports which instances were in a tuning set.
    """
    d_typ, _ = model.move_scale(rng)
    b0 = BETA0_FACTOR / d_typ
    b1 = BETA1_FACTOR / max(model.min_coef, 1e-300)
    b1 = min(max(b1, 10.0 * b0), 1e5 * b0)
    return b0, b1


# --------------------------------------------------------------------------- chip (device) model
class Chip:
    def __init__(self, n: int, dev: dict, rng: np.random.Generator, replicas: int = SELFTEST_REPLICAS):
        # `replicas` is accepted for backwards compatibility and ignored: the self-test always uses
        # SELFTEST_REPLICAS replicas, so its power does not depend on the run's replica count.
        self.n = n
        self.dev = dev
        S = dev["spares"]
        P = n + S
        self.P = P
        self.trapped_phys = rng.random(P) < dev["trapped"]
        self.trapped_val_phys = rng.integers(-1, 2, size=P).astype(float)
        self.bias_static_phys = dev["flux_noise"] * rng.normal(0.0, 1.0, size=P)
        self.drift_phys = np.zeros(P)
        self.phys_of = np.arange(n)
        self.flagged: list[int] = []
        self.remapped: list[list[int]] = []
        self.selftest_slips = None
        if dev["spares"] > 0 or dev["trapped"] > 0:
            self._self_test(rng, SELFTEST_REPLICAS)
        self.trapped = self.trapped_phys[self.phys_of]
        self.trapped_val = self.trapped_val_phys[self.phys_of]

    def _self_test(self, rng: np.random.Generator, replicas: int) -> None:
        """Hot self-test: couplers off, beta = 0 and v = 1, so every allowed slip happens with
        probability 1/2. Physical loops that never slip are flagged."""
        P = self.P
        x = rng.integers(-1, 2, size=(P, replicas)).astype(float)
        x[self.trapped_phys] = self.trapped_val_phys[self.trapped_phys, None]
        slips = np.zeros(P, dtype=np.int64)
        for _ in range(SELFTEST_SWEEPS):
            d = rng.integers(0, 2, size=(P, replicas)) * 2.0 - 1.0
            u = rng.random((P, replicas))
            acc = (x != d) & (u < 0.5) & ~self.trapped_phys[:, None]
            x += d * acc
            slips += acc.sum(axis=1)
        self.selftest_slips = slips
        flagged = slips == 0
        self.flagged = [int(p) for p in np.nonzero(flagged)[0]]
        healthy_spares = [p for p in range(self.n, P) if not flagged[p]]
        for i in range(self.n):
            if flagged[i] and healthy_spares:
                sp = healthy_spares.pop(0)
                self.phys_of[i] = sp
                self.remapped.append([i, i, sp])

    def step_drift(self, rng: np.random.Generator) -> None:
        if self.dev["flux_noise"] > 0:
            self.drift_phys += DRIFT_STEP * self.dev["flux_noise"] * rng.normal(0.0, 1.0, size=self.P)

    def bias(self) -> np.ndarray:
        return (self.bias_static_phys + self.drift_phys)[self.phys_of]

    def summary(self) -> dict:
        tr = [int(i) for i in np.nonzero(self.trapped)[0]]
        return {
            "options": dict(self.dev),
            "physical_loops": int(self.P),
            "trapped_physical": [int(p) for p in np.nonzero(self.trapped_phys)[0]],
            "flagged": self.flagged,
            "remapped": self.remapped,
            "spares_used": len(self.remapped),
            "trapped": tr,
            "trapped_values": [int(self.trapped_val[i]) for i in tr],
        }


class Reader:
    """Read-out with errors and plurality vote (ties: smallest |n|, then smallest n)."""

    # preference among tied counts: 0 > -1 > +1 ; index = value + 1
    _TIE = np.array([1.0, 2.0, 0.0])[:, None, None]

    def __init__(self, dev: dict, rng: np.random.Generator):
        self.p = dev["readout"]
        self.R = dev["reads"]
        self.rng = rng
        self.reads = 0
        self.read_errors = 0
        self.values = 0
        self.voted_errors = 0
        self.votes_corrected = 0

    def read(self, nT: np.ndarray) -> np.ndarray:
        if self.p <= 0.0 and self.R == 1:
            self.reads += nT.size
            self.values += nT.size
            return nT.copy()
        R = self.R
        err = self.rng.random((R,) + nT.shape) < self.p
        alt = self.rng.integers(1, 3, size=(R,) + nT.shape)
        wrong = ((nT[None] + 1 + alt) % 3) - 1
        vals = np.where(err, wrong, nT[None])
        counts = np.stack([(vals == c).sum(axis=0) for c in (-1, 0, 1)])  # (3, N, Rep)
        voted = np.argmax(counts * 4.0 + self._TIE, axis=0) - 1.0
        n_err_reads = int(err.sum())
        self.reads += err.size
        self.read_errors += n_err_reads
        self.values += nT.size
        bad = voted != nT
        self.voted_errors += int(bad.sum())
        # values where at least one read was wrong but the vote is right
        self.votes_corrected += int((err.any(axis=0) & ~bad).sum())
        return voted

    def summary(self) -> dict:
        return {
            "reads_per_value": self.R,
            "reads": self.reads,
            "read_errors": self.read_errors,
            "raw_error_rate": (self.read_errors / self.reads) if self.reads else 0.0,
            "values_read": self.values,
            "voted_errors": self.voted_errors,
            "voted_error_rate": (self.voted_errors / self.values) if self.values else 0.0,
            "votes_corrected": self.votes_corrected,
        }


# --------------------------------------------------------------------------- helpers
def _normalise_check(res) -> tuple[bool, object]:
    if isinstance(res, dict):
        return bool(res.get("valid")), res.get("metric")
    return bool(res), None


def _downsample(points: list, limit: int = TRACE_POINTS) -> list:
    """Keep <= limit points: buckets of consecutive sweeps -> [first sweep, try, min energy, slips]."""
    if len(points) <= limit:
        return points
    stride = math.ceil(len(points) / limit)
    out = []
    for k in range(0, len(points), stride):
        chunk = points[k:k + stride]
        out.append([chunk[0][0], chunk[0][1], min(p[2] for p in chunk), sum(p[3] for p in chunk)])
    return out


# --------------------------------------------------------------------------- solve
def solve(
    beg_json: dict,
    *,
    physics: str = "tunnelling",
    sweeps: int = DEFAULTS["sweeps"],
    replicas: int = DEFAULTS["replicas"],
    restarts: int = DEFAULTS["restarts"],
    seed: int = 0,
    device=None,
    pair_moves: float = 0.0,
    check: Optional[Callable[[list], object]] = None,
    trace: bool = True,
    beta: Optional[Sequence[float]] = None,
    init: Optional[Sequence[int]] = None,
    target_energy: Optional[int] = None,
    check_every: Optional[int] = None,
    candidates: Optional[int] = None,
    read_points: Optional[int] = None,
    protocol: Optional[str] = None,
    a_q: float = A_Q_DEFAULT,
) -> dict:
    """Anneal the BEG on the simulated chip; see the module docstring for the model.

    `restarts` is the maximum number of tries (deck: try 1 ... 6). The read-out protocol is
    `protocol` ("deck", the default, or "end"; see the module docstring), or explicit
    `read_points` / `candidates` / `check_every` (these override the protocol's values).

    Returns a dict:
      trits               best read-out (list of int), energy (exact int, core.BEG.energy),
      valid / metric      the checker's verdict on `trits` (None without `check`),
      sweeps, slips       totals over all tries; tunnelled_fraction (0..1),
      tunnelled_slips     expected number of tunnelling events (rounded),
      tries_run           number of tries run (1 .. `restarts`); restarts = tries_run - 1, the
                          number of restarts after the first try,
      checker_calls       number of calls to `check` (distinct read-outs judged; 0 without check),
      tries               [{try, sweeps, slips, tunnelled_fraction, checker_calls, valid, metric,
                          energy, trits}] (each try's best read-out),
      trace               [[global sweep, try, min replica energy (original units), slips], ...]
                          (best energy among replicas at the end of each sweep, <= 500 points),
      device              chip summary (trapped loops, remaps, vote statistics),
      schedule            beta0, beta1 (scaled units), scale, read-out protocol, physics constants.
    """
    t_start = time.perf_counter()
    if physics not in PHYSICS:
        raise ValueError(f"physics must be one of {PHYSICS}")
    sweeps = max(1, int(sweeps))
    replicas = max(1, int(replicas))
    restarts = max(1, int(restarts))
    if protocol is None:
        protocol = "deck"
    if protocol not in PROTOCOLS:
        raise ValueError(f"protocol must be one of {sorted(PROTOCOLS)}, not {protocol!r}")
    read_points = max(1, int(read_points if read_points is not None else PROTOCOLS[protocol]["read_points"]))
    candidates = max(1, int(candidates if candidates is not None else PROTOCOLS[protocol]["candidates"]))
    pair_moves = float(pair_moves)
    if not 0.0 <= pair_moves <= 1.0:
        raise ValueError("pair_moves is a fraction in [0, 1]")
    dev = parse_device(device)
    model = Model(beg_json)
    N = model.n
    if init is not None and (len(init) != N or any(x not in core.TRITS for x in init)):
        raise ValueError(f"init must be {N} trits")

    ss = np.random.SeedSequence(int(seed))
    rng_dev, rng_cal, rng_run, rng_read = [np.random.default_rng(s) for s in ss.spawn(4)]

    chip = Chip(N, dev, rng_dev)
    reader = Reader(dev, rng_read)
    if beta is None:
        b0, b1 = default_betas(model, rng_cal)
    else:
        b0, b1 = float(beta[0]), float(beta[1])
    if check_every is None:
        check_every = max(1, sweeps // read_points)
    check_every = max(1, int(check_every))
    std = PROTOCOLS[protocol]
    protocol_used = (protocol if (read_points, candidates) == (std["read_points"], std["candidates"])
                     and check_every == max(1, sweeps // read_points) else "custom")

    free = np.nonzero(~chip.trapped)[0]
    m = len(free)
    J, K, dl, hs = model.J, model.K, model.delta, model.h
    has_K = model.has_K
    flux = dev["flux_noise"] > 0

    # per-sweep kinetics are the same for every try
    s_arr = (np.arange(sweeps) + 1.0) / sweeps
    beta_arr = b0 ** (1.0 - s_arr) * b1 ** s_arr
    kin = [kinetics(float(s), physics, a_q) for s in s_arr]
    v_arr = np.array([k[0] for k in kin])
    q_arr = np.array([k[1] for k in kin])

    checked: dict = {}
    exact_cache: dict = {}
    calls = [0]  # calls to `check` (distinct read-outs)

    def run_check(tr: tuple):
        if check is None:
            return None
        if tr not in checked:
            calls[0] += 1
            checked[tr] = _normalise_check(check(list(tr)))
        return checked[tr]

    tries = []
    trace_pts: list = []
    best = None  # (key, trits tuple, exact energy, valid, metric)
    total_sweeps = 0
    total_slips = 0
    total_tun = 0.0
    done = False

    for t in range(restarts):
        # ---- initial state
        if init is not None:
            nT = np.repeat(np.array(init, dtype=float)[:, None], replicas, axis=1)
        else:
            nT = rng_run.integers(-1, 2, size=(N, replicas)).astype(float)
        if chip.trapped.any():
            nT[chip.trapped] = chip.trapped_val[chip.trapped, None]
        f = J @ nT
        g = K @ (nT * nT) if has_K else np.zeros_like(nT)
        if CHECK_BOOKKEEPING:
            e_track = model.energy(nT)
        try_slips = 0
        try_tun = 0.0
        try_best = None
        try_sweeps = 0
        calls_before = calls[0]

        for k in range(sweeps):
            bk, vk = beta_arr[k], v_arr[k]
            if flux:
                chip.step_drift(rng_run)
                hf = hs + chip.bias()
            else:
                hf = hs
            slips_sweep = 0
            if m > 0:
                perm = rng_run.permutation(m)
                sites = free[perm]
                dirs = rng_run.integers(0, 2, size=(m, replicas)) * 2.0 - 1.0
                u = rng_run.random((m, replicas))
                # accept  <=>  u < v/(1+e^{b dE})  <=>  u < v and dE < log(v/u - 1)/b
                with np.errstate(divide="ignore", invalid="ignore"):
                    thr = np.where(u < vk, np.log(np.maximum(vk / u - 1.0, 1e-300)) / bk, -np.inf)
                if pair_moves > 0.0 and m > 1:
                    is_pair = rng_run.random(m) < pair_moves
                    partners = free[(perm + 1 + rng_run.integers(0, m - 1, size=m)) % m]
                else:
                    is_pair = None
                acc_count = np.zeros(replicas)
                for kk in range(m):
                    i = sites[kk]
                    a = nT[i]
                    d = dirs[kk]
                    if is_pair is not None and is_pair[kk]:
                        j = partners[kk]
                        c = nT[j]
                        dqi = 2.0 * a * d + 1.0
                        dqj = 1.0 - 2.0 * c * d
                        dE = (dqi * (dl[i] + g[i]) + d * (hf[i] + f[i])
                              + dqj * (dl[j] + g[j]) - d * (hf[j] + f[j])
                              - J[i, j] + K[i, j] * dqi * dqj)
                        acc = (dE < thr[kk]) & (a != d) & (c != -d)
                        if acc.any():
                            dn = d * acc
                            nT[i] += dn
                            nT[j] -= dn
                            f += np.outer(J[i] - J[j], dn)
                            if has_K:
                                g += np.outer(K[i], dqi * acc) + np.outer(K[j], dqj * acc)
                            acc_count += 2.0 * acc
                            if CHECK_BOOKKEEPING:
                                e_track += (dE - d * (hf[i] - hs[i]) + d * (hf[j] - hs[j])) * acc
                    else:
                        dq = 2.0 * a * d + 1.0
                        dE = dq * (dl[i] + g[i]) + d * (hf[i] + f[i])
                        acc = (dE < thr[kk]) & (a != d)
                        if acc.any():
                            dn = d * acc
                            nT[i] += dn
                            f += np.outer(J[i], dn)
                            if has_K:
                                g += np.outer(K[i], dq * acc)
                            acc_count += acc
                            if CHECK_BOOKKEEPING:
                                e_track += (dE - d * (hf[i] - hs[i])) * acc
                slips_sweep = int(acc_count.sum())
                if CHECK_BOOKKEEPING:
                    assert np.allclose(f, J @ nT, atol=1e-8), "incremental f drifted"
                    assert np.allclose(g, K @ (nT * nT), atol=1e-8), "incremental g drifted"
                    e_now = model.energy(nT)
                    assert np.allclose(e_track, e_now, rtol=1e-9, atol=1e-7), "sum of dE != energy change"
                    e_track = e_now
                    assert set(np.unique(nT)) <= {-1.0, 0.0, 1.0}
                # fresh fields: no float drift across sweeps
                f = J @ nT
                if has_K:
                    g = K @ (nT * nT)
            try_slips += slips_sweep
            try_tun += slips_sweep * q_arr[k]
            try_sweeps = k + 1
            if trace:
                e_now = model.energy(nT)
                trace_pts.append([total_sweeps + k, t + 1, float(e_now.min() * model.scale), slips_sweep])

            # ---- read-out points
            if (k + 1) % check_every == 0 or k == sweeps - 1:
                voted = reader.read(nT)
                ev = model.energy(voted)
                order = np.argsort(ev, kind="stable")
                seen = set()
                stop = False
                limit = candidates if check is not None else 1
                for r in order:
                    if len(seen) >= limit:
                        break
                    tr = tuple(int(x) for x in voted[:, r])
                    if tr in seen:
                        continue
                    seen.add(tr)
                    if tr not in exact_cache:
                        exact_cache[tr] = model.exact(tr)
                    exact = exact_cache[tr]
                    res = run_check(tr)
                    valid, metric = res if res is not None else (None, None)
                    key = (0 if valid else 1, exact)
                    if try_best is None or key < try_best[0]:
                        try_best = (key, tr, exact, valid, metric)
                    if valid or (target_energy is not None and exact <= target_energy):
                        stop = True
                        break
                if stop:
                    break

        total_sweeps += try_sweeps
        total_slips += try_slips
        total_tun += try_tun
        tries.append({
            "try": t + 1,
            "sweeps": try_sweeps,
            "slips": try_slips,
            "tunnelled_fraction": (try_tun / try_slips) if try_slips else 0.0,
            "checker_calls": calls[0] - calls_before,
            "valid": try_best[3] if try_best else None,
            "metric": try_best[4] if try_best else None,
            "energy": try_best[2] if try_best else None,
            "trits": [int(x) for x in try_best[1]] if try_best else None,
        })
        if best is None or try_best[0] < best[0]:
            best = try_best
        if best[3] or (target_energy is not None and best[2] <= target_energy):
            done = True
        if done:
            break

    trits = [int(x) for x in best[1]]
    energy = core.BEG.from_json(beg_json).energy(trits)
    dsum = chip.summary()
    dsum["vote"] = reader.summary()
    return {
        "trits": trits,
        "energy": energy,
        "valid": best[3],
        "metric": best[4],
        "sweeps": total_sweeps,
        "slips": total_slips,
        "tunnelled_fraction": (total_tun / total_slips) if total_slips else 0.0,
        "tunnelled_slips": int(round(total_tun)),
        "tries_run": len(tries),
        "restarts": len(tries) - 1,
        "max_tries": restarts,
        "checker_calls": calls[0],
        "tries": tries,
        "trace": _downsample(trace_pts) if trace else [],
        "device": dsum,
        "physics": physics,
        "seed": int(seed),
        "replicas": replicas,
        "pair_moves": pair_moves,
        "schedule": {
            "sweeps_per_try": sweeps,
            "beta0": b0,
            "beta1": b1,
            "scale": model.scale,
            "protocol": protocol_used,
            "read_points": read_points,
            "candidates": candidates,
            "check_every": check_every,
            "U_K_per_s": U_SLOPE_K,
            "kT_K": KT_K,
            "E_q_K": E_Q_K,
            "A_q": 0.0 if physics == "thermal" else a_q,
            "v_start": float(v_arr[0]),
            "v_end": float(v_arr[-1]),
        },
        "model": {"n": N, "J": model.n_J, "K": model.n_K, "c0": model.beg.c0},
        "seconds": round(time.perf_counter() - t_start, 3),
    }


# Fraction of moves that are sum-conserving pair hops, per template (SPEC: "used by balance and
# hedge"). Chosen from runs on the dataset instances (every feasible one, seeds 0, 1, 2, tunnelling,
# 1000 sweeps x 6 tries, deck protocol; first on 57 feasible finance instances: 97 / 158 / 159 / 164
# of 171 runs). Re-run with `python3 -m qflux.bench --tune` on the snapshot of 2026-11-30
# (bench/tuning.json): finance (hedgedWithin, 60 instances) solved 98 / 165 / 165 / 171 of 180 runs
# with pair fractions 0 / 0.25 / 0.5 / 0.75; energy (balancedWithin, 18 instances) solved 36 of 54
# runs at 0, 0.25 and 0.5, with 129,200 / 119,781 / 117,099 sweeps in total (the same as the first
# run). telecom and math use single slips only.
PAIR_MOVES_DEFAULT = {"hedgedWithin": 0.75, "balancedWithin": 0.5, "noClashWithin": 0.0, "lincomb": 0.0}


def solve_instance(inst: dict, **kw) -> dict:
    """Compile a qtl.instance/v1 with core, solve it, and check every read-out exactly.
    `pair_moves` defaults to PAIR_MOVES_DEFAULT[template] (pass it, or None, to override)."""
    beg = core.compile_beg(inst)
    kw.setdefault("check", lambda tr: core.check(inst, tr))
    if kw.get("pair_moves") is None:
        kw["pair_moves"] = PAIR_MOVES_DEFAULT.get(inst["template"], 0.0)
    res = solve(beg.to_json(), **kw)
    res["instance"] = inst.get("id")
    res["template"] = inst["template"]
    res["check"] = core.check(inst, res["trits"])
    return res
