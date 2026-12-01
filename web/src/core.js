// Quantum LEAN, browser core: an exact port of qflux/core.py (checkers, BEG compilers,
// BEG energy) plus the Lean text the app shows. Integers that can outgrow 2^53 (BEG
// coefficients and energies; loads are in watts, so their squares are large) are BigInt.
// Checker results come back as plain Numbers whenever they are safe integers, so they
// compare one-to-one with the Python dicts (tests/test_web.py runs both on every instance).

export const TRITS = [-1, 0, 1];
export const SCHEMA = "qtl.instance/v1";
export const TEMPLATES = ["noClashWithin", "balancedWithin", "hedgedWithin", "lincomb"];

const isTrit = (x) => x === -1 || x === 0 || x === 1;
const big = (x) => (typeof x === "bigint" ? x : BigInt(x));
// BigInt -> Number when exact, else keep the BigInt (JSON callers stringify it).
export const num = (x) => {
  if (typeof x !== "bigint") return x;
  const n = Number(x);
  return Number.isSafeInteger(n) ? n : x;
};
const babs = (x) => (x < 0n ? -x : x);

// --------------------------------------------------------------------------- BEG model
// E(n) = c0 + sum_i delta_i n_i^2 + sum_i h_i n_i + sum_{i<j} J_ij n_i n_j + K_ij n_i^2 n_j^2
export function newBEG(n, note = "") {
  return { n, c0: 0n, delta: Array(n).fill(0n), h: Array(n).fill(0n), J: new Map(), K: new Map(), note };
}

function addPair(beg, M, i, j, v) {
  if (i === j) { // n_i n_i = n_i^2 and n_i^2 n_i^2 = n_i^2 for a trit
    beg.delta[i] += v;
    return;
  }
  const a = Math.min(i, j), b = Math.max(i, j), key = a * beg.n + b;
  M.set(key, (M.get(key) ?? 0n) + v);
}
export const addJ = (beg, i, j, v) => addPair(beg, beg.J, i, j, big(v));
export const addK = (beg, i, j, v) => addPair(beg, beg.K, i, j, big(v));

function pairList(beg, M) {
  const out = [];
  for (const [key, v] of M) if (v !== 0n) out.push([Math.floor(key / beg.n), key % beg.n, v]);
  out.sort((x, y) => x[0] - y[0] || x[1] - y[1]);
  return out;
}

// Same fields and order as BEG.to_json() in core.py; integers stay BigInt.
export function begToJson(beg) {
  return {
    schema: "qtl.beg/v1", n: beg.n, c0: beg.c0, delta: beg.delta.slice(), h: beg.h.slice(),
    J: pairList(beg, beg.J), K: pairList(beg, beg.K), note: beg.note,
  };
}

export function begFromJson(d) {
  const b = newBEG(d.n, d.note ?? "");
  b.c0 = big(d.c0);
  b.delta = d.delta.map(big);
  b.h = d.h.map(big);
  for (const [i, j, v] of d.J) addJ(b, i, j, v);
  for (const [i, j, v] of d.K) addK(b, i, j, v);
  return b;
}

export function begEnergy(beg, t) {
  if (t.length !== beg.n || !t.every(isTrit)) throw new Error("begEnergy: wrong length or non-trit");
  let e = beg.c0;
  for (let i = 0; i < beg.n; i++) {
    const x = BigInt(t[i]);
    e += beg.delta[i] * x * x + beg.h[i] * x;
  }
  for (const [key, v] of beg.J) e += v * BigInt(t[Math.floor(key / beg.n)] * t[key % beg.n]);
  for (const [key, v] of beg.K) {
    const a = t[Math.floor(key / beg.n)], b = t[key % beg.n];
    e += v * BigInt(a * a * b * b);
  }
  return e;
}

// Counts the app shows on the Compile card.
export function begStats(beg) {
  const J = pairList(beg, beg.J), K = pairList(beg, beg.K);
  const nzDelta = beg.delta.filter((v) => v !== 0n).length, nzH = beg.h.filter((v) => v !== 0n).length;
  const all = [...beg.delta, ...beg.h, ...J.map((r) => r[2]), ...K.map((r) => r[2])].filter((v) => v !== 0n).map(babs);
  all.sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
  const m = all.length;
  let maxAbs = 0n;
  for (const v of all) if (v > maxAbs) maxAbs = v;
  return {
    n: beg.n, delta: nzDelta, h: nzH, J: J.length, K: K.length, terms: nzDelta + nzH + J.length + K.length,
    c0: beg.c0, maxAbs, minAbs: m ? all[0] : 0n,
    // engine scale (SPEC 5): median absolute non-zero coefficient
    medianAbs: m ? (m % 2 ? Number(all[(m - 1) / 2]) : (Number(all[m / 2 - 1]) + Number(all[m / 2])) / 2) : 1,
  };
}

// weight * (const + sum_i coef_i t_i)^2 with t_i = n_i or n_i^2 (core._add_square_of_linear)
function addSquareOfLinear(beg, coef, cst, weight, squaredTrits) {
  const w = big(weight), c = big(cst);
  const nz = [];
  coef.forEach((a, i) => { if (big(a) !== 0n) nz.push([i, big(a)]); });
  beg.c0 += w * c * c;
  for (const [i, a] of nz) {
    if (squaredTrits) beg.delta[i] += w * 2n * c * a;
    else beg.h[i] += w * 2n * c * a;
    beg.delta[i] += w * a * a;
  }
  for (let p = 0; p < nz.length; p++) {
    const [i, a] = nz[p];
    for (let q = p + 1; q < nz.length; q++) {
      const [j, b] = nz[q];
      if (squaredTrits) addK(beg, i, j, w * 2n * a * b);
      else addJ(beg, i, j, w * 2n * a * b);
    }
  }
}

// --------------------------------------------------------------------------- noClashWithin
export function clashWeight(edges, c) {
  let w = 0n, k = 0;
  for (const [i, j, wt] of edges) if (c[i] === c[j]) { w += big(wt); k += 1; }
  return [w, k];
}

export function checkNoClashWithin(inst, c) {
  const d = inst.data;
  if (!(c.length === d.n && c.every(isTrit))) return { valid: false, reason: "wrong length or non-trit", metric: null };
  const [w, k] = clashWeight(d.edges, c);
  return { valid: w <= big(d.budget), metric: num(w), clashing_edges: k, budget: d.budget };
}

export function compileNoClashWithin(inst) {
  const d = inst.data;
  const beg = newBEG(d.n, "E = 2 * clash weight");
  for (const [i, j, w0] of d.edges) {
    const w = big(w0);
    beg.c0 += 2n * w;
    beg.delta[i] -= 2n * w;
    beg.delta[j] -= 2n * w;
    addJ(beg, i, j, w);
    addK(beg, i, j, 3n * w);
  }
  return beg;
}

// --------------------------------------------------------------------------- balancedWithin
export function phaseLoads(loads, p) {
  const T = loads[0].length;
  const out = [0, 1, 2].map(() => Array(T).fill(0n));
  loads.forEach((row, i) => {
    const k = p[i] + 1;
    for (let t = 0; t < T; t++) out[k][t] += big(row[t]);
  });
  return out;
}

export function checkBalancedWithin(inst, p) {
  const d = inst.data;
  if (p.length !== d.loads.length || !p.every(isTrit)) return { valid: false, reason: "wrong length or non-trit", metric: null };
  const [A, B, C] = phaseLoads(d.loads, p);
  const imb = A.map((a, t) => {
    const v = [a, B[t], C[t]];
    let mx = v[0], mn = v[0];
    for (const x of v) { if (x > mx) mx = x; if (x < mn) mn = x; }
    return mx - mn;
  });
  let worst = imb[0], wt = 0;
  imb.forEach((x, t) => { if (x > worst) { worst = x; wt = t; } });
  return { valid: worst <= big(d.tol), metric: num(worst), tol: d.tol, worst_t: wt };
}

export function compileBalancedWithin(inst) {
  const loads = inst.data.loads, n = loads.length, T = loads[0].length;
  const beg = newBEG(n, "E = sum_t (C_t - A_t)^2 + (3(A_t + C_t) - 2W_t)^2; zero iff exactly balanced");
  for (let t = 0; t < T; t++) {
    const w = loads.map((r) => big(r[t]));
    const W = w.reduce((s, x) => s + x, 0n);
    addSquareOfLinear(beg, w, 0n, 1n, false);
    addSquareOfLinear(beg, w.map((a) => 3n * a), -2n * W, 1n, true);
  }
  return beg;
}

// --------------------------------------------------------------------------- hedgedWithin
export function checkHedgedWithin(inst, s) {
  const d = inst.data, N = d.factors[0].coef.length;
  if (s.length !== N || !s.every(isTrit)) return { valid: false, reason: "wrong length or non-trit", metric: null };
  const exps = new Map(); // a Python dict: later duplicates overwrite in place
  let ok = true;
  for (const f of d.factors) {
    let e = 0n;
    f.coef.forEach((a, i) => { e += big(a) * BigInt(s[i]); });
    exps.set(f.name, e);
    ok = ok && babs(e) <= big(f.tol);
  }
  const active = s.filter((x) => x !== 0).length;
  ok = ok && active >= d.k;
  const vals = [...exps.values()];
  let worst = -Infinity;
  for (let q = 0; q < Math.min(vals.length, d.factors.length); q++) {
    const r = Number(babs(vals[q])) / Math.max(d.factors[q].tol, 1);
    if (r > worst) worst = r;
  }
  const exposures = {};
  for (const [k, v] of exps) exposures[k] = num(v);
  return { valid: ok, metric: worst, exposures, active, k: d.k };
}

export function compileHedgedWithin(inst) {
  const d = inst.data, N = d.factors[0].coef.length;
  const beg = newBEG(N, "E = sum_f lam_f * exposure_f^2 + mu * (active - k)^2");
  for (const f of d.factors) addSquareOfLinear(beg, f.coef, 0n, f.lambda ?? 1, false);
  addSquareOfLinear(beg, Array(N).fill(1), -big(d.k), d.mu ?? 1, true);
  return beg;
}

// --------------------------------------------------------------------------- lincomb (math)
// Exact rationals on BigInt, polynomials as Map(monomialKey -> rational).
const gcd = (a, b) => { a = babs(a); b = babs(b); while (b) [a, b] = [b, a % b]; return a; };
function Q(n, d = 1n) {
  n = big(n); d = big(d);
  if (d === 0n) throw new Error("zero denominator");
  if (d < 0n) { n = -n; d = -d; }
  const g = gcd(n, d) || 1n;
  return { n: n / g, d: d / g };
}
const qadd = (a, b) => Q(a.n * b.d + b.n * a.d, a.d * b.d);
const qmul = (a, b) => Q(a.n * b.n, a.d * b.d);
const qzero = (a) => a.n === 0n;

// monomial {x: 2, y: 1} -> sorted [[var, exp]] without zero exponents (Python key order)
const cmpStr = (a, b) => (a < b ? -1 : a > b ? 1 : 0);
function monoKey(mono) {
  return JSON.stringify(Object.entries(mono).filter(([, e]) => e).sort((a, b) => cmpStr(a[0], b[0]) || a[1] - b[1]));
}
const keyMono = (k) => JSON.parse(k);

export function poly(terms) {
  const out = new Map();
  for (const [num_, den, mono] of terms) {
    const k = monoKey(mono);
    out.set(k, qadd(out.get(k) ?? Q(0), Q(num_, den)));
  }
  for (const [k, v] of out) if (qzero(v)) out.delete(k);
  return out;
}
function padd(a, b, s = 1) {
  const out = new Map(a), S = Q(s);
  for (const [k, v] of b) out.set(k, qadd(out.get(k) ?? Q(0), qmul(S, v)));
  for (const [k, v] of out) if (qzero(v)) out.delete(k);
  return out;
}
function pmul(a, b) {
  const out = new Map();
  for (const [ka, va] of a) {
    for (const [kb, vb] of b) {
      const m = Object.fromEntries(keyMono(ka));
      for (const [v, e] of keyMono(kb)) m[v] = (m[v] ?? 0) + e;
      const k = monoKey(m);
      out.set(k, qadd(out.get(k) ?? Q(0), qmul(va, vb)));
    }
  }
  for (const [k, v] of out) if (qzero(v)) out.delete(k);
  return out;
}
function ppow(a, e) {
  let out = new Map([[monoKey({}), Q(1)]]);
  for (let q = 0; q < e; q++) out = pmul(out, a);
  return out;
}

export function lincombCoefficients(inst, trits) {
  const d = inst.data, D = d.digits, M = d.multipliers.length;
  const coeffs = [];
  let k = 0;
  for (let h = 0; h < d.hyps.length; h++) {
    const row = [];
    for (let m = 0; m < M; m++) {
      let c = 0n;
      for (let q = 0; q < D; q++) c += BigInt(trits[k + q]) * 3n ** BigInt(q);
      row.push(num(c));
      k += D;
    }
    coeffs.push(row);
  }
  return coeffs;
}

const side = (p) => padd(poly(p.lhs), poly(p.rhs), -1);

export function lincombResidual(inst, coeffs) {
  const d = inst.data;
  let r = ppow(side(d.goal), d.exp ?? 1);
  d.hyps.forEach((hyp, j) => {
    const hp = side(hyp);
    coeffs[j].forEach((c, m) => {
      if (big(c) !== 0n) r = padd(r, pmul(poly([[c, 1, d.multipliers[m]]]), hp), -1);
    });
  });
  return r;
}

export function checkLincomb(inst, trits) {
  const d = inst.data, need = d.hyps.length * d.multipliers.length * d.digits;
  if (trits.length !== need || !trits.every(isTrit)) return { valid: false, reason: "wrong length or non-trit", metric: null };
  const coeffs = lincombCoefficients(inst, trits);
  const r = lincombResidual(inst, coeffs);
  return { valid: r.size === 0, metric: r.size, coefficients: coeffs, residual_terms: r.size };
}

export function compileLincomb(inst) {
  const d = inst.data, Dg = d.digits;
  const n = d.hyps.length * d.multipliers.length * Dg;
  const base = ppow(side(d.goal), d.exp ?? 1);
  const contrib = [];
  for (const hyp of d.hyps) {
    const hp = side(hyp);
    for (const mono of d.multipliers) {
      const mp = pmul(poly([[1, 1, mono]]), hp);
      for (let q = 0; q < Dg; q++) {
        const f = Q(-(3n ** BigInt(q)));
        contrib.push(new Map([...mp].map(([k, v]) => [k, qmul(f, v)])));
      }
    }
  }
  const monos = new Set(base.keys());
  for (const c of contrib) for (const k of c.keys()) monos.add(k);
  let den = 1n;
  for (const p of [base, ...contrib]) for (const v of p.values()) den = (den * v.d) / gcd(den, v.d);
  const beg = newBEG(n, "E = den^2 * sum_m residual_m^2; zero iff exact certificate");
  const asInt = (v) => (v ? (v.n * den) / v.d : 0n); // exact: den clears every denominator
  for (const m of [...monos].sort()) {
    addSquareOfLinear(beg, contrib.map((c) => asInt(c.get(m))), asInt(base.get(m)), 1n, false);
  }
  return beg;
}

// --------------------------------------------------------------------------- dispatch
const CHECK = { noClashWithin: checkNoClashWithin, balancedWithin: checkBalancedWithin, hedgedWithin: checkHedgedWithin, lincomb: checkLincomb };
const COMPILE = { noClashWithin: compileNoClashWithin, balancedWithin: compileBalancedWithin, hedgedWithin: compileHedgedWithin, lincomb: compileLincomb };

export function nTrits(inst) {
  const d = inst.data;
  switch (inst.template) {
    case "noClashWithin": return d.n;
    case "balancedWithin": return d.loads.length;
    case "hedgedWithin": return d.factors[0].coef.length;
    default: return d.hyps.length * d.multipliers.length * d.digits;
  }
}
export const check = (inst, trits) => CHECK[inst.template](inst, trits);
export const compileBeg = (inst) => COMPILE[inst.template](inst);

// --------------------------------------------------------------------------- pretty printing
export function monoText(mono, order) {
  const ent = Object.entries(mono).filter(([, e]) => e);
  if (order) ent.sort((a, b) => order.indexOf(a[0]) - order.indexOf(b[0]));
  return ent.map(([v, e]) => (e === 1 ? v : `${v} ^ ${e}`)).join(" * ");
}

// [[num, den, mono], ...] -> "x * y - 2 * y + 1"
export function polyText(terms, order) {
  if (!terms.length) return "0";
  return terms.map(([n0, den, mono], i) => {
    const neg = n0 < 0, a = Math.abs(n0), m = monoText(mono, order);
    const c = den === 1 ? `${a}` : `${a}/${den}`;
    const body = m ? (c === "1" ? m : `${c} * ${m}`) : c;
    return i === 0 ? (neg ? `-${body}` : body) : `${neg ? " - " : " + "}${body}`;
  }).join("");
}

// Map polynomial (internal) -> text, for residuals
export function polyMapText(p, order) {
  const terms = [...p].map(([k, v]) => [Number(v.n), Number(v.d), Object.fromEntries(keyMono(k))]);
  return polyText(terms, order);
}

// --------------------------------------------------------------------------- Lean text
export function leanName(inst) {
  const raw = String(inst.id || "instance").replace(/[^A-Za-z0-9]+/g, "_").replace(/^_+|_+$/g, "");
  return /^[A-Za-z]/.test(raw) ? raw : `qtl_${raw}`;
}

const wrapList = (items, per = 12, indent = "    ") => {
  const rows = [];
  for (let i = 0; i < items.length; i += per) rows.push(items.slice(i, i + per).join(", "));
  return rows.length <= 1 ? `[${rows[0] ?? ""}]` : `[${rows.join(`,\n${indent}`)}]`;
};

export function linearCombination(inst, coeffs) {
  const d = inst.data, order = d.vars;
  const parts = [];
  d.hyps.forEach((hyp, j) => {
    coeffs[j].forEach((c0, m) => {
      const c = big(c0);
      if (c === 0n) return;
      const a = babs(c), mono = monoText(d.multipliers[m], order);
      const body = [a === 1n ? "" : `${a}`, mono, hyp.name].filter(Boolean).join(" * ");
      parts.push([c < 0n, body]);
    });
  });
  const e = d.exp ?? 1;
  const head = e === 1 ? "linear_combination" : `linear_combination (exp := ${e})`;
  if (!parts.length) return head;
  return `${head} ` + parts.map(([neg, b], i) => (i === 0 ? (neg ? `-${b}` : b) : `${neg ? " - " : " + "}${b}`)).join("");
}

// Import headers, the same as qflux/lean_emit.py (LINCOMB_IMPORTS brings linear_combination and the
// reals, which some Mathlib goals are stated over; tests/test_web.py compares them).
export const DECIDE_IMPORTS = "import QFlux.Basic";
export const LINCOMB_IMPORTS = "import Mathlib.Tactic.LinearCombination\nimport Mathlib.Data.Real.Basic";

// The theorem the kernel checks with `decide` (SPEC 6), or Mathlib's linear_combination for math.
export function leanTheorem(inst, trits, meta = {}) {
  const name = leanName(inst), d = inst.data;
  const src = meta.source ? `\n    Witness: ${meta.source}.` : "";
  const head = `/-! ${inst.id}\n    ${inst.title || ""}${src} -/\n`;
  const w = `[${trits.join(", ")}]`;
  if (inst.template === "noClashWithin") {
    const edges = wrapList(d.edges.map(([i, j, x]) => `(${i}, ${j}, ${x})`), 8);
    return `${DECIDE_IMPORTS}\n\n${head}\ndef ${name}_edges : List (Nat × Nat × Nat) :=\n  ${edges}\n\n` +
      `theorem ${name} :\n    ∃ c : List Int, QFlux.noClashWithin ${d.n} ${name}_edges ${d.budget} c = true :=\n  ⟨${w}, by decide⟩\n`;
  }
  if (inst.template === "balancedWithin") {
    const rows = d.loads.map((r) => wrapList(r.map(String), 12, "      "));
    return `${DECIDE_IMPORTS}\n\n${head}\ndef ${name}_loads : List (List Nat) :=\n  [${rows.join(",\n   ")}]\n\n` +
      `theorem ${name} :\n    ∃ p : List Int, QFlux.balancedWithin ${name}_loads ${d.tol} p = true :=\n  ⟨${w}, by decide⟩\n`;
  }
  if (inst.template === "hedgedWithin") {
    const fs = d.factors.map((f) => `(${wrapList(f.coef.map(String), 16, "      ")}, ${f.tol})`);
    return `${DECIDE_IMPORTS}\n\n${head}\n-- factors: ${d.factors.map((f) => f.name).join(", ")}\n` +
      `def ${name}_factors : List (List Int × Nat) :=\n  [${fs.join(",\n   ")}]\n\n` +
      `theorem ${name} :\n    ∃ s : List Int, QFlux.hedgedWithin ${name}_factors ${d.k} s = true :=\n  ⟨${w}, by decide⟩\n`;
  }
  // lincomb: Mathlib statement with the certificate decoded from the trits
  const coeffs = lincombCoefficients(inst, trits);
  const cert = linearCombination(inst, coeffs);
  const prov = inst.provenance || {};
  const srcText = prov.lean_source || "";
  const cut = srcText.indexOf(":= by");
  let stmt;
  if (cut >= 0) stmt = srcText.slice(0, cut + 5);
  else {
    const ring = d.ring || (d.field === "R" ? "ℝ" : "ℚ");
    const hyps = d.hyps.map((h) => `(${h.name} : ${polyText(h.lhs, d.vars)} = ${polyText(h.rhs, d.vars)})`).join(" ");
    stmt = `example {${d.vars.join(" ")} : ${ring}} ${hyps} :\n    ${polyText(d.goal.lhs, d.vars)} = ${polyText(d.goal.rhs, d.vars)} := by`;
  }
  return `${LINCOMB_IMPORTS}\n\n${head}\n${stmt}\n  ${cert}\n`;
}
