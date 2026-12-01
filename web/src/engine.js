// Quantum LEAN, browser engine: the fluxon chip of SPEC section 5, ported to a Web Worker.
// It follows qflux/engine.py (same model, constants and defaults; a different random-number
// stream, so runs are not bit-identical with the Python engine). Inside it works on float64
// energies divided by the scale (the median absolute non-zero BEG coefficient); every
// read-out it offers is judged by core.check and its energy recomputed exactly (BigInt) by
// core.begEnergy. The engine is never trusted.
//
// Model: a stochastic model of phase-slip kinetics with a tunnelling-rate term
// (Caldeira-Leggett style). It is not a simulation of quantum dynamics and claims no speedup.
//
//   P(slip) = v(s) / (1 + exp(beta(s) dE)),  v(s) = [e^{-U/kT} + A_q e^{-U/E_q}] / (1 + A_q)
//   U(s) = 0.15 K s, s = (k+1)/sweeps;  kT = 15 mK;  E_q = h f_p / 7.2 = 66.7 mK (f_p = 10 GHz);
//   A_q = 30 (0 for physics "thermal");  beta(s) = beta0^(1-s) beta1^s with
//   beta0 = 4 / (median |dE| of a single slip at random states), beta1 = 8 / (smallest |coef|),
//   beta1/beta0 clipped to [10, 1e5]  (qflux.engine.default_betas).
import * as core from "./core.js";

const H_PLANCK = 6.62607015e-34; // J s (SI, exact)
const K_BOLTZMANN = 1.380649e-23; // J / K (SI, exact)
const F_PLASMA_HZ = 10e9; // omega_p / 2 pi
export const PHYS = Object.freeze({
  U0: 0.15, // K: barrier U(s) = U0 * s
  kT: 0.015, // K: bath, 15 mK
  Eq: (H_PLANCK * F_PLASMA_HZ) / (7.2 * K_BOLTZMANN), // K: hbar omega_p / 7.2 = 66.7 mK
  Aq: 30,
  plasmaGHz: F_PLASMA_HZ / 1e9,
});

export const DEFAULTS = Object.freeze({
  physics: "tunnelling",
  sweeps: 1000,
  replicas: 32,
  restarts: 6, // maximum number of tries
  seed: 0,
  candidates: 3, // distinct read-outs offered to the checker at each read-out point
  read_points: 32, // read-outs per try: every max(1, sweeps // 32) sweeps and at the end
  drift_step: 0.01, // per-sweep random-walk step of the flux-noise drift, in units of sigma
  selftest_sweeps: 8,
  beta0_factor: 4,
  beta1_factor: 8,
  device: Object.freeze({ trapped: 0, flux_noise: 0, readout: 0, reads: 1, spares: 0 }),
});
// fraction of move attempts that are sum-conserving pair hops (qflux.engine.PAIR_MOVES_DEFAULT)
export const PAIR_MOVES_DEFAULT = Object.freeze({ hedgedWithin: 0.75, balancedWithin: 0.5, noClashWithin: 0, lincomb: 0 });

// sfc32 seeded through splitmix32: small, fast, reproducible across browsers and node.
export function makeRng(seed) {
  let s = seed >>> 0;
  const sm = () => {
    s = (s + 0x9e3779b9) >>> 0;
    let z = s;
    z = Math.imul(z ^ (z >>> 16), 0x85ebca6b);
    z = Math.imul(z ^ (z >>> 13), 0xc2b2ae35);
    return (z ^ (z >>> 16)) >>> 0;
  };
  let a = sm(), b = sm(), c = sm(), d = sm();
  return () => {
    const t = (((a + b) | 0) + d) | 0;
    d = (d + 1) | 0;
    a = b ^ (b >>> 9);
    b = (c + (c << 3)) | 0;
    c = (c << 21) | (c >>> 11);
    c = (c + t) | 0;
    return (t >>> 0) / 4294967296;
  };
}
const gauss = (rng) => Math.sqrt(-2 * Math.log(Math.max(rng(), 1e-300))) * Math.cos(2 * Math.PI * rng());
const trit = (rng) => Math.floor(rng() * 3) - 1;
const sign = (rng) => (rng() < 0.5 ? -1 : 1);

// v(s) and q(s), the share of v contributed by the tunnelling term.
export function slipRate(s, Aq) {
  const U = PHYS.U0 * s;
  const th = Math.exp(-U / PHYS.kT), tq = Aq * Math.exp(-U / PHYS.Eq);
  return { v: (th + tq) / (1 + Aq), fq: th + tq > 0 ? tq / (th + tq) : 0 };
}

// BEG (BigInt) -> scaled float model: dense matrices plus neighbour lists.
export function floatModel(beg) {
  const st = core.begStats(beg), scale = st.medianAbs || 1, n = beg.n;
  const f = (v) => Number(v) / scale;
  const delta = Float64Array.from(beg.delta, f), h = Float64Array.from(beg.h, f);
  const J = new Float64Array(n * n), K = new Float64Array(n * n);
  for (const [key, v] of beg.J) { const i = Math.floor(key / n), j = key % n; J[i * n + j] += f(v); J[j * n + i] += f(v); }
  for (const [key, v] of beg.K) { const i = Math.floor(key / n), j = key % n; K[i * n + j] += f(v); K[j * n + i] += f(v); }
  const start = new Int32Array(n + 1), idx = [], jv = [], kv = [];
  for (let i = 0; i < n; i++) {
    start[i] = idx.length;
    for (let j = 0; j < n; j++) if (J[i * n + j] !== 0 || K[i * n + j] !== 0) { idx.push(j); jv.push(J[i * n + j]); kv.push(K[i * n + j]); }
  }
  start[n] = idx.length;
  const minCoef = st.terms ? Number(st.minAbs) / scale : 1;
  return { n, scale, minCoef, c0: f(beg.c0), delta, h, J, K, start, idx: Int32Array.from(idx), jv: Float64Array.from(jv), kv: Float64Array.from(kv), stats: st };
}

// local fields F_i = sum_j J_ij n_j, G_i = sum_j K_ij n_j^2 for one replica (offset off)
function fields(m, x, off, F, G) {
  for (let i = 0; i < m.n; i++) {
    let fj = 0, gk = 0;
    for (let p = m.start[i]; p < m.start[i + 1]; p++) { const y = x[off + m.idx[p]]; fj += m.jv[p] * y; gk += m.kv[p] * y * y; }
    F[off + i] = fj; G[off + i] = gk;
  }
}
// scaled energy from fresh fields (true h, no flux noise)
function energyFromFields(m, x, off, F, G) {
  let e = m.c0;
  for (let i = 0; i < m.n; i++) {
    const a = x[off + i];
    if (a) e += m.delta[i] + m.h[i] * a + 0.5 * (a * F[off + i] + G[off + i]);
  }
  return e;
}
export function floatEnergy(m, x, off = 0) {
  let e = m.c0;
  for (let i = 0; i < m.n; i++) {
    const a = x[off + i];
    if (!a) continue;
    e += m.delta[i] + m.h[i] * a;
    for (let p = m.start[i]; p < m.start[i + 1]; p++) {
      const j = m.idx[p];
      if (j > i && x[off + j]) e += m.jv[p] * a * x[off + j] + m.kv[p];
    }
  }
  return e;
}

// beta end points from the instance (qflux.engine.default_betas)
export function defaultBetas(m, rng, samples = 8) {
  const n = m.n, x = new Int8Array(n * samples), F = new Float64Array(n * samples), G = new Float64Array(n * samples);
  for (let q = 0; q < x.length; q++) x[q] = trit(rng);
  const des = [];
  for (let r = 0; r < samples; r++) {
    fields(m, x, r * n, F, G);
    for (let i = 0; i < n; i++) {
      const a = x[r * n + i];
      for (const d of [-1, 1]) {
        if (a === d) continue;
        const dsq = 2 * a * d + 1;
        const dE = Math.abs(dsq * (m.delta[i] + G[r * n + i]) + d * (m.h[i] + F[r * n + i]));
        if (dE > 1e-12) des.push(dE);
      }
    }
  }
  des.sort((a, b) => a - b);
  const L = des.length;
  const dTyp = L ? (L % 2 ? des[(L - 1) / 2] : (des[L / 2 - 1] + des[L / 2]) / 2) : 1;
  const b0 = DEFAULTS.beta0_factor / dTyp;
  let b1 = DEFAULTS.beta1_factor / Math.max(m.minCoef, 1e-300);
  b1 = Math.min(Math.max(b1, 10 * b0), 1e5 * b0);
  return [b0, b1];
}

// The chip: n logical loops on n + spares physical loops with one set of defects per seed.
function makeChip(n, dev, rng, replicas) {
  const P = n + Math.max(0, dev.spares | 0);
  const trappedPhys = new Uint8Array(P), trappedValPhys = new Int8Array(P), biasPhys = new Float64Array(P), driftPhys = new Float64Array(P);
  for (let p = 0; p < P; p++) trappedPhys[p] = rng() < dev.trapped ? 1 : 0;
  for (let p = 0; p < P; p++) trappedValPhys[p] = trit(rng);
  for (let p = 0; p < P; p++) biasPhys[p] = dev.flux_noise > 0 ? dev.flux_noise * gauss(rng) : 0;
  const physOf = Int32Array.from({ length: n }, (_, i) => i);
  const flagged = [], remapped = [];
  if (dev.spares > 0 || dev.trapped > 0) {
    // hot self-test: couplers off, beta = 0, v = 1, so every allowed slip happens with probability 1/2
    const slips = new Int32Array(P);
    for (let p = 0; p < P; p++) {
      for (let r = 0; r < replicas; r++) {
        let xv = trappedPhys[p] ? trappedValPhys[p] : trit(rng);
        for (let k = 0; k < DEFAULTS.selftest_sweeps; k++) {
          const d = sign(rng), u = rng();
          if (!trappedPhys[p] && xv !== d && u < 0.5) { xv += d; slips[p]++; }
        }
      }
    }
    for (let p = 0; p < P; p++) if (slips[p] === 0) flagged.push(p);
    const isFlagged = new Uint8Array(P);
    for (const p of flagged) isFlagged[p] = 1;
    const healthy = [];
    for (let p = n; p < P; p++) if (!isFlagged[p]) healthy.push(p);
    for (let i = 0; i < n; i++) if (isFlagged[i] && healthy.length) { const sp = healthy.shift(); physOf[i] = sp; remapped.push([i, sp]); }
  }
  const trapped = new Uint8Array(n), trappedVal = new Int8Array(n);
  for (let i = 0; i < n; i++) { trapped[i] = trappedPhys[physOf[i]]; trappedVal[i] = trappedValPhys[physOf[i]]; }
  return {
    P, trapped, trappedVal,
    stepDrift(r) { if (dev.flux_noise > 0) for (let p = 0; p < P; p++) driftPhys[p] += DEFAULTS.drift_step * dev.flux_noise * gauss(r); },
    bias(out) { for (let i = 0; i < n; i++) out[i] = biasPhys[physOf[i]] + driftPhys[physOf[i]]; },
    report() {
      let tr = 0, trPhys = 0;
      for (let i = 0; i < n; i++) tr += trapped[i];
      for (let p = 0; p < P; p++) trPhys += trappedPhys[p];
      return { physical_loops: P, trapped_physical: trPhys, flagged: flagged.length, remapped: remapped.length, trapped: tr };
    },
  };
}

// read-out with errors and plurality vote (ties: smallest |n|, then the smaller n)
function makeReader(dev, rng) {
  const st = { reads: 0, read_errors: 0, values: 0, voted_errors: 0 };
  return {
    st,
    read(x, off, n, out) {
      for (let i = 0; i < n; i++) {
        const truth = x[off + i];
        st.values++;
        if (!(dev.readout > 0) && dev.reads === 1) { out[i] = truth; st.reads++; continue; }
        const cnt = [0, 0, 0];
        for (let r = 0; r < dev.reads; r++) {
          let v = truth;
          st.reads++;
          if (rng() < dev.readout) { v = (((truth + 1 + (rng() < 0.5 ? 1 : 2)) % 3) + 3) % 3 - 1; st.read_errors++; }
          cnt[v + 1]++;
        }
        let best = 0, bc = -1;
        for (const v of [0, -1, 1]) if (cnt[v + 1] > bc) { bc = cnt[v + 1]; best = v; }
        out[i] = best;
        if (best !== truth) st.voted_errors++;
      }
      return out;
    },
  };
}

const resolve = (o) => {
  const d = { ...DEFAULTS, ...(o || {}) };
  d.device = { ...DEFAULTS.device, ...((o && o.device) || {}) };
  d.device.reads = Math.max(1, d.device.reads | 0);
  d.device.spares = Math.max(0, d.device.spares | 0);
  d.replicas = Math.max(1, d.replicas | 0);
  d.sweeps = Math.max(1, d.sweeps | 0);
  d.restarts = Math.max(1, d.restarts | 0);
  d.seed = Math.max(0, Math.floor(Number(d.seed) || 0));
  return d;
};

// solve(inst, opts, onEvent) -> result. Restarts until the exact checker accepts a read-out or
// `restarts` tries have run: "try 1, try 2, ...".
export function solve(inst, opts = {}, onEvent = () => {}) {
  const t0 = Date.now();
  const o = resolve(opts);
  const beg = opts.beg || core.compileBeg(inst);
  const m = floatModel(beg);
  const n = m.n, R = o.replicas, S = o.sweeps, dev = o.device;
  const Aq = o.physics === "thermal" ? 0 : PHYS.Aq;
  const pairFrac = o.pair_moves == null ? PAIR_MOVES_DEFAULT[inst.template] ?? 0 : Number(o.pair_moves);
  const rngDev = makeRng(o.seed * 4 + 1), rngCal = makeRng(o.seed * 4 + 2), rngRun = makeRng(o.seed * 4 + 3), rngRead = makeRng(o.seed * 4 + 4);
  const chip = makeChip(n, dev, rngDev, R);
  const reader = makeReader(dev, rngRead);
  const [b0, b1] = o.beta ? o.beta : defaultBetas(m, rngCal);
  const checkEvery = Math.max(1, Math.floor(S / o.read_points));
  const free = [];
  for (let i = 0; i < n; i++) if (!chip.trapped[i]) free.push(i);
  const mFree = free.length;
  onEvent({ type: "device", device: chip.report(), scale: m.scale, n, pair_moves: pairFrac, beta0: b0, beta1: b1, check_every: checkEvery });

  const x = new Int8Array(R * n), F = new Float64Array(R * n), G = new Float64Array(R * n);
  const hf = new Float64Array(n), bias = new Float64Array(n), read = new Int8Array(n);
  const perm = new Int32Array(mFree), isPair = new Uint8Array(mFree), partner = new Int32Array(mFree);
  const checked = new Map();
  const judge = (tr) => {
    const k = tr.join(",");
    if (!checked.has(k)) {
      const c = core.check(inst, tr);
      checked.set(k, { valid: !!c.valid, metric: c.metric, check: c, energy: core.begEnergy(beg, tr) });
    }
    return checked.get(k);
  };
  const better = (a, b) => !b || (a.valid !== b.valid ? a.valid : a.energy < b.energy);
  const trace = [], tries = [];
  let best = null, totalSweeps = 0, totalSlips = 0, totalTun = 0;
  const tick = opts.tick > 0 ? Math.floor(opts.tick) : Math.max(1, Math.floor(S / 48)); // sweeps between progress events

  for (let tr = 0; tr < o.restarts; tr++) {
    for (let q = 0; q < R * n; q++) x[q] = trit(rngRun);
    for (let r = 0; r < R; r++) {
      for (let i = 0; i < n; i++) if (chip.trapped[i]) x[r * n + i] = chip.trappedVal[i];
      fields(m, x, r * n, F, G);
    }
    let trySlips = 0, tryTun = 0, tryBest = null, trySweeps = 0, chunk = [], stop = false;
    for (let k = 0; k < S && !stop; k++) {
      const s = (k + 1) / S;
      const beta = Math.pow(b0, 1 - s) * Math.pow(b1, s);
      const { v, fq } = slipRate(s, Aq);
      if (dev.flux_noise > 0) { chip.stepDrift(rngRun); chip.bias(bias); for (let i = 0; i < n; i++) hf[i] = m.h[i] + bias[i]; } else hf.set(m.h);
      // a random order of the free loops; which of them try a pair hop, and with whom
      for (let q = 0; q < mFree; q++) perm[q] = q;
      for (let q = mFree - 1; q > 0; q--) { const j = Math.floor(rngRun() * (q + 1)); const t = perm[q]; perm[q] = perm[j]; perm[j] = t; }
      for (let q = 0; q < mFree; q++) {
        isPair[q] = pairFrac > 0 && mFree > 1 && rngRun() < pairFrac ? 1 : 0;
        partner[q] = mFree > 1 ? free[(perm[q] + 1 + Math.floor(rngRun() * (mFree - 1))) % mFree] : -1;
      }
      let slipsSweep = 0;
      for (let r = 0; r < R; r++) {
        const off = r * n;
        for (let q = 0; q < mFree; q++) {
          const i = free[perm[q]], a = x[off + i], d = sign(rngRun), u = rngRun();
          if (isPair[q]) {
            const j = partner[q], c = x[off + j];
            if (a === d || c === -d) continue;
            const dqi = 2 * a * d + 1, dqj = 1 - 2 * c * d;
            const dE = dqi * (m.delta[i] + G[off + i]) + d * (hf[i] + F[off + i])
              + dqj * (m.delta[j] + G[off + j]) - d * (hf[j] + F[off + j])
              - m.J[i * n + j] + m.K[i * n + j] * dqi * dqj;
            const z = beta * dE;
            if (u < (z > 700 ? 0 : v / (1 + Math.exp(z)))) {
              x[off + i] = a + d; x[off + j] = c - d; slipsSweep += 2;
              for (let p = m.start[i]; p < m.start[i + 1]; p++) { const y = off + m.idx[p]; F[y] += m.jv[p] * d; G[y] += m.kv[p] * dqi; }
              for (let p = m.start[j]; p < m.start[j + 1]; p++) { const y = off + m.idx[p]; F[y] -= m.jv[p] * d; G[y] += m.kv[p] * dqj; }
            }
          } else {
            if (a === d) continue; // a slip that would leave {-1, 0, +1} is blocked
            const dq = 2 * a * d + 1;
            const dE = dq * (m.delta[i] + G[off + i]) + d * (hf[i] + F[off + i]);
            const z = beta * dE;
            if (u < (z > 700 ? 0 : v / (1 + Math.exp(z)))) {
              x[off + i] = a + d; slipsSweep += 1;
              for (let p = m.start[i]; p < m.start[i + 1]; p++) { const y = off + m.idx[p]; F[y] += m.jv[p] * d; G[y] += m.kv[p] * dq; }
            }
          }
        }
      }
      // fresh fields every sweep (no float drift), trace = lowest replica energy
      let lo = Infinity, loR = 0;
      for (let r = 0; r < R; r++) { fields(m, x, r * n, F, G); const e = energyFromFields(m, x, r * n, F, G); if (e < lo) { lo = e; loR = r; } }
      trySlips += slipsSweep; tryTun += slipsSweep * fq; trySweeps = k + 1;
      totalSlips += slipsSweep; totalTun += slipsSweep * fq;
      trace.push(lo * m.scale); chunk.push(lo * m.scale);
      // read-out point: read every replica, offer the best distinct read-outs to the checker
      if ((k + 1) % checkEvery === 0 || k === S - 1) {
        const cands = [];
        for (let r = 0; r < R; r++) {
          reader.read(x, r * n, n, read);
          cands.push([floatEnergy(m, read, 0), r, Array.from(read)]);
        }
        cands.sort((p, q2) => p[0] - q2[0] || p[1] - q2[1]);
        const seen = new Set();
        for (const [, , t] of cands) {
          if (seen.size >= o.candidates) break;
          const key = t.join(",");
          if (seen.has(key)) continue;
          seen.add(key);
          const j = judge(t);
          const row = { trits: t, ...j };
          if (better(row, tryBest)) tryBest = row;
          if (j.valid) { stop = true; break; }
        }
      }
      if ((k + 1) % tick === 0 || k === S - 1 || stop) {
        // `state` is the lowest-energy replica as it is now (unread, unchecked): for display only
        onEvent({ type: "progress", try: tr + 1, sweep: k + 1, sweeps: S, s, beta, v, slips: totalSlips, tunnelled: totalTun, points: chunk,
                  state: Array.from(x.subarray(loR * n, loR * n + n)) });
        chunk = [];
      }
    }
    totalSweeps += trySweeps;
    const row = { try: tr + 1, sweeps: trySweeps, slips: trySlips, tunnelled_fraction: trySlips ? tryTun / trySlips : 0,
      valid: tryBest.valid, metric: tryBest.metric, energy: tryBest.energy, trits: tryBest.trits };
    tries.push(row);
    onEvent({ type: "try", ...row });
    if (better(tryBest, best)) best = { ...tryBest, try: tr + 1 };
    if (best.valid) break;
  }
  return {
    trits: best.trits, energy: best.energy, valid: best.valid, check: best.check, try: best.try,
    tries, restarts: tries.length, sweeps: totalSweeps, sweeps_per_try: S, slips: totalSlips,
    tunnelled: totalTun, tunnelled_fraction: totalSlips ? totalTun / totalSlips : 0, trace, scale: m.scale,
    device: { ...chip.report(), vote: { ...reader.st } }, pair_moves: pairFrac, replicas: R, physics: o.physics, seed: o.seed,
    beta0: b0, beta1: b1, check_every: checkEvery, seconds: (Date.now() - t0) / 1000,
  };
}

// Worker entry: {cmd: "solve", id, inst, opts} -> events {id, type, ...}
if (typeof self !== "undefined" && typeof self.postMessage === "function" && typeof window === "undefined") {
  self.onmessage = (ev) => {
    const msg = ev.data || {};
    if (msg.cmd !== "solve") return;
    try {
      const res = solve(msg.inst, msg.opts, (e) => self.postMessage({ id: msg.id, ...e }));
      self.postMessage({ id: msg.id, type: "done", result: res });
    } catch (err) {
      self.postMessage({ id: msg.id, type: "error", message: String((err && err.stack) || err) });
    }
  };
}
