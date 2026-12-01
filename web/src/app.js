// Quantum LEAN, the browser app ("the link"). Everything runs here: the catalog and the
// instances are fetched from data/ beside the page, compiled and checked by core.js, and
// solved by the engine in a Web Worker. Every number on the page is read from those files
// or computed live; none is typed into this source.
import * as core from "./core.js";
import * as engine from "./engine.js";

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const QS = new URLSearchParams(location.search);
const TEST = QS.has("test");
const TEST_SWEEPS = 200;

// ------------------------------------------------------------------ formatting
const fmtInt = (x) => (x == null ? "–" : typeof x === "bigint" ? x.toLocaleString("en-US") : Number(x).toLocaleString("en-US", { maximumFractionDigits: 0 }));
function fmtNum(x, d = 3) {
  if (x == null || Number.isNaN(x)) return "–";
  if (typeof x === "bigint") return fmtInt(x);
  if (Number.isInteger(x)) return fmtInt(x);
  const a = Math.abs(x);
  if (a !== 0 && (a >= 1e7 || a < 1e-3)) return x.toExponential(2);
  return x.toLocaleString("en-US", { maximumFractionDigits: d });
}
const fmtPct = (x, d = 1) => `${(100 * x).toFixed(d)}%`;
function fmtE(x) { // exact energy (BigInt) with a short scientific hint when long
  if (x == null) return "–";
  const s = fmtInt(x);
  const n = Number(x);
  return Math.abs(n) >= 1e9 ? `${s} (${n.toExponential(2)})` : s;
}
const SUP = { "-": "⁻", 0: "⁰", 1: "¹", 2: "²", 3: "³", 4: "⁴", 5: "⁵", 6: "⁶", 7: "⁷", 8: "⁸", 9: "⁹" };
const pow10 = (k) => `10${String(k).split("").map((c) => SUP[c] ?? c).join("")}`;
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const tritVar = (t) => (t < 0 ? "var(--t-neg)" : t > 0 ? "var(--t-pos)" : "var(--t-zero)");

// ------------------------------------------------------------------ configuration (inputs, not results)
const DOMAIN_ORDER = ["telecom", "energy", "finance", "math"];
const DOMAIN_LABEL = { telecom: "Telecom", energy: "Energy", finance: "Finance", math: "Math" };
const DOMAIN_ICON = {
  telecom: '<path d="M3 9a10 10 0 0 1 14 0M6 12a6 6 0 0 1 8 0" fill="none" stroke="currentColor" stroke-width="1.6"/><circle cx="10" cy="15" r="1.6" fill="currentColor"/>',
  energy: '<path d="M11 2 4 11h5l-1 7 7-10h-5z" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/>',
  finance: '<path d="M3 16V9M8 16V4M13 16v-6M18 16V7" stroke="currentColor" stroke-width="2"/>',
  math: '<path d="M3 5h6M6 2v6M12 5h5M3 14l5 5M8 14l-5 5M12 15h5M12 18h5" stroke="currentColor" stroke-width="1.6"/>',
};
const icon = (d, s = 18) => `<svg width="${s}" height="${s}" viewBox="0 0 20 20" aria-hidden="true">${DOMAIN_ICON[d]}</svg>`;
// one or two dataset numbers quoted on the overview tiles: [path in stats.json, label]
const STAT_PICKS = {
  telecom: [["source.fingerprints_used", "Wi-Fi fingerprints"], ["source.waps", "access points"]],
  energy: [["uci.n_clients", "UCI meters"], ["bdg2.n_meter_columns", "BDG2 meters"]],
  finance: [["sources.price_rows", "daily price rows"], ["sources.price_tickers", "tickers"]],
  math: [["counts.declarations", "Mathlib declarations read"], ["counts.with_certificate", "with a certificate"]],
};
const PRESETS = {
  ideal: { trapped: 0, flux_noise: 0, readout: 0, reads: 1, spares: 0 },
  noisy: { trapped: 0.2, flux_noise: 0.02, readout: 0.1, reads: 1, spares: 0 },
  ft: { trapped: 0.2, flux_noise: 0.02, readout: 0.1, reads: 5, spares: 12 },
};
// The deck's six demos. Instance ids are preferences; if one is missing the first feasible
// instance of the domain is used instead (and the banner says which).
const DEMO = [
  { key: "telecom", domain: "telecom", id: "telecom/uji-b0-n24-near", title: "Telecom: Wi-Fi channels on real access points" },
  { key: "energy", domain: "energy", id: "energy/bdg2-panther-24x24h-medium", title: "Energy: three-phase balance for a day of real loads" },
  { key: "finance", domain: "finance", id: "finance/sp500-n24-dbs-k18-tol5", title: "Finance: a market-neutral book from S&P 500 betas" },
  { key: "math", domain: "math", id: "math/lct-l358-mathlib", title: "Math: a linear_combination certificate for a Mathlib goal" },
  { key: "faults", domain: "finance", id: "finance/sp500-n24-dbs-k18-tol5", title: "A noisy chip, then a fault-tolerant one",
    runs: [{ label: "Noisy chip", short: "noisy", device: PRESETS.noisy }, { label: "Fault-tolerant chip", short: "FT", device: PRESETS.ft }] },
  { key: "tunnelling", domain: "finance", id: "finance/sp500-n24-dbs-k18-tol5", title: "Tunnelling off",
    runs: [{ label: "Tunnelling on", short: "on", physics: "tunnelling" }, { label: "Tunnelling off (thermal only)", short: "off", physics: "thermal" }] },
];

// ------------------------------------------------------------------ state
const S = {
  catalog: null, byId: new Map(), stats: {}, domain: "telecom", entry: null, inst: null, beg: null, bstats: null,
  refEnergy: null, refCheck: null, run: null, runs: [], show: "chip", busy: false, compiled: false,
  opts: { physics: "tunnelling", sweeps: TEST ? TEST_SWEEPS : engine.DEFAULTS.sweeps, seed: engine.DEFAULTS.seed, device: { ...PRESETS.ideal } },
  demo: { on: false, step: 0, token: 0 }, cache: new Map(), layout: new Map(), loadToken: 0,
};
window.__qtl = { state: S, core, engine };

// ------------------------------------------------------------------ data loading
// dist/standalone.html carries the same data files inside the page (url -> file text, written by
// build.py byte for byte), so it also works from file:// and as a single published file.
const EMBED = (() => {
  const el = document.getElementById("qtl-data");
  if (!el) return null;
  try { return JSON.parse(el.textContent); } catch { return null; }
})();
async function getJSON(url) {
  if (EMBED && Object.prototype.hasOwnProperty.call(EMBED, url)) return JSON.parse(EMBED[url]);
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${url}: HTTP ${r.status}`);
  return r.json();
}
async function loadCatalog() {
  S.catalog = await getJSON("data/catalog.json");
  for (const d of S.catalog.domains) for (const e of d.instances) S.byId.set(e.id, { ...e, domain: d.domain });
  await Promise.all(S.catalog.domains.filter((d) => d.stats).map(async (d) => {
    try { S.stats[d.domain] = await getJSON(d.stats); } catch { S.stats[d.domain] = null; }
  }));
}
const domainOf = (k) => S.catalog.domains.find((d) => d.domain === k);
async function loadInstance(id) {
  if (S.cache.has(id)) return S.cache.get(id);
  const e = S.byId.get(id);
  const inst = await getJSON(e.file);
  S.cache.set(id, inst);
  return inst;
}
const pick = (o, path) => path.split(".").reduce((a, k) => (a && typeof a === "object" ? a[k] : undefined), o);

// ------------------------------------------------------------------ routing
function route() {
  const h = location.hash.replace(/^#\/?/, "");
  const m = /^demo(?:-(\d+))?$/.exec(h);
  $$(".nav a").forEach((a) => a.removeAttribute("aria-current"));
  if (!h) {
    showView("home");
    $('.nav a[data-route="home"]').setAttribute("aria-current", "page");
    endDemo(false);
    return;
  }
  showView("app");
  if (m) {
    $('.nav a[data-route="demo"]').setAttribute("aria-current", "page");
    const k = Math.min(DEMO.length, Math.max(1, Number(m[1] || 1)));
    startDemo(k);
    return;
  }
  $('.nav a[data-route="app"]').setAttribute("aria-current", "page");
  endDemo(false);
  if (DOMAIN_ORDER.includes(h) && (h !== S.domain || !S.inst)) selectDomain(h);
  else if (!S.inst) selectDomain(S.domain);
}
function showView(v) {
  $("#view-home").hidden = v !== "home";
  $("#view-app").hidden = v !== "app";
  if (v === "app") requestAnimationFrame(() => { drawData(); drawTrace(); });
}

// ------------------------------------------------------------------ overview
function renderHome() {
  const tiles = S.catalog.domains.map((d) => {
    const ins = d.instances, feas = ins.filter((e) => e.reference.feasible);
    // optimal is about the objective of a feasible instance; status INFEASIBLE records a proof
    // (CP-SAT or an exhaustive count) that no plan exists
    const provedOpt = feas.filter((e) => e.reference.optimal).length;
    const infeas = ins.filter((e) => !e.reference.feasible);
    const provedInf = infeas.filter((e) => e.reference.status === "INFEASIBLE").length;
    const nt = ins.map((e) => e.n_trits);
    const st = S.stats[d.domain];
    const picks = (STAT_PICKS[d.domain] || []).map(([p, l]) => [pick(st, p), l]).filter(([v]) => v != null);
    return `<div class="tile">
      <h3>${icon(d.domain, 20)} ${esc(DOMAIN_LABEL[d.domain] || d.domain)} ${d.fixture ? '<span class="badge fixture">fixture</span>' : ""}</h3>
      <p class="ds">${esc(d.pretty_name || d.dataset)}</p>
      <dl>
        <dt>instances</dt><dd>${fmtInt(ins.length)}</dd>
        <dt>feasible, proven optimal</dt><dd>${fmtInt(feas.length)}, ${fmtInt(provedOpt)}</dd>
        <dt>proven infeasible</dt><dd>${fmtInt(provedInf)}</dd>
        ${infeas.length > provedInf ? `<dt>no plan known</dt><dd>${fmtInt(infeas.length - provedInf)}</dd>` : ""}
        <dt>trits</dt><dd>${fmtInt(Math.min(...nt))}–${fmtInt(Math.max(...nt))}</dd>
        ${picks.map(([v, l]) => `<dt>${esc(l)}</dt><dd>${fmtNum(v)}</dd>`).join("")}
        <dt>licence</dt><dd>${esc((d.license || []).join(", ") || "–")}</dd>
      </dl>
      <a class="btn" href="#${esc(d.domain)}">Open ${esc(DOMAIN_LABEL[d.domain] || d.domain)} →</a>
    </div>`;
  });
  $("#tiles").innerHTML = tiles.join("");
  const all = [...S.byId.values()];
  const big = all.reduce((a, e) => (e.n_trits > a.n_trits ? e : a), all[0]);
  const real = S.catalog.domains.filter((d) => !d.fixture).length;
  $("#tiles-sub").textContent = `${fmtInt(all.length)} instances in ${fmtInt(S.catalog.domains.length)} domains${real < S.catalog.domains.length ? " (some are dev fixtures, marked)" : ""}. Every number below is read from the dataset files at load time.`;
  if (big) {
    const digits = Math.floor(big.n_trits * Math.log10(3));
    $("#hero-num").innerHTML = `<b>3<sup>${fmtInt(big.n_trits)}</sup> ≈ ${pow10(digits)}</b><span>candidate plans in ${esc(big.id)}</span>`;
  }
  $("#foot-data").textContent = `Data: ${S.catalog.domains.map((d) => d.dataset).join(", ")}.`;
  $("#phys-kt").textContent = `${fmtNum(engine.PHYS.kT * 1000)} mK`;
}

// ------------------------------------------------------------------ app: domain, instance
function renderTabs() {
  const q = $("#search").value.trim().toLowerCase();
  $("#tabs").innerHTML = S.catalog.domains.map((d) => {
    const n = d.instances.filter((e) => match(e, q)).length;
    return `<button class="tab" role="tab" type="button" data-d="${esc(d.domain)}" aria-selected="${d.domain === S.domain}">${icon(d.domain)} ${esc(DOMAIN_LABEL[d.domain] || d.domain)} <span class="ct">${fmtInt(n)}</span></button>`;
  }).join("");
}
const match = (e, q) => !q || e.id.toLowerCase().includes(q) || (e.title || "").toLowerCase().includes(q);
function renderSelect() {
  const d = domainOf(S.domain);
  const q = $("#search").value.trim().toLowerCase();
  const groups = new Map();
  for (const e of d.instances) {
    if (!match(e, q) && e.id !== S.entry?.id) continue;
    if (!groups.has(e.group)) groups.set(e.group, []);
    groups.get(e.group).push(e);
  }
  const opt = (e) => {
    const r = e.reference;
    const ref = r.feasible ? `ref ${fmtNum(r.value)}${r.optimal ? " (opt)" : ""}` : "infeasible";
    return `<option value="${esc(e.id)}"${e.id === S.entry?.id ? " selected" : ""}>${esc(e.rung)} · ${fmtInt(e.n_trits)} trits · ${esc(e.tol.label)} ${fmtNum(e.tol.value)} · ${ref}</option>`;
  };
  $("#inst-select").innerHTML = [...groups].map(([g, es]) => `<optgroup label="${esc(g)}">${es.map(opt).join("")}</optgroup>`).join("");
  const shown = [...groups.values()].reduce((s, a) => s + a.length, 0);
  $("#inst-count").textContent = `${fmtInt(shown)} of ${fmtInt(d.instances.length)}`;
}
function defaultInstance(domain) {
  const d = domainOf(domain);
  const pref = DEMO.find((x) => x.domain === domain && S.byId.has(x.id));
  if (pref) return pref.id;
  const feas = d.instances.filter((e) => e.reference.feasible);
  return (feas[0] || d.instances[0]).id;
}
async function selectDomain(domain, id) {
  if (!domainOf(domain)) return;
  S.domain = domain;
  renderTabs();
  await selectInstance(id || defaultInstance(domain));
}
async function selectInstance(id) {
  const tok = ++S.loadToken;
  cancelRun();
  S.entry = S.byId.get(id);
  S.domain = S.entry.domain;
  renderTabs();
  renderSelect();
  $("#inst-title").textContent = "Loading…";
  let inst;
  try { inst = await loadInstance(id); } catch (err) { $("#inst-title").textContent = `Could not load ${id}: ${err.message}`; return; }
  if (tok !== S.loadToken) return;
  S.inst = inst;
  S.beg = core.compileBeg(inst);
  S.bstats = core.begStats(S.beg);
  const w = inst.reference?.witness;
  S.refCheck = w ? core.check(inst, w) : null;
  S.refEnergy = w ? core.begEnergy(S.beg, w) : null;
  S.run = null; S.runs = []; S.compiled = false; S.show = "chip";
  renderInstanceHead();
  renderCompile(false);
  resetRunCard();
  renderCheck();
  renderLean();
  $("#card-compare").hidden = true;
  drawData();
}
function renderInstanceHead() {
  const inst = S.inst, e = S.entry, d = domainOf(S.domain), p = inst.provenance || {};
  const title = inst.title || inst.id, cut = title.indexOf("; ");
  $("#inst-title").textContent = cut > 0 ? title.slice(0, cut) : title;
  $("#inst-sub").hidden = cut < 0;
  $("#inst-sub").textContent = cut > 0 ? title.slice(cut + 2).replace(/^./, (c) => c.toUpperCase()) : "";
  $("#crumbs").textContent = `${DOMAIN_LABEL[S.domain] || S.domain} / ${d.dataset} / ${e.group} · ${e.rung}`;
  const lic = p.licence || p.license || (d.license || []).join(", ");
  $("#inst-prov").textContent = [p.source ? `Source: ${p.source}` : null, lic ? `licence ${lic}` : null, `${fmtInt(e.n_trits)} trits`].filter(Boolean).join(" · ");
  const badges = [`<span class="badge">${esc(inst.template)}</span>`];
  if (d.fixture) badges.push('<span class="badge fixture">dev fixture, not real data</span>');
  if (inst.reference?.witness) badges.push(`<div class="seg" role="group" aria-label="Colour the data by" id="seg-show" style="font-size:13px"><button type="button" data-v="chip" aria-pressed="${S.show === "chip"}">Chip</button><button type="button" data-v="ref" aria-pressed="${S.show === "ref"}">Reference</button></div>`);
  $("#data-badges").innerHTML = badges.join("");
  $("#data-head").textContent = { noClashWithin: "Access points and co-hearing", balancedWithin: "Metered loads", hedgedWithin: "Betas of the universe", lincomb: "Hypotheses and goal" }[inst.template] || "Real data";
}

// ------------------------------------------------------------------ controls
function readControls() {
  const o = S.opts;
  o.device.trapped = Number($("#in-trapped").value);
  o.device.flux_noise = Number($("#in-noise").value);
  o.device.readout = Number($("#in-readout").value);
  o.device.reads = Number($("#in-reads").value);
  o.device.spares = Math.max(0, Math.min(64, Math.round(Number($("#in-spares").value) || 0)));
  o.seed = Math.max(0, Math.round(Number($("#in-seed").value) || 0));
  o.sweeps = Math.max(50, Math.min(20000, Math.round(Number($("#in-sweeps").value) || engine.DEFAULTS.sweeps)));
  syncControls();
}
function syncControls() {
  const o = S.opts, d = o.device;
  $("#in-trapped").value = d.trapped; $("#in-noise").value = d.flux_noise; $("#in-readout").value = d.readout;
  $("#in-reads").value = String(d.reads); $("#in-spares").value = d.spares; $("#in-seed").value = o.seed; $("#in-sweeps").value = o.sweeps;
  $("#v-trapped").textContent = fmtPct(d.trapped, 0);
  $("#v-noise").textContent = d.flux_noise.toFixed(2);
  $("#v-readout").textContent = fmtPct(d.readout, 0);
  $$("#seg-physics button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.v === o.physics)));
  $("#val-physics").textContent = o.physics === "thermal" ? "A_q = 0" : `A_q = ${engine.PHYS.Aq}`;
  const preset = Object.entries(PRESETS).find(([, p]) => Object.keys(p).every((k) => p[k] === d[k]));
  $$("#seg-preset button").forEach((b) => b.setAttribute("aria-pressed", String(preset ? b.dataset.v === preset[0] : false)));
  $("#dev-sum").textContent = devText(d);
  const P = engine.PHYS, D = engine.DEFAULTS;
  const sch = LIVE.stat.beta0 ? ` This instance: β from ${fmtNum(LIVE.stat.beta0, 3)} to ${fmtNum(LIVE.stat.beta1, 3)}, read-out every ${fmtInt(LIVE.stat.check_every)} sweeps, pair hops ${fmtPct(LIVE.stat.pair_moves, 0)} of moves.` : ` β runs from ${D.beta0_factor}/median |ΔE| to ${D.beta1_factor}/smallest |coef|.`;
  $("#engine-hint").textContent = `${D.replicas} replicas, up to ${D.restarts} tries, ${D.candidates} read-outs checked at each of ${D.read_points} read-out points per try. U(s) = ${P.U0} K·s, kT = ${fmtNum(P.kT * 1000)} mK, E_q = ħω_p/7.2 = ${fmtNum(P.Eq * 1000, 1)} mK (ω_p/2π = ${P.plasmaGHz} GHz), A_q = ${P.Aq}.${sch}`;
}
function devText(d) {
  const ideal = !d.trapped && !d.flux_noise && !d.readout && d.reads === 1 && !d.spares;
  if (ideal) return "ideal";
  return [d.trapped ? `trapped ${fmtPct(d.trapped, 0)}` : null, d.flux_noise ? `σ ${d.flux_noise}` : null, d.readout ? `readout ${fmtPct(d.readout, 0)}` : null,
    d.reads > 1 ? `${d.reads} reads` : null, d.spares ? `${d.spares} spares` : null].filter(Boolean).join(" · ");
}
function bindControls() {
  $("#tabs").addEventListener("click", (ev) => {
    const b = ev.target.closest(".tab");
    if (!b) return;
    if (S.demo.on) location.hash = `#${b.dataset.d}`;
    else selectDomain(b.dataset.d);
  });
  $("#search").addEventListener("input", () => { renderTabs(); renderSelect(); });
  $("#inst-select").addEventListener("change", (ev) => { if (S.demo.on) endDemo(true); selectInstance(ev.target.value); });
  $("#seg-physics").addEventListener("click", (ev) => {
    const b = ev.target.closest("button"); if (!b) return;
    S.opts.physics = b.dataset.v; syncControls();
  });
  $("#seg-preset").addEventListener("click", (ev) => {
    const b = ev.target.closest("button"); if (!b) return;
    S.opts.device = { ...PRESETS[b.dataset.v] }; syncControls();
  });
  for (const id of ["#in-trapped", "#in-noise", "#in-readout", "#in-reads", "#in-spares", "#in-seed", "#in-sweeps"]) {
    $(id).addEventListener("input", readControls);
    $(id).addEventListener("change", readControls);
  }
  $("#data-badges").addEventListener("click", (ev) => {
    const b = ev.target.closest("#seg-show button"); if (!b) return;
    S.show = b.dataset.v;
    $$("#seg-show button").forEach((x) => x.setAttribute("aria-pressed", String(x.dataset.v === S.show)));
    drawData();
  });
  $("#btn-compile").addEventListener("click", () => { renderCompile(true); flash("#card-compile"); });
  const run = () => { if (S.demo.on) endDemo(true); runSingle(); };
  $("#btn-run").addEventListener("click", run);
  $("#run-top").addEventListener("click", run);
  $("#btn-check").addEventListener("click", () => { renderCheck(); flash("#card-check"); });
  $("#btn-lean").addEventListener("click", () => { renderLean(); flash("#card-lean"); });
  $("#btn-copy").addEventListener("click", copyLean);
  $("#demo-next").addEventListener("click", () => { location.hash = S.demo.step < DEMO.length ? `#demo-${S.demo.step + 1}` : "#app"; });
  $("#demo-back").addEventListener("click", () => { if (S.demo.step > 1) location.hash = `#demo-${S.demo.step - 1}`; });
  $("#demo-replay").addEventListener("click", () => startDemo(S.demo.step, true));
  $("#demo-exit").addEventListener("click", () => { location.hash = "#app"; });
}
function flash(sel) {
  const el = $(sel);
  el.classList.remove("flash"); void el.offsetWidth; el.classList.add("flash");
  if (!TEST && el.getBoundingClientRect().top > innerHeight) el.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

// ------------------------------------------------------------------ 1. compile
function renderCompile(show) {
  if (show) S.compiled = true;
  const pill = $("#compile-pill");
  if (!S.compiled) {
    pill.className = "pill idle"; pill.textContent = "not yet";
    $("#compile-body").className = "empty";
    $("#compile-body").textContent = "Press Compile to build the integer energy from the instance.";
    return;
  }
  const b = S.bstats, inst = S.inst;
  pill.className = "pill ok"; pill.textContent = `${fmtInt(b.terms)} terms`;
  const rows = [
    [fmtInt(b.n), "trits n"], [fmtInt(b.delta), "Δ (n²) terms"], [fmtInt(b.h), "h (n) terms"], [fmtInt(b.J), "J (nᵢnⱼ) pairs"], [fmtInt(b.K), "K (nᵢ²nⱼ²) pairs"],
    [fmtNum(b.medianAbs), "scale: median |coef|"], [fmtE(b.maxAbs), "max |coef|"], [fmtE(b.c0), "c₀"],
  ];
  let extra = "";
  if (S.refEnergy != null) extra += `<tr><td>E(reference witness)</td><td class="n">${fmtE(S.refEnergy)}</td></tr>`;
  if (S.run) extra += `<tr><td>E(chip answer)</td><td class="n">${fmtE(S.run.energy)}</td></tr>`;
  if (inst.template === "noClashWithin" && S.run) {
    const w = S.run.check.metric;
    extra += `<tr><td>E(chip) / 2 = clash weight</td><td class="n">${fmtE(S.run.energy / 2n)} ${BigInt(w) * 2n === S.run.energy ? '<span class="yes">✓</span>' : '<span class="no">✗</span>'}</td></tr>`;
  }
  $("#compile-body").className = "";
  $("#compile-body").innerHTML = `<div class="kv">${rows.map(([v, l]) => `<div><b>${v}</b><span>${esc(l)}</span></div>`).join("")}</div>
    <p class="caption mono" style="overflow-wrap:anywhere">${esc(S.beg.note)}</p>
    ${extra ? `<div class="scroll"><table class="t" style="margin-top:6px"><tbody>${extra}</tbody></table></div>` : ""}`;
}

// ------------------------------------------------------------------ 2. run (worker + live trace)
let worker = null, workerBroken = false, runSeq = 0;
function makeWorker() {
  const el = document.getElementById("qflux-worker-src");
  if (el) {
    const url = URL.createObjectURL(new Blob([el.textContent], { type: "text/javascript" }));
    return new Worker(url);
  }
  return new Worker("./engine.js", { type: "module" });
}
function cancelRun() {
  if (S.cancel) S.cancel();
  S.cancel = null;
}
function solveAsync(inst, opts, onEvent) {
  return new Promise((resolve, reject) => {
    const id = ++runSeq;
    const inline = () => setTimeout(() => {
      try { resolve(engine.solve(inst, opts, onEvent)); } catch (err) { reject(err); }
    }, 20);
    if (!worker && !workerBroken) { try { worker = makeWorker(); } catch { workerBroken = true; } }
    if (!worker) { inline(); return; }
    const w = worker;
    let heard = false;
    const done = () => { w.removeEventListener("message", onMsg); w.removeEventListener("error", onErr); S.cancel = null; };
    const onMsg = (ev) => {
      const m = ev.data;
      if (!m || m.id !== id) return;
      heard = true;
      if (m.type === "done") { done(); resolve(m.result); } else if (m.type === "error") { done(); reject(new Error(m.message)); } else onEvent(m);
    };
    const onErr = (ev) => {
      done();
      ev.preventDefault?.();
      try { w.terminate(); } catch { /* gone */ }
      worker = null;
      if (!heard) { workerBroken = true; inline(); } else reject(new Error("engine worker failed"));
    };
    w.addEventListener("message", onMsg);
    w.addEventListener("error", onErr);
    S.cancel = () => { done(); try { w.terminate(); } catch { /* gone */ } worker = null; reject(new Error("cancelled")); };
    w.postMessage({ cmd: "solve", id, inst, opts });
  });
}

// live display: events are queued and replayed at a steady rate so the trace draws visibly
const LIVE = { series: [], queue: [], raf: 0, drain: null, stat: {} };
window.__qtl.live = LIVE; // read by the end-to-end test
const SERIES_COLORS = ["--gold", "--cyan"];
function newSeries(label, k, short) {
  const s = { label, short: short || label, color: SERIES_COLORS[k % 2], points: [], tryStarts: [], min: Infinity, done: false, result: null, inst: S.inst };
  LIVE.series.push(s);
  return s;
}
function enqueue(series, ev) {
  LIVE.queue.push([series, ev]);
  if (!LIVE.raf) LIVE.raf = requestAnimationFrame(pump);
}
function pump() {
  LIVE.raf = 0;
  let budget = TEST ? Infinity : Math.max(40, Math.ceil((S.opts.sweeps || 2000) / 40));
  while (LIVE.queue.length && budget > 0) {
    const [s, ev] = LIVE.queue[0];
    if (ev.type === "progress") {
      if (!ev._i) { ev._i = 0; if (ev.sweep - ev.points.length === 0) s.tryStarts.push(s.points.length); }
      const take = Math.min(budget, ev.points.length - ev._i);
      for (let q = 0; q < take; q++) { const p = ev.points[ev._i + q]; s.points.push(p); if (p < s.min) s.min = p; }
      ev._i += take; budget -= take;
      if (ev._i < ev.points.length) break;
      LIVE.stat = { ...LIVE.stat, ...ev, label: s.label, series: s };
    } else if (ev.type === "try") {
      appendTry(s, ev);
    } else if (ev.type === "device") {
      Object.assign(LIVE.stat, { device: ev.device, scale: ev.scale, beta0: ev.beta0, beta1: ev.beta1, check_every: ev.check_every, pair_moves: ev.pair_moves });
      syncControls();
    } else if (ev.type === "done") {
      s.done = true;
    }
    LIVE.queue.shift();
  }
  drawTrace();
  renderLive();
  if (LIVE.queue.length) LIVE.raf = requestAnimationFrame(pump);
  else if (LIVE.drain) { const f = LIVE.drain; LIVE.drain = null; f(); }
}
const drained = () => new Promise((res) => { if (!LIVE.queue.length && !LIVE.raf) res(); else LIVE.drain = res; });

function resetRunCard() {
  LIVE.series = []; LIVE.queue = []; LIVE.stat = {};
  if (LIVE.raf) cancelAnimationFrame(LIVE.raf);
  LIVE.raf = 0; LIVE.drain = null;
  $("#trylog").innerHTML = "";
  const pill = $("#run-pill");
  pill.className = "pill idle"; pill.textContent = "idle";
  renderLive();
  drawTrace();
}
// The trace holds float64 energies (the engine's normalised energy times its scale); BEG energies
// are integers, so round for display. The exact energy of an answer is in the Check card.
function fmtTraceE(e) {
  const v = Math.round(Math.max(0, e));
  return v >= 1e7 ? v.toExponential(2) : fmtInt(v);
}
function renderLive() {
  const st = LIVE.stat, maxTries = engine.DEFAULTS.restarts;
  const curS = st.series || (LIVE.series.length ? LIVE.series[LIVE.series.length - 1] : null); // the run the other cells describe
  const best = curS ? curS.min : null;
  const cells = [
    [st.try ? `${st.try} / ${maxTries}` : "–", LIVE.series.length > 1 && curS ? `try, ${curS.short}` : "try"],
    [st.sweep ? `${fmtInt(st.sweep)} / ${fmtInt(st.sweeps)}` : "–", "sweep"],
    [st.s != null ? st.s.toFixed(2) : "–", "schedule s"],
    [st.v != null ? st.v.toExponential(2) : "–", "slip rate v(s)"],
    [st.slips != null ? fmtInt(st.slips) : "–", "slips"],
    [st.slips ? fmtPct(st.tunnelled / st.slips) : "–", "tunnelled (expected)"],
    [best != null && Number.isFinite(best) ? fmtTraceE(best) : "–", LIVE.series.length > 1 ? `lowest E, ${curS.short}` : "lowest E seen"],
  ];
  $("#livebar").innerHTML = cells.map(([v, l]) => `<div><b>${esc(v)}</b><span>${esc(l)}</span></div>`).join("");
  const leg = LIVE.series.map((s) => `<span><i class="line" style="background:var(${s.color})"></i>${esc(s.label)}</span>`);
  if (S.refEnergy != null) leg.push('<span><i class="line" style="background:var(--ok)"></i>E of the reference witness</span>');
  leg.push('<span><i class="line" style="background:var(--line-2)"></i>new try</span>');
  leg.push(`<span>E per sweep, ${LIVE.scale || "log"} scale</span>`);
  $("#trace-legend").innerHTML = LIVE.series.length ? leg.join("") : '<span>Best replica energy per sweep, log scale. Press Run chip.</span>';
}
function appendTry(s, ev) {
  const row = document.createElement("div");
  const label = LIVE.series.length > 1 ? `${s.short} ${ev.try}` : `try ${ev.try}`;
  const c = s.inst ? core.check(s.inst, ev.trits) : null; // re-checked here, in the template's units
  const res = c ? resultText(s.inst, c, true) : `metric ${fmtNum(ev.metric)}`;
  row.innerHTML = `<span>${esc(label)}</span><span title="${esc(ev.trits.join(" "))}">${esc(fmtInt(ev.sweeps))} sweeps · E ${esc(fmtE(ev.energy))} · ${esc(res)}</span><span class="${ev.valid ? "yes" : "no"}">${ev.valid ? "✓ valid" : "✗"}</span>`;
  $("#trylog").appendChild(row);
  $("#trylog").scrollTop = 1e9;
}

function optsFor(extra = {}) {
  const o = { ...S.opts, ...extra, device: { ...S.opts.device, ...(extra.device || {}) } };
  return { physics: o.physics, sweeps: o.sweeps, seed: o.seed, device: o.device };
}
async function runOnce(label, extra, k, short) {
  const series = newSeries(label, k, short);
  const opts = optsFor(extra);
  const t0 = performance.now();
  const res = await solveAsync(S.inst, opts, (ev) => enqueue(series, ev));
  enqueue(series, { type: "done" });
  await drained();
  res.wall = (performance.now() - t0) / 1000;
  series.result = res;
  return { label, opts, result: res };
}
function setBusy(b) {
  S.busy = b;
  document.body.dataset.busy = b ? "1" : "0";
  for (const id of ["#btn-run", "#run-top"]) $(id).disabled = b;
  const pill = $("#run-pill");
  if (b) { pill.className = "pill idle"; pill.textContent = "running…"; }
}
async function runSingle() {
  if (!S.inst) return;
  readControls();
  resetRunCard();
  renderCompile(true);
  setBusy(true);
  try {
    const r = await runOnce(S.opts.physics === "thermal" ? "chip (thermal only)" : "chip", {}, 0);
    S.runs = [r];
    finishRuns();
  } catch (err) {
    if (err.message !== "cancelled") { $("#run-pill").className = "pill bad"; $("#run-pill").textContent = "error"; $("#trylog").innerHTML = `<div class="err">${esc(err.message)}</div>`; }
  } finally { setBusy(false); }
}
function finishRuns() {
  const last = S.runs[S.runs.length - 1].result;
  S.run = last;
  S.show = "chip";
  $$("#seg-show button").forEach((x) => x.setAttribute("aria-pressed", String(x.dataset.v === "chip")));
  const pill = $("#run-pill");
  pill.className = `pill ${last.valid ? "ok" : "bad"}`;
  pill.textContent = last.valid ? `valid on try ${last.try}` : `no valid answer in ${last.tries.length} tries`;
  renderCompile(true);
  renderCheck();
  renderLean();
  renderCompare();
  drawData();
  $("#btn-check").disabled = false;
}

// energy trace (canvas, log10(1 + E))
function drawTrace() {
  const cv = $("#trace"), box = $("#fig-trace");
  if (!cv || box.offsetParent === null || box.clientWidth < 120) return;
  const dpr = window.devicePixelRatio || 1, W = box.clientWidth, H = box.clientHeight;
  cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr);
  const g = cv.getContext("2d");
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, W, H);
  const ink = css("--muted"), line = css("--line"), font = `12px ${css("--mono") || "monospace"}`;
  const L = 54, R = 10, T = 10, B = 24, w = W - L - R, h = H - T - B;
  const series = LIVE.series.filter((s) => s.points.length);
  const running = LIVE.series.some((s) => !s.done) || LIVE.queue.length > 0;
  let lo = Infinity, hi = -Infinity, longest = 0;
  for (const s of series) { for (const p of s.points) { const e = Math.max(0, p); if (e < lo) lo = e; if (e > hi) hi = e; } longest = Math.max(longest, s.points.length); }
  const xmax = series.length && !running ? Math.max(10, longest) : Math.max(S.opts.sweeps || 1, longest);
  const refE = S.refEnergy != null ? Number(S.refEnergy) : null;
  if (refE != null) { lo = Math.min(lo, refE); hi = Math.max(hi, refE); }
  if (!Number.isFinite(lo)) { lo = 0; hi = 1; }
  // log scale when the energies span decades, linear otherwise
  const logScale = (hi + 1) / (lo + 1) > 30;
  LIVE.scale = logScale ? "log" : "linear";
  const ly = logScale ? (e) => Math.log10(1 + Math.max(0, e)) : (e) => Math.max(0, e);
  let ymin, ymax, ticks;
  if (logScale) {
    ymin = Math.floor(ly(lo)); ymax = Math.max(ymin + 1, Math.ceil(ly(hi)));
    const st = Math.max(1, Math.ceil((ymax - ymin) / Math.max(2, Math.floor(h / 34))));
    ticks = []; for (let k = ymin; k <= ymax; k += st) ticks.push(k);
  } else {
    const pad = (hi - lo) * 0.08 || Math.max(1, hi * 0.05);
    ymin = Math.max(0, lo - pad); ymax = hi + pad;
    ticks = axisTicks(ymin, ymax, Math.max(2, Math.floor(h / 40)));
  }
  const refY = refE != null ? ly(refE) : null;
  const X = (i) => L + (i / Math.max(1, xmax - 1)) * w, Y = (y) => T + h - ((y - ymin) / (ymax - ymin)) * h;
  const tickText = (v) => (logScale ? (v === 0 ? "0" : pow10(v)) : Math.abs(v) >= 1e5 ? v.toExponential(1) : fmtNum(v, 1));
  g.font = font; g.fillStyle = ink; g.strokeStyle = line; g.lineWidth = 1;
  for (const k of ticks) {
    g.beginPath(); g.moveTo(L, Y(k) + 0.5); g.lineTo(L + w, Y(k) + 0.5); g.stroke();
    g.textAlign = "right"; g.textBaseline = "middle"; g.fillText(tickText(k), L - 6, Y(k));
  }
  g.textAlign = "center"; g.textBaseline = "top";
  const xt = Math.max(1, Math.round(xmax / 4));
  for (let i = 0; i <= xmax; i += xt) g.fillText(fmtInt(i), Math.min(L + w - 14, X(i)), T + h + 6);
  if (!series.length) {
    g.textAlign = "center"; g.textBaseline = "middle";
    g.fillText("E (log scale) per sweep appears here", L + w / 2, T + h / 2);
    return;
  }
  g.setLineDash([3, 4]); g.strokeStyle = css("--line-2");
  for (const s of series) for (const t of s.tryStarts.slice(1)) { g.beginPath(); g.moveTo(X(t), T); g.lineTo(X(t), T + h); g.stroke(); }
  g.setLineDash([]);
  if (refY != null) {
    g.strokeStyle = css("--ok"); g.lineWidth = 1.2; g.setLineDash([6, 4]);
    g.beginPath(); g.moveTo(L, Y(refY)); g.lineTo(L + w, Y(refY)); g.stroke(); g.setLineDash([]);
  }
  for (const s of series) {
    g.strokeStyle = css(s.color); g.lineWidth = 1.6; g.beginPath();
    const n = s.points.length, stride = Math.max(1, Math.floor(n / (w * 1.5)));
    for (let i = 0; i < n; i += stride) {
      let y = ly(s.points[i]);
      for (let q = i + 1; q < Math.min(n, i + stride); q++) y = Math.min(y, ly(s.points[q]));
      if (i === 0) g.moveTo(X(i), Y(y)); else g.lineTo(X(i), Y(y));
    }
    g.stroke();
  }
}

// ------------------------------------------------------------------ 3. check
// What the reference value is: a proven optimum only when the dataset says so.
function refWords(ref) {
  if (ref?.optimal) return "proven optimum";
  return ref?.lower_bound != null ? `best known value (lower bound ${fmtNum(ref.lower_bound)})` : "best known value";
}
// hedgedWithin: which limits a book breaks. core.check's metric divides by max(tol, 1), so it
// is not a pass threshold (a zero-tolerance factor at |exposure| 1 gives metric 1 and fails).
function hedgedSummary(inst, c) {
  const d = inst.data;
  const rows = d.factors.map((f) => { const e = Math.abs(Number(c.exposures[f.name])); return { name: f.name, e, tol: f.tol, ok: e <= f.tol }; });
  const bad = rows.filter((r) => !r.ok).sort((a, b) => (b.e - b.tol) - (a.e - a.tol) || b.e - a.e);
  const openOk = c.active >= c.k;
  const broken = bad.length + (openOk ? 0 : 1);
  let binding;
  if (bad.length) binding = `${bad[0].name} |${fmtInt(bad[0].e)}| > ${fmtInt(bad[0].tol)}`;
  else if (!openOk) binding = `open positions ${fmtInt(c.active)} < ${fmtInt(c.k)}`;
  else {
    const tight = rows.reduce((a, r) => ((r.tol ? r.e / r.tol : 0) > (a.tol ? a.e / a.tol : 0) ? r : a), rows[0]);
    binding = `tightest: ${tight.name} |${fmtInt(tight.e)}| ≤ ${fmtInt(tight.tol)}`;
  }
  return { broken, total: rows.length + 1, binding, openOk };
}
// One line describing a checker result in the units of its template.
function resultText(inst, c, short = false) {
  if (!c || c.metric == null) return c?.reason || "–";
  const d = inst.data;
  switch (inst.template) {
    case "noClashWithin": return short ? `weight ${fmtInt(c.metric)}` : `same-channel weight ${fmtInt(c.metric)} (budget ${fmtInt(d.budget)})`;
    case "balancedWithin": return short ? `spread ${fmtInt(c.metric)} W` : `worst hourly spread ${fmtInt(c.metric)} W (tol ${fmtInt(d.tol)} W)`;
    case "hedgedWithin": {
      const h = hedgedSummary(inst, c);
      if (short) return h.broken ? `${fmtInt(h.broken)} limit${h.broken > 1 ? "s" : ""} broken` : "all limits met";
      return h.broken ? `${fmtInt(h.broken)} of ${fmtInt(h.total)} limits broken, worst ${h.binding}` : `all ${fmtInt(h.total)} limits met (${h.binding})`;
    }
    default: return short ? `residual ${fmtInt(c.metric)}` : `${fmtInt(c.metric)} residual terms`;
  }
}
function constraintRows(inst, c) {
  // [label, value, ok?] rows of one checker result
  if (!c || c.metric == null) return [["shape", c?.reason || "–", false]];
  const d = inst.data;
  switch (inst.template) {
    case "noClashWithin":
      return [["same-channel weight", `${fmtInt(c.metric)} ≤ ${fmtInt(d.budget)}`, c.valid], ["clashing edges", fmtInt(c.clashing_edges), null]];
    case "balancedWithin": {
      const t = inst.provenance?.times?.[c.worst_t];
      return [["worst spread (W)", `${fmtInt(c.metric)} ≤ ${fmtInt(d.tol)}`, c.valid], ["worst hour", t ? t.replace("T", " ") : `t = ${c.worst_t}`, null]];
    }
    case "hedgedWithin":
      return [...d.factors.map((f) => [`${f.name} exposure`, `|${fmtInt(c.exposures[f.name])}| ≤ ${fmtInt(f.tol)}`, Math.abs(c.exposures[f.name]) <= f.tol]),
        ["open positions", `${fmtInt(c.active)} ≥ ${fmtInt(c.k)}`, c.active >= c.k]];
    default:
      return [["residual terms", `${fmtInt(c.metric)} = 0`, c.valid], ["coefficients", core.linearCombination(inst, c.coefficients).replace(/^linear_combination( \(exp := \d+\))? ?/, "") || "0", null]];
  }
}
function renderCheck() {
  const inst = S.inst, body = $("#check-body"), pill = $("#check-pill");
  if (!inst) return;
  const ref = inst.reference || {};
  const refRows = [];
  refRows.push(["status", `${ref.status || (ref.feasible ? "FEASIBLE" : "INFEASIBLE")}${ref.feasible && ref.optimal ? " · proven optimal" : ref.feasible ? " · not proven optimal" : ""}`]);
  refRows.push(["method", ref.method || "–"]);
  if (ref.value != null) refRows.push(["reference value", fmtNum(ref.value)]);
  if (ref.lower_bound != null) refRows.push(["lower bound", fmtNum(ref.lower_bound)]);
  if (ref.seconds != null) refRows.push(["solver time", `${fmtNum(ref.seconds, 2)} s`]);
  for (const [k, b] of Object.entries(ref.baselines || {})) if (b && b.metric != null) refRows.push([`baseline: ${k.replace("_", " ")}`, fmtNum(b.metric)]);
  const objective = ref.objective ? `<p class="caption">${esc(ref.objective)}</p>` : "";
  if (!S.run) {
    pill.className = "pill idle"; pill.textContent = "no answer yet";
    body.className = "";
    body.innerHTML = `<p class="empty" style="padding:4px 0 10px">Run the chip, then check its answer. The dataset's reference:</p>
      <div class="scroll"><table class="t"><tbody>${refRows.map(([a, b]) => `<tr><td>${esc(a)}</td><td class="n">${esc(b)}</td></tr>`).join("")}</tbody></table></div>${objective}`;
    return;
  }
  const c = core.check(inst, S.run.trits); // re-checked here, on the main thread
  const ok = c.valid;
  pill.className = `pill ${ok ? "ok" : "bad"}`;
  pill.textContent = ok ? "Valid" : inst.template === "noClashWithin" ? "Over budget" : inst.template === "balancedWithin" ? "Over tolerance" : "Not valid";
  pill.dataset.valid = String(ok);
  let delta = "";
  if (c.metric == null) {
    delta = `<div class="delta bad">✗</div><div>${esc(c.reason || "rejected")}</div>`;
  } else if ((inst.template === "noClashWithin" || inst.template === "balancedWithin") && ref.value != null) {
    const dv = c.metric - ref.value;
    delta = `<div class="delta ${ok ? "ok" : "bad"}">${dv > 0 ? "+" : ""}${fmtInt(dv)}</div><div>${dv === 0 ? "equal to" : dv > 0 ? "over" : "under"} the reference ${esc(refWords(ref))} (${fmtInt(ref.value)}, ${esc(ref.method || "reference")}); ${esc(resultText(inst, c))}</div>`;
  } else if (inst.template === "lincomb") {
    delta = `<div class="delta ${ok ? "ok" : "bad"}">${fmtInt(c.metric)}</div><div>residual terms: ${ok ? "an exact certificate" : "not a certificate"}</div>`;
  } else if (inst.template === "hedgedWithin") {
    const h = hedgedSummary(inst, c);
    delta = `<div class="delta ${ok ? "ok" : "bad"}">${fmtInt(h.broken)}</div><div>limits broken, of ${fmtInt(h.total)} (${fmtInt(h.total - 1)} factor limits and at least ${fmtInt(c.k)} open); ${h.broken ? "worst" : "all met;"} ${esc(h.binding)}.` +
      ` <span class="muted">core metric, worst |exposure| / max(tol, 1): ${esc(fmtNum(c.metric, 2))} (not a pass threshold: a zero-tolerance factor fails at any non-zero exposure).</span></div>`;
  } else {
    delta = `<div class="delta ${ok ? "ok" : "bad"}">${esc(fmtNum(c.metric, 2))}</div><div>${esc(resultText(inst, c))}</div>`;
  }
  const chipRows = constraintRows(inst, c), rc = S.refCheck, refC = rc ? constraintRows(inst, rc) : null;
  const mark = (v) => (v === true ? '<span class="yes">✓</span>' : v === false ? '<span class="no">✗</span>' : "");
  const tbl = chipRows.map(([l, v, o], i) => `<tr><td>${esc(l)}</td><td class="n">${esc(v)} ${mark(o)}</td><td class="n">${refC ? `${esc(refC[i]?.[1] ?? "")} ${mark(refC[i]?.[2])}` : "–"}</td></tr>`).join("");
  body.className = "";
  body.innerHTML = `<div class="verdict">${delta}</div>
    <div class="scroll"><table class="t"><thead><tr><th>constraint</th><th class="n">chip (try ${S.run.try})</th><th class="n">reference witness</th></tr></thead><tbody>${tbl}
    <tr><td>exact energy E</td><td class="n">${esc(fmtE(core.begEnergy(S.beg, S.run.trits)))}</td><td class="n">${esc(fmtE(S.refEnergy))}</td></tr></tbody></table></div>
    <details style="margin-top:10px"><summary class="muted" style="cursor:pointer">Reference from the dataset</summary>
    <div class="scroll"><table class="t"><tbody>${refRows.map(([a, b]) => `<tr><td>${esc(a)}</td><td class="n">${esc(b)}</td></tr>`).join("")}</tbody></table></div>${objective}${ref.proof ? `<p class="caption">${esc(ref.proof)}</p>` : ""}</details>`;
}

// ------------------------------------------------------------------ 4. Lean
function leanTarget() {
  if (S.run) return { trits: S.run.trits, valid: S.run.valid, source: `simulated fluxon chip, seed ${S.run.seed}, try ${S.run.try}, ${S.run.physics}` };
  const w = S.inst?.reference?.witness;
  if (w) return { trits: w, valid: S.refCheck?.valid, source: `the dataset's reference witness (${S.inst.reference.method})` };
  return null;
}
function renderLean() {
  const inst = S.inst;
  if (!inst) return;
  const tg = leanTarget();
  $("#lean-badge").textContent = inst.template === "lincomb" ? "Mathlib: linear_combination" : "kernel: decide";
  if (!tg) {
    $("#lean-note").textContent = "No witness yet: run the chip. (This instance is infeasible, so no witness exists in the dataset.)";
    $("#lean-code").textContent = "";
    return;
  }
  const text = core.leanTheorem(inst, tg.trits, { source: tg.source });
  const n = text.split("\n").length;
  $("#lean-note").innerHTML = `${S.run ? "The chip's witness" : "Reference witness (run the chip to use its answer)"}: ${tg.valid ? '<span class="yes">the exact checker accepts it</span>, so the kernel should accept this theorem (Lean itself does not run in this page)' : '<span class="no">the checker rejects it</span>, so this theorem is false and the kernel would refuse it'}. ${fmtInt(n)} lines.`;
  $("#lean-code").textContent = text;
}
async function copyLean() {
  const text = $("#lean-code").textContent, btn = $("#btn-copy");
  let ok = false;
  try { await navigator.clipboard.writeText(text); ok = true; } catch {
    try {
      const ta = document.createElement("textarea");
      ta.value = text; ta.setAttribute("readonly", ""); ta.style.position = "fixed"; ta.style.opacity = "0";
      document.body.appendChild(ta); ta.select(); ok = document.execCommand("copy"); ta.remove();
    } catch { ok = false; }
  }
  btn.textContent = ok ? "Copied" : "Select and copy";
  if (!ok) { const r = document.createRange(); r.selectNodeContents($("#lean-code")); const s = getSelection(); s.removeAllRanges(); s.addRange(r); }
  setTimeout(() => { btn.textContent = "Copy"; }, 1800);
}

// ------------------------------------------------------------------ comparisons (demo steps 5, 6)
function outcome(r) {
  return r.valid ? `valid on try ${r.try} of ${r.tries.length}` : `no valid answer in ${r.tries.length} tries`;
}
function renderCompare() {
  const card = $("#card-compare");
  if (S.runs.length < 2) { card.hidden = true; return; }
  card.hidden = false;
  $("#cmp-grid").innerHTML = S.runs.map((r, k) => {
    const x = r.result, d = x.device;
    return `<div class="cmp"><h3><i style="background:var(${SERIES_COLORS[k % 2]})"></i>${esc(r.label)} <span class="pill ${x.valid ? "ok" : "bad"}">${x.valid ? "Valid" : "Not valid"}</span></h3><dl>
      <dt>outcome</dt><dd>${esc(outcome(x))}</dd>
      <dt>checker</dt><dd>${esc(resultText(S.inst, x.check))}</dd>
      <dt>exact energy E</dt><dd>${esc(fmtE(x.energy))}</dd>
      <dt>physics</dt><dd>${esc(x.physics)}</dd>
      <dt>device</dt><dd>${esc(devText(r.opts.device))}</dd>
      <dt>loops trapped (physical)</dt><dd>${fmtInt(d.trapped_physical)} of ${fmtInt(d.physical_loops)}</dd>
      <dt>flagged by self-test / remapped to spares</dt><dd>${fmtInt(d.flagged)} / ${fmtInt(d.remapped)}</dd>
      <dt>still trapped after remap (of ${fmtInt(S.bstats.n)} used)</dt><dd>${fmtInt(d.trapped)}</dd>
      <dt>sweeps run</dt><dd>${fmtInt(x.sweeps)}</dd>
      <dt>slips per sweep</dt><dd>${esc(fmtNum(x.sweeps ? x.slips / x.sweeps : 0, 1))} (${fmtInt(x.slips)} in all)</dd>
      <dt>tunnelled (expected)</dt><dd>${fmtPct(x.tunnelled_fraction)}</dd>
      <dt>read-out errors after vote</dt><dd>${fmtInt(d.vote?.voted_errors ?? 0)} of ${fmtInt(d.vote?.values ?? 0)}</dd>
    </dl></div>`;
  }).join("");
}

// ------------------------------------------------------------------ data figures
function currentTrits() {
  if (S.show === "ref" && S.inst?.reference?.witness) return { t: S.inst.reference.witness, who: "reference witness" };
  if (S.run) return { t: S.run.trits, who: "chip answer" };
  return null;
}
const tm = (k) => S.inst?.trit_meaning?.[String(k)] ?? String(k);
function legendTrits(extra = "") {
  return [-1, 0, 1].map((k) => `<span><i style="background:${tritVar(k)}"></i>${esc(tm(k))}</span>`).join("") + extra;
}
let figRO = null;
function drawData() {
  const box = $("#fig-data");
  if (!box || !S.inst || box.offsetParent === null) return;
  if (!figRO) {
    let pending = 0;
    figRO = new ResizeObserver(() => { if (!pending) pending = requestAnimationFrame(() => { pending = 0; drawData(); drawTrace(); }); });
    figRO.observe(box); figRO.observe($("#fig-trace"));
  }
  const t = S.inst.template;
  if (t !== "lincomb" && (box.clientWidth < 160 || box.clientHeight < 160)) return;
  box.classList.toggle("htmlfig", t === "lincomb");
  box.style.minHeight = t === "lincomb" ? "0" : "";
  try {
    if (t === "noClashWithin") drawTelecom(box);
    else if (t === "balancedWithin") drawEnergy(box);
    else if (t === "hedgedWithin") drawFinance(box);
    else drawMath(box);
  } catch (err) {
    box.innerHTML = `<p class="err">Could not draw this instance: ${esc(err.message)}</p>`;
  }
}

function telecomLayout(inst) {
  if (S.layout.has(inst.id)) return S.layout.get(inst.id);
  const n = inst.data.n, nodes = inst.nodes;
  let ax = [], ay = [];
  const real = Array.isArray(nodes) && nodes.length === n && nodes.every((p) => Number.isFinite(p.x) && Number.isFinite(p.y));
  if (real) {
    const xs = nodes.map((p) => p.x), ys = nodes.map((p) => p.y);
    const x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(...ys), y1 = Math.max(...ys);
    const rank = (v) => { const o = v.map((x, i) => [x, i]).sort((a, b) => a[0] - b[0] || a[1] - b[1]), r = Array(n); o.forEach(([, i], k) => { r[i] = k / Math.max(1, n - 1); }); return r; };
    const rx = rank(xs), ry = rank(ys);
    // 35% true position, 65% rank: keeps the floor plan's order but spreads co-located APs
    ax = xs.map((x, i) => 0.08 + 0.84 * (0.35 * (x - x0) / Math.max(1e-9, x1 - x0) + 0.65 * rx[i]));
    ay = ys.map((y, i) => 0.92 - 0.84 * (0.35 * (y - y0) / Math.max(1e-9, y1 - y0) + 0.65 * ry[i]));
  } else {
    for (let i = 0; i < n; i++) { ax.push(0.5 + 0.42 * Math.cos(2 * Math.PI * i / n)); ay.push(0.5 + 0.42 * Math.sin(2 * Math.PI * i / n)); }
  }
  // deterministic relaxation: stay near the measured position, but do not overlap
  const px = ax.map((x, i) => x + 0.01 * Math.cos(i * 2.399)), py = ay.map((y, i) => y + 0.01 * Math.sin(i * 2.399));
  const r0 = Math.min(0.11, 0.9 / Math.sqrt(n));
  for (let it = 0; it < 260; it++) {
    for (let i = 0; i < n; i++) for (let j = i + 1; j < n; j++) {
      const dx = px[j] - px[i], dy = py[j] - py[i], d = Math.hypot(dx, dy) || 1e-6;
      if (d < r0) { const f = (r0 - d) / d * 0.5; px[i] -= dx * f; py[i] -= dy * f; px[j] += dx * f; py[j] += dy * f; }
    }
    for (let i = 0; i < n; i++) { px[i] += 0.06 * (ax[i] - px[i]); py[i] += 0.06 * (ay[i] - py[i]); }
  }
  const xs = px, ys = py, mnx = Math.min(...xs), mxx = Math.max(...xs), mny = Math.min(...ys), mxy = Math.max(...ys);
  const out = { real, x: xs.map((x) => (x - mnx) / Math.max(1e-9, mxx - mnx)), y: ys.map((y) => (y - mny) / Math.max(1e-9, mxy - mny)) };
  S.layout.set(inst.id, out);
  return out;
}
function drawTelecom(box) {
  const inst = S.inst, d = inst.data, W = box.clientWidth, H = box.clientHeight, lay = telecomLayout(inst);
  const m = 22, X = (i) => m + lay.x[i] * (W - 2 * m), Y = (i) => m + lay.y[i] * (H - 2 * m);
  const cur = currentTrits(), t = cur?.t;
  const deg = Array(d.n).fill(0);
  for (const [i, j, w] of d.edges) { deg[i] += w; deg[j] += w; }
  const maxDeg = Math.max(1, ...deg);
  const edges = d.edges.map(([i, j, w]) => {
    const clash = t && t[i] === t[j];
    const col = t ? (clash ? "var(--clash)" : "var(--line)") : "var(--line-2)";
    const op = t ? (clash ? 0.95 : 0.7) : 0.8;
    return `<line x1="${X(i).toFixed(1)}" y1="${Y(i).toFixed(1)}" x2="${X(j).toFixed(1)}" y2="${Y(j).toFixed(1)}" stroke="${col}" stroke-width="${(0.5 + (clash ? 0.7 : 0.35) * w).toFixed(2)}" stroke-opacity="${op}"/>`;
  });
  const r = Math.max(5, Math.min(11, Math.sqrt((W * H) / d.n) / 7));
  const nodes = Array.from({ length: d.n }, (_, i) => {
    const node = inst.nodes?.[i];
    const name = node?.wap ? `${node.wap}${node.median_rssi_dbm != null ? `, median ${node.median_rssi_dbm} dBm` : ""}${node.home_floor != null ? `, floor ${node.home_floor}` : ""}` : `loop ${i}`;
    const fill = t ? tritVar(t[i]) : "var(--panel)";
    const rr = r * (0.75 + 0.45 * deg[i] / maxDeg);
    return `<circle cx="${X(i).toFixed(1)}" cy="${Y(i).toFixed(1)}" r="${rr.toFixed(1)}" fill="${fill}" stroke="var(--ink)" stroke-opacity="0.55" stroke-width="1"><title>${esc(name)}${t ? ` · ${esc(tm(t[i]))}` : ""}</title></circle>`;
  });
  box.innerHTML = `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" aria-hidden="true">${edges.join("")}${nodes.join("")}</svg>`;
  const tw = d.edges.reduce((s, e) => s + e[2], 0);
  const g = inst.graph || {};
  const clash = t ? core.check(inst, t) : null;
  $("#data-legend").innerHTML = legendTrits(t ? `<span><i class="line" style="background:var(--clash)"></i>same channel (${fmtInt(clash.clashing_edges)} edges, weight ${fmtInt(clash.metric)})</span>` : '<span><i class="line" style="background:var(--line-2)"></i>heard together</span>');
  $("#data-caption").textContent = `${fmtInt(d.n)} access points, ${fmtInt(d.edges.length)} co-hearing edges of total weight ${fmtInt(tw)}; budget ${fmtInt(d.budget)}.` +
    (g.max_clique_size ? ` Largest clique: ${fmtInt(g.max_clique_size)} APs, so at least ${fmtInt(g.clique_min_same_channel_pairs)} same-channel pairs on three channels.` : "") +
    (lay.real ? " Positions follow the order of each AP's mean fingerprint coordinates (blended with rank so co-located APs separate)." : " Circular layout.") +
    (cur ? ` Colours: ${cur.who}.` : "");
}

function axisTicks(lo, hi, n) {
  const span = hi - lo || 1, raw = span / n, p = 10 ** Math.floor(Math.log10(raw));
  const st = [1, 2, 2.5, 5, 10].map((k) => k * p).find((k) => span / k <= n) || 10 * p;
  const out = [];
  for (let v = Math.ceil(lo / st) * st; v <= hi + 1e-9; v += st) out.push(v);
  return out;
}
const kW = (w) => (Math.abs(w) >= 1e6 ? `${fmtNum(w / 1e6, 1)} MW` : Math.abs(w) >= 1e3 ? `${fmtNum(w / 1e3, 0)} kW` : `${fmtNum(w)} W`);

function drawEnergy(box) {
  const inst = S.inst, L = inst.data.loads, N = L.length, T = L[0].length, W = box.clientWidth, H = box.clientHeight;
  const cur = currentTrits(), t = cur?.t, tol = inst.data.tol, ref = inst.reference || {};
  const parts = [];
  const ml = 54, mr = 12;
  if (T > 1) {
    // top: load curves per building; bottom: hourly spread between phases
    const h1 = Math.round(H * 0.56), top = 10, b1 = top + h1, h2 = H - h1 - 64, top2 = b1 + 30, b2 = top2 + h2;
    const xmax = T - 1, X = (k) => ml + (k / Math.max(1, xmax)) * (W - ml - mr);
    const ymax = Math.max(...L.flat());
    const Y = (v) => b1 - (v / ymax) * (h1 - 6);
    for (const v of axisTicks(0, ymax, 4)) parts.push(`<line x1="${ml}" x2="${W - mr}" y1="${Y(v)}" y2="${Y(v)}" stroke="var(--line)"/><text x="${ml - 6}" y="${Y(v) + 4}" text-anchor="end">${esc(kW(v))}</text>`);
    L.forEach((row, i) => {
      const col = t ? tritVar(t[i]) : "var(--ink-2)";
      const pts = row.map((v, k) => `${X(k).toFixed(1)},${Y(v).toFixed(1)}`).join(" ");
      parts.push(`<polyline points="${pts}" fill="none" stroke="${col}" stroke-width="1.3" stroke-opacity="${t ? 0.9 : 0.6}"><title>${esc(inst.provenance?.rows?.[i] ?? `load ${i}`)}${t ? ` · ${esc(tm(t[i]))}` : ""}</title></polyline>`);
    });
    // spreads
    let spread = null;
    if (t) {
      const [A, Bp, C] = core.phaseLoads(L, t);
      spread = A.map((a, k) => { const v = [Number(a), Number(Bp[k]), Number(C[k])]; return Math.max(...v) - Math.min(...v); });
    }
    const smax = Math.max(tol, ref.value || 0, ...(spread || [0])) * 1.08 || 1;
    const Y2 = (v) => b2 - (v / smax) * h2;
    const bw = Math.max(2, (W - ml - mr) / T * 0.62);
    if (spread) spread.forEach((v, k) => parts.push(`<rect x="${(X(k) - bw / 2).toFixed(1)}" y="${Y2(v).toFixed(1)}" width="${bw.toFixed(1)}" height="${(b2 - Y2(v)).toFixed(1)}" fill="${v <= tol ? "var(--cyan)" : "var(--clash)"}" fill-opacity="0.8"><title>${esc(inst.provenance?.times?.[k] ?? k)}: ${fmtInt(v)} W</title></rect>`));
    else parts.push(`<text x="${(ml + W - mr) / 2}" y="${(top2 + b2) / 2}" text-anchor="middle">hourly spread between phases appears after a run</text>`);
    parts.push(`<line x1="${ml}" x2="${W - mr}" y1="${Y2(tol)}" y2="${Y2(tol)}" stroke="var(--gold)" stroke-dasharray="6 4" stroke-width="1.5"/><text x="${W - mr}" y="${Y2(tol) - 5}" text-anchor="end">tol ${esc(kW(tol))}</text>`);
    if (ref.value != null && ref.feasible) parts.push(`<line x1="${ml}" x2="${W - mr}" y1="${Y2(ref.value)}" y2="${Y2(ref.value)}" stroke="var(--ok)" stroke-dasharray="3 3"/><text x="${ml + 4}" y="${Y2(ref.value) - 5}">${esc(refWords(ref).replace(/ \(.*\)$/, ""))} ${esc(kW(ref.value))}</text>`);
    parts.push(`<line x1="${ml}" x2="${W - mr}" y1="${b2}" y2="${b2}" stroke="var(--line-2)"/><text x="${ml - 6}" y="${top2 + 4}" text-anchor="end">spread</text>`);
    const times = inst.provenance?.times || [];
    const every = W < 520 ? 6 : 3;
    for (let k = 0; k < T; k += every) parts.push(`<text x="${X(k)}" y="${b2 + 16}" text-anchor="middle">${esc((times[k] || `t${k}`).slice(11, 16) || k)}</text>`);
  } else {
    // one hour: a bar per load (sorted), coloured by phase, plus the three phase totals
    const order = L.map((r, i) => [r[0], i]).sort((a, b) => b[0] - a[0]);
    const top = 34, bot = H - 70, X0 = ml, w = W - ml - mr, bw = w / N;
    const ymax = order[0][0], Y = (v) => bot - (v / ymax) * (bot - top);
    for (const v of axisTicks(0, ymax, 4)) parts.push(`<line x1="${ml}" x2="${W - mr}" y1="${Y(v)}" y2="${Y(v)}" stroke="var(--line)"/><text x="${ml - 6}" y="${Y(v) + 4}" text-anchor="end">${esc(kW(v))}</text>`);
    order.forEach(([v, i], k) => parts.push(`<rect x="${(X0 + k * bw + bw * 0.12).toFixed(1)}" y="${Y(v).toFixed(1)}" width="${(bw * 0.76).toFixed(1)}" height="${(bot - Y(v)).toFixed(1)}" fill="${t ? tritVar(t[i]) : "var(--ink-2)"}" fill-opacity="${t ? 0.9 : 0.7}"><title>${esc(inst.provenance?.rows?.[i] ?? `load ${i}`)}: ${fmtInt(v)} W</title></rect>`));
    if (t) {
      const ph = core.phaseLoads(L, t).map((a) => Number(a[0]));
      const pmax = Math.max(...ph), y0 = bot + 18, pw = (w - 20) / 3;
      ph.forEach((v, k) => {
        const lab = pw >= 150 ? `${tm(k - 1)} ${kW(v)}` : kW(v);
        parts.push(`<rect x="${X0 + k * (pw + 10)}" y="${y0}" width="${(pw * v / pmax).toFixed(1)}" height="12" fill="${tritVar(k - 1)}"><title>${esc(tm(k - 1))}: ${esc(fmtInt(v))} W</title></rect><text x="${X0 + k * (pw + 10)}" y="${y0 + 30}">${esc(lab)}</text>`);
      });
      parts.push(`<text x="${ml}" y="20">spread ${esc(fmtInt(Math.max(...ph) - Math.min(...ph)))} W vs tol ${esc(fmtInt(tol))} W</text>`);
    } else parts.push(`<text x="${ml}" y="20">loads at the peak hour, largest first; phases appear after a run</text>`);
  }
  box.innerHTML = `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" aria-hidden="true">${parts.join("")}</svg>`;
  $("#data-legend").innerHTML = legendTrits(T > 1 ? `<span><i class="line" style="background:var(--gold)"></i>tolerance</span>${ref.value != null && ref.feasible ? `<span><i class="line" style="background:var(--ok)"></i>reference: ${esc(refWords(ref))}</span>` : ""}` : "");
  const p = inst.provenance || {};
  $("#data-caption").textContent = `${fmtInt(N)} metered loads × ${fmtInt(T)} hour${T > 1 ? "s" : ""}${p.day ? ` on ${p.day}` : ""}, in watts${p.source ? ` (${p.source})` : ""}. Tolerance ${fmtInt(tol)} W on the worst hour's spread between phases.` + (cur ? ` Colours: ${cur.who}.` : "");
}

// factors named "group:member" with one tolerance are summarised together (e.g. 8 sector exposures)
function factorGroups(d) {
  const out = [], seen = new Map();
  for (const f of d.factors) {
    const m = /^([^:]+):(.+)$/.exec(f.name);
    if (!m) { out.push({ name: f.name, tol: f.tol, factors: [f] }); continue; }
    const key = `${m[1]}|${f.tol}`;
    if (!seen.has(key)) { const g = { name: m[1], tol: f.tol, factors: [] }; seen.set(key, g); out.push(g); }
    seen.get(key).factors.push(f);
  }
  return out;
}
const groupText = (g) => (g.factors.length === 1 ? `${g.name} (tol ${fmtInt(g.tol)})` : `${fmtInt(g.factors.length)} ${g.name} exposures (tol ${fmtInt(g.tol)} each)`);
function drawFinance(box) {
  const inst = S.inst, d = inst.data, W = box.clientWidth, H = box.clientHeight, N = d.factors[0].coef.length;
  const assets = inst.assets || [];
  const tick = d.tickers || assets.map((a) => a.ticker);
  const betaF = d.factors.find((f) => /beta/i.test(f.name));
  const beta = assets.length === N && assets.every((a) => Number.isFinite(a.beta_2016)) ? assets.map((a) => a.beta_2016) : betaF ? betaF.coef.map((c) => c / 100) : d.factors[0].coef;
  const cur = currentTrits(), t = cur?.t;
  const ml = 44, mr = 10, top = 14, bot = H - 58, w = W - ml - mr, bw = w / N;
  const lo = Math.min(0, ...beta), hi = Math.max(...beta) * 1.05;
  const Y = (v) => bot - ((v - lo) / (hi - lo)) * (bot - top);
  const parts = [];
  for (const v of axisTicks(lo, hi, 4)) parts.push(`<line x1="${ml}" x2="${W - mr}" y1="${Y(v)}" y2="${Y(v)}" stroke="var(--line)"/><text x="${ml - 6}" y="${Y(v) + 4}" text-anchor="end">${esc(fmtNum(v, 2))}</text>`);
  const sector = (i) => assets[i]?.sector;
  beta.forEach((b, i) => {
    const x = ml + i * bw, col = t ? tritVar(t[i]) : "var(--ink-2)";
    parts.push(`<rect x="${(x + bw * 0.14).toFixed(1)}" y="${Math.min(Y(b), Y(0)).toFixed(1)}" width="${(bw * 0.72).toFixed(1)}" height="${Math.abs(Y(0) - Y(b)).toFixed(1)}" fill="${col}" fill-opacity="${t ? 0.95 : 0.7}"><title>${esc(tick[i] ?? i)}${assets[i]?.security ? ` (${esc(assets[i].security)})` : ""}: β ${esc(fmtNum(b, 3))}${sector(i) ? ` · ${esc(sector(i))}` : ""}${t ? ` · ${esc(tm(t[i]))}` : ""}</title></rect>`);
    if (t && t[i]) parts.push(`<text x="${x + bw / 2}" y="${bot + 14}" text-anchor="middle" style="fill:${tritVar(t[i])}">${t[i] > 0 ? "▲" : "▼"}</text>`);
  });
  const every = bw >= 30 ? 1 : bw >= 15 ? 2 : bw >= 9 ? 3 : 4;
  beta.forEach((b, i) => { if (i % every === 0) parts.push(`<text x="${ml + i * bw + bw / 2}" y="${bot + 32}" text-anchor="end" transform="rotate(-40 ${ml + i * bw + bw / 2} ${bot + 32})">${esc(tick[i] ?? i)}</text>`); });
  parts.push(`<line x1="${ml}" x2="${W - mr}" y1="${Y(0)}" y2="${Y(0)}" stroke="var(--line-2)"/><text x="${ml}" y="${top + 2}">β (2016, OLS on the equal-weighted market)</text>`);
  box.innerHTML = `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" aria-hidden="true">${parts.join("")}</svg>`;
  let exp = "";
  if (t) {
    const c = core.check(inst, t);
    const okm = (b) => (b ? '<b class="yes">✓</b>' : '<b class="no">✗</b>');
    exp = factorGroups(d).map((g) => {
      if (g.factors.length === 1) { const f = g.factors[0], e = c.exposures[f.name]; return `<span>${esc(f.name)} ${esc(fmtInt(e))} / ±${esc(fmtInt(f.tol))} ${okm(Math.abs(e) <= f.tol)}</span>`; }
      const ok = g.factors.filter((f) => Math.abs(c.exposures[f.name]) <= f.tol).length;
      return `<span>${esc(g.name)}s ${fmtInt(ok)} of ${fmtInt(g.factors.length)} within ±${esc(fmtInt(g.tol))} ${okm(ok === g.factors.length)}</span>`;
    }).join("") +
      `<span>open ${fmtInt(c.active)} / ≥ ${fmtInt(c.k)} ${c.active >= c.k ? '<b class="yes">✓</b>' : '<b class="no">✗</b>'}</span>`;
  }
  $("#data-legend").innerHTML = legendTrits(exp);
  $("#data-caption").textContent = `${fmtInt(N)} stocks; factors: ${factorGroups(d).map(groupText).join(", ")}; at least ${fmtInt(d.k)} open.` +
    (inst.units?.beta ? ` Beta units: ${inst.units.beta}.` : "") + (cur ? ` Colours: ${cur.who}.` : "");
}

function drawMath(box) {
  const inst = S.inst, d = inst.data, p = inst.provenance || {};
  const cur = currentTrits(), t = cur?.t;
  const order = d.vars;
  const hyps = d.hyps.map((h, i) => `${h.name} : ${p.hyps_text?.[i] ?? `${core.polyText(h.lhs, order)} = ${core.polyText(h.rhs, order)}`}`);
  const goal = p.goal_text ?? `${core.polyText(d.goal.lhs, order)} = ${core.polyText(d.goal.rhs, order)}`;
  const mult = d.multipliers.map((m) => core.monoText(m, order) || "1");
  let grid = "", cert = "";
  if (t) {
    const c = core.check(inst, t);
    if (c.coefficients) {
      grid = `<div class="lbl">Coefficients decoded from the ${esc(cur.who)} (rows: hypotheses, columns: multipliers)</div><div class="scroll"><table class="coef-grid"><thead><tr><th></th>${mult.map((m) => `<th>${esc(m)}</th>`).join("")}</tr></thead><tbody>${d.hyps.map((h, j) => `<tr><th>${esc(h.name)}</th>${c.coefficients[j].map((v) => `<td class="${v ? "nz" : ""}">${esc(fmtInt(v))}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
      cert = `<div><div class="lbl">Certificate (${c.valid ? "exact: zero residual" : `${fmtInt(c.metric)} residual terms`})</div><div class="stmt">${esc(core.linearCombination(inst, c.coefficients))}</div></div>`;
    }
  }
  box.innerHTML = `<div class="math-view">
    <div><div class="lbl">Hypotheses${d.ring ? ` over ${esc(d.ring)}` : ""}</div><div class="stmt">${hyps.map(esc).join("\n")}</div></div>
    <div><div class="lbl">Goal${(d.exp ?? 1) !== 1 ? ` (the certificate proves (lhs − rhs)^${fmtInt(d.exp)} = 0)` : ""}</div><div class="stmt">${esc(goal)}</div></div>
    <div><div class="lbl">Multipliers (${fmtInt(mult.length)}) × hypotheses (${fmtInt(d.hyps.length)}) × ${fmtInt(d.digits)} balanced-ternary digit${d.digits > 1 ? "s" : ""} = ${fmtInt(core.nTrits(inst))} trits</div><div class="stmt">${esc(mult.join("   "))}</div></div>
    ${grid}${cert}
  </div>`;
  $("#data-legend").innerHTML = "";
  $("#data-caption").textContent = `${p.source ? `${p.source}` : "Source"}${p.file ? `, ${p.file}` : ""}${p.lines ? ` lines ${p.lines.join("–")}` : ""}.` + (inst.reference?.lean_certificate ? ` Mathlib's own certificate: ${inst.reference.lean_certificate}.` : "");
}

// ------------------------------------------------------------------ guided demo
function demoEntry(step) {
  const k = DEMO[step - 1];
  if (S.byId.has(k.id)) return { id: k.id, fallback: false };
  const d = domainOf(k.domain);
  const e = d && (d.instances.find((x) => x.reference.feasible) || d.instances[0]);
  return e ? { id: e.id, fallback: true } : null;
}
function demoIntro(step, inst) {
  const k = DEMO[step - 1], d = inst.data, ref = inst.reference || {}, p = inst.provenance || {};
  const P = engine.PHYS;
  switch (k.key) {
    case "telecom":
      return `${fmtInt(d.n)} real access points (${p.source ? p.source.split(" (")[0] : "UJIIndoorLoc"}), ${fmtInt(d.edges.length)} pairs heard together, weighted by how often. Each loop's trit picks channel ${tm(-1).replace("channel ", "")}, ${tm(0).replace("channel ", "")} or ${tm(1).replace("channel ", "")}; the checker adds up same-channel weight against a budget of ${fmtInt(d.budget)}. ${ref.optimal ? `The reference (${ref.method}) proved the minimum is ${fmtInt(ref.value)}.` : `The reference (${ref.method}) found ${fmtInt(ref.value)}${ref.lower_bound != null ? `, with a proven lower bound of ${fmtInt(ref.lower_bound)}` : ""}.`}`;
    case "energy":
      return `${fmtInt(d.loads.length)} metered loads${p.source ? ` from ${p.source}` : ""}, ${fmtInt(d.loads[0].length)} hourly readings${p.day ? ` on ${p.day}` : ""}. Each trit puts a load on phase A, B or C for the whole day; the checker takes the worst hour's spread between phases against ${fmtInt(d.tol)} W. ${ref.method ? ref.method.toUpperCase() : "The reference"} ${ref.optimal ? `proved the best possible is ${fmtInt(ref.value)} W` : `found ${fmtInt(ref.value)} W${ref.lower_bound != null ? ` (proven lower bound ${fmtInt(ref.lower_bound)} W)` : ""}`}.`;
    case "finance": {
      const N = d.factors[0].coef.length;
      return `${fmtInt(N)} S&P 500 stocks; each trit is short, flat or long one equal-notional unit. Constraints: ${factorGroups(d).map((g) => (g.factors.length === 1 ? `|${g.name}| ≤ ${fmtInt(g.tol)}` : `${fmtInt(g.factors.length)} ${g.name} exposures ≤ ${fmtInt(g.tol)}`)).join(", ")}, and at least ${fmtInt(d.k)} open positions. ${ref.method ? `The reference (${ref.method}) ` : ""}${ref.feasible ? `found a book with value ${fmtNum(ref.value)}` : "proved no book exists"}.`;
    }
    case "math":
      return `A goal from ${p.source || "Mathlib"}${p.file ? ` (${p.file.split("/").pop()}:${p.lines?.[0] ?? ""})` : ""}: ${p.goal_text || "see below"}. The trits encode ${fmtInt(d.hyps.length)} × ${fmtInt(d.multipliers.length)} integer coefficients, ${fmtInt(d.digits)} balanced-ternary digits each (${fmtInt(core.nTrits(inst))} trits); zero energy is an exact certificate. Mathlib's own: ${ref.lean_certificate || "none recorded"}.`;
    case "faults": {
      const a = k.runs[0].device, b = k.runs[1].device;
      return `The same book on a damaged chip: ${fmtPct(a.trapped, 0)} of loops trap flux, each read flips with probability ${fmtPct(a.readout, 0)}, flux noise σ = ${a.flux_noise} of the scale. First with no spare loops and a single read; then with ${fmtInt(b.spares)} spare loops (a hot self-test flags loops that never slip) and ${fmtInt(b.reads)} reads per loop, plurality vote.`;
    }
    case "tunnelling": {
      const on = engine.slipRate(1, P.Aq).v, off = engine.slipRate(1, 0).v;
      return `The barrier rises over the run, U(s) = ${P.U0} K·s. At the end of the schedule the slip rate is v = ${on.toExponential(2)} with tunnelling (A_q = ${P.Aq}, E_q = ${fmtNum(P.Eq * 1000, 1)} mK) and ${off.toExponential(2)} with thermal activation alone (kT = ${fmtNum(P.kT * 1000)} mK), so a thermal-only chip freezes early.`;
    }
    default: return "";
  }
}
function demoOutcome(step, runs) {
  const k = DEMO[step - 1], inst = S.inst;
  const r = runs.map((x) => x.result);
  const dev = (x) => x.device;
  const perSweep = (x) => fmtNum(x.sweeps ? x.slips / x.sweeps : 0, 1);
  if (k.key === "faults") {
    const a = dev(r[0]), b = dev(r[1]);
    return ` Result: noisy chip, ${outcome(r[0])}; ${resultText(inst, r[0].check)}; ${fmtInt(a.trapped_physical)} of ${fmtInt(a.physical_loops)} loops trapped, ${fmtInt(a.flagged)} flagged by the self-test, ${fmtInt(a.remapped)} remapped (no spares), ${fmtInt(a.trapped)} still trapped.` +
      ` Fault-tolerant chip, ${outcome(r[1])}; ${resultText(inst, r[1].check)}; ${fmtInt(b.trapped_physical)} of ${fmtInt(b.physical_loops)} physical loops trapped, ${fmtInt(b.flagged)} flagged by the self-test, ${fmtInt(b.remapped)} remapped to spares, ${fmtInt(b.trapped)} still trapped.`;
  }
  if (k.key === "tunnelling") {
    return ` Result: tunnelling on, ${outcome(r[0])} after ${fmtInt(r[0].sweeps)} sweeps, ${perSweep(r[0])} slips per sweep (${fmtPct(r[0].tunnelled_fraction)} expected to be tunnelling events).` +
      ` Thermal only, ${outcome(r[1])} after ${fmtInt(r[1].sweeps)} sweeps, ${perSweep(r[1])} slips per sweep.`;
  }
  const x = r[0];
  if (inst.template === "lincomb") {
    const cert = core.linearCombination(inst, x.check.coefficients || []);
    const short = cert.length > 150 ? `${cert.slice(0, 140)}… (${fmtInt(cert.length)} characters, in full in the Lean card)` : cert;
    const refC = inst.reference?.coefficients;
    const same = refC ? JSON.stringify(refC) === JSON.stringify(x.check.coefficients) : null;
    const rel = same == null ? "" : same ? " (the same coefficients as Mathlib's)" : " (different coefficients from Mathlib's)";
    return ` Result: ${outcome(x)}; the chip's certificate${rel} is ${short}${x.valid ? ". The checker finds no residual, which is what linear_combination's ring normalisation needs to close the goal (Lean itself does not run in this page)." : "."}`;
  }
  const ref = inst.reference || {};
  let gap = "";
  if ((inst.template === "noClashWithin" || inst.template === "balancedWithin") && ref.value != null && x.check.metric != null) {
    const dv = x.check.metric - ref.value, unit = inst.template === "balancedWithin" ? " W" : "";
    gap = dv === 0 ? `, equal to the reference ${refWords(ref)}` : `, ${fmtInt(Math.abs(dv))}${unit} ${dv > 0 ? "above" : "below"} the reference ${refWords(ref)}`;
  }
  return ` Result: ${outcome(x)}, ${resultText(inst, x.check)}${gap}.`;
}
async function startDemo(step, replay = false) {
  if (!S.catalog) return;
  if (S.demo.on && S.demo.step === step && !replay && S.demo.running) return;
  const tok = ++S.demo.token;
  S.demo.on = true; S.demo.step = step; S.demo.running = true;
  document.body.dataset.demoDone = "";
  const k = DEMO[step - 1];
  $("#demo").hidden = false;
  $("#demo-step").textContent = `Guided demo · step ${step} of ${DEMO.length} · ${DOMAIN_LABEL[k.domain]}`;
  $("#demo-title").textContent = k.title;
  $("#demo-text").textContent = "Loading the instance…";
  $("#demo-dots").innerHTML = DEMO.map((_, i) => `<span class="${i + 1 === step ? "on" : i + 1 < step ? "done" : ""}"></span>`).join("");
  $("#demo-back").disabled = step === 1;
  $("#demo-next").textContent = step === DEMO.length ? "Finish" : "Next";
  const pickd = demoEntry(step);
  if (!pickd) { $("#demo-text").textContent = "This domain has no instances in the catalog."; return; }
  cancelRun();
  await selectDomain(k.domain, pickd.id);
  if (tok !== S.demo.token) return;
  S.opts = { physics: "tunnelling", sweeps: TEST ? TEST_SWEEPS : engine.DEFAULTS.sweeps, seed: engine.DEFAULTS.seed, device: { ...PRESETS.ideal } };
  syncControls();
  const intro = demoIntro(step, S.inst) + (pickd.fallback ? ` (The preferred instance ${k.id} is not in this build; using ${pickd.id}.)` : "");
  $("#demo-text").textContent = intro + " Running the chip…";
  renderCompile(true);
  resetRunCard();
  setBusy(true);
  const plan = k.runs || [{ label: "chip" }];
  const runs = [];
  try {
    for (let q = 0; q < plan.length; q++) {
      const r = plan[q];
      if (r.device || r.physics) {
        S.opts.device = { ...PRESETS.ideal, ...(r.device || {}) };
        S.opts.physics = r.physics || "tunnelling";
        syncControls();
      }
      runs.push(await runOnce(r.label, { device: S.opts.device, physics: S.opts.physics }, q, r.short));
      if (tok !== S.demo.token) return;
    }
  } catch (err) {
    if (tok === S.demo.token && err.message !== "cancelled") $("#demo-text").textContent = `${intro} The run failed: ${err.message}`;
    return;
  } finally { if (tok === S.demo.token) setBusy(false); }
  S.runs = runs;
  finishRuns();
  $("#demo-text").textContent = intro + demoOutcome(step, runs);
  S.demo.running = false;
  document.body.dataset.demoDone = String(step);
}
function endDemo(changeHash) {
  if (!S.demo.on) return;
  S.demo.on = false; S.demo.token++; S.demo.running = false;
  $("#demo").hidden = true;
  if (changeHash && /^#demo/.test(location.hash)) history.replaceState(null, "", "#app");
}

// ------------------------------------------------------------------ theme
const THEMES = ["auto", "light", "dark"];
function applyTheme(th) {
  if (th === "auto") document.documentElement.removeAttribute("data-theme");
  else document.documentElement.setAttribute("data-theme", th);
  const b = $("#theme-btn");
  b.textContent = th === "auto" ? "Auto" : th === "light" ? "Light" : "Dark";
  b.setAttribute("aria-label", `Colour theme: ${b.textContent.toLowerCase()} (change)`);
  try { localStorage.setItem("qtl-theme", th); } catch { /* storage unavailable */ }
  requestAnimationFrame(() => { drawData(); drawTrace(); });
}
function initTheme() {
  let th = "auto";
  try { th = localStorage.getItem("qtl-theme") || "auto"; } catch { /* storage unavailable */ }
  if (QS.get("theme") && THEMES.includes(QS.get("theme"))) th = QS.get("theme");
  if (!THEMES.includes(th)) th = "auto";
  applyTheme(th);
  $("#theme-btn").addEventListener("click", () => {
    const cur = document.documentElement.getAttribute("data-theme") || "auto";
    applyTheme(THEMES[(THEMES.indexOf(cur) + 1) % THEMES.length]);
  });
  matchMedia("(prefers-color-scheme: dark)").addEventListener?.("change", () => { drawData(); drawTrace(); });
}

// ------------------------------------------------------------------ boot
async function boot() {
  if (TEST) { // say so on every screen: test runs use fewer sweeps, so their outcomes differ from the full demo
    const f = $("#test-flag");
    f.hidden = false;
    f.textContent = `test mode: ${fmtInt(TEST_SWEEPS)} sweeps per try (full demo: ${fmtInt(engine.DEFAULTS.sweeps)})`;
  }
  initTheme();
  syncControls();
  bindControls();
  try {
    await loadCatalog();
  } catch (err) {
    const msg = `Could not load data/catalog.json (${err.message}). Serve this folder over HTTP, e.g. python3 -m http.server, and open it from there, or open standalone.html, which carries the data inside the page.`;
    $("#tiles").innerHTML = `<p class="err">${esc(msg)}</p>`;
    $("#inst-title").textContent = msg;
    return;
  }
  renderHome();
  renderTabs();
  addEventListener("hashchange", route);
  route();
  document.body.dataset.ready = "1";
}
boot();
