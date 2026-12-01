// Runs web/src/core.js (and optionally the engine) under node on a list of jobs, for
// tests/test_web.py to compare with qflux/core.py. Usage: node parity.mjs jobs.json out.json
// job: {path, trits: [[...], ...], solve?: opts}. BigInts are written as decimal strings.
import fs from "fs";
import * as core from "../src/core.js";
import * as engine from "../src/engine.js";

const [jobsFile, outFile] = process.argv.slice(2);
const jobs = JSON.parse(fs.readFileSync(jobsFile, "utf8"));
const big = (_k, v) => (typeof v === "bigint" ? v.toString() : v);
const out = [];
for (const job of jobs) {
  const inst = JSON.parse(fs.readFileSync(job.path, "utf8"));
  const r = { path: job.path };
  try {
    const beg = core.compileBeg(inst);
    r.n_trits = core.nTrits(inst);
    r.beg = core.begToJson(beg);
    r.checks = job.trits.map((t) => core.check(inst, t));
    r.energies = job.trits.map((t) => (t.length === r.n_trits ? core.begEnergy(beg, t) : null));
    // round trip through JSON, and the Lean text must render for the reference witness
    const back = core.begFromJson(JSON.parse(JSON.stringify(core.begToJson(beg), big)));
    r.roundtrip = job.trits.filter((t) => t.length === r.n_trits).every((t) => core.begEnergy(back, t) === core.begEnergy(beg, t));
    const w = inst.reference?.witness;
    if (w) r.lean = core.leanTheorem(inst, w, { source: "reference" });
    if (job.solve) {
      const s = engine.solve(inst, job.solve);
      r.solve = { trits: s.trits, energy: s.energy, valid: s.valid, metric: s.check.metric, tries: s.tries.length, slips: s.slips, tunnelled: s.tunnelled, trace_len: s.trace.length, sweeps: s.sweeps };
    }
  } catch (err) {
    r.error = String(err && err.stack || err);
  }
  out.push(r);
}
fs.writeFileSync(outFile, JSON.stringify(out, big));
