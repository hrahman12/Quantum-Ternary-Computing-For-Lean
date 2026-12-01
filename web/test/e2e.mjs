// End-to-end check of the built page (web/dist) in Chromium via Playwright.
// Usage: node web/test/e2e.mjs <baseURL> <screensDir> [standaloneFileURL]
// Passes:
//   full      the four layouts (1280/400 px, light/dark) at the real demo settings (1000 sweeps
//             per try, seed 0): the guided demo at 1280 light and 400 dark, manual app use at
//             1280 dark and 400 light. These give the screenshots in <screensDir>.
//   test      ?test=1 (200 sweeps, no pacing), 1280 light: the six demo steps, and the page must
//             say it is in test mode; one screenshot, test-demo3-1280-light.png.
//   standalone dist/standalone.html opened from file:// (?test=1): the six demo steps with the
//             data read from inside the page; one screenshot, standalone-demo1-1280-light.png.
// Prints one JSON object: per-step results, console errors, foreign requests, overflow.
import { createRequire } from "module";
import fs from "fs";
import path from "path";
const require = createRequire(import.meta.url);
const { chromium } = require("playwright");

const [base, outDir, standalone] = process.argv.slice(2);
fs.mkdirSync(outDir, { recursive: true });
const origin = new URL(base).origin;
const PASSES = [
  { mode: "full", w: 1280, h: 900, scheme: "light", demo: true },
  { mode: "full", w: 400, h: 860, scheme: "dark", demo: true },
  { mode: "full", w: 1280, h: 900, scheme: "dark", demo: false },
  { mode: "full", w: 400, h: 860, scheme: "light", demo: false },
  { mode: "test", w: 1280, h: 900, scheme: "light", demo: true, shots: [3] },
];
if (standalone) PASSES.push({ mode: "standalone", w: 1280, h: 900, scheme: "light", demo: true, shots: [1] });
const out = { views: [], errors: [], foreign: [], overflow: [], demo: [], app: [] };
const browser = await chromium.launch();
try {
  for (const cfg of PASSES) {
    const tag = `${cfg.w}-${cfg.scheme}`, label = `${cfg.mode} ${tag}`;
    const prefix = cfg.mode === "full" ? "" : `${cfg.mode}-`;
    const ctx = await browser.newContext({ viewport: { width: cfg.w, height: cfg.h }, colorScheme: cfg.scheme, deviceScaleFactor: 1 });
    const page = await ctx.newPage();
    page.on("console", (m) => { if (m.type() === "error") out.errors.push(`${label} console: ${m.text()}`); });
    page.on("pageerror", (e) => out.errors.push(`${label} pageerror: ${e.message}`));
    page.on("requestfailed", (r) => out.errors.push(`${label} requestfailed: ${r.url()} ${r.failure()?.errorText}`));
    page.on("request", (r) => {
      const u = r.url();
      const own = cfg.mode === "standalone" ? u.split(/[?#]/)[0] === standalone : u.startsWith(origin);
      if (!(own || u.startsWith("data:") || u.startsWith("blob:"))) out.foreign.push(`${label} ${u}`);
    });
    const overflow = async (where) => {
      const o = await page.evaluate(() => ({ sw: document.documentElement.scrollWidth, iw: window.innerWidth }));
      if (o.sw > o.iw + 1) out.overflow.push(`${label} ${where}: scrollWidth ${o.sw} > ${o.iw}`);
    };
    const url = cfg.mode === "standalone" ? `${standalone}?test=1#` : `${base}/${cfg.mode === "test" ? "?test=1" : ""}#`;
    await page.goto(url, { waitUntil: "load" });
    await page.waitForSelector('body[data-ready="1"]', { timeout: 30000 });
    await page.waitForTimeout(150);
    await overflow("overview");
    if (cfg.mode === "full") {
      await page.screenshot({ path: path.join(outDir, `overview-${tag}.png`), fullPage: true });
      out.views.push(`overview-${tag}`);
    }
    if (cfg.demo) {
      for (let k = 1; k <= 6; k++) {
        const t0 = Date.now();
        await page.evaluate((k) => { location.hash = `#demo-${k}`; }, k);
        await page.waitForSelector(`body[data-demo-done="${k}"]`, { timeout: 180000 });
        await page.waitForTimeout(100);
        const r = await page.evaluate(() => {
          const live = window.__qtl.live, cells = [...document.querySelectorAll("#livebar > div")];
          const last = cells[cells.length - 1];
          const flag = document.querySelector("#test-flag");
          return {
            pill: document.querySelector("#check-pill").textContent,
            valid: document.querySelector("#check-pill").dataset.valid,
            run: document.querySelector("#run-pill").textContent,
            text: document.querySelector("#demo-text").textContent,
            title: document.querySelector("#inst-title").textContent,
            id: window.__qtl.state.inst?.id,
            lean: document.querySelector("#lean-code").textContent.length,
            leanHead: document.querySelector("#lean-code").textContent.split("\n\n")[0],
            tries: document.querySelectorAll("#trylog > div").length,
            compare: !document.querySelector("#card-compare").hidden,
            compareText: document.querySelector("#cmp-grid").textContent,
            check: document.querySelector("#check-body").textContent,
            lowestValue: last?.querySelector("b")?.textContent,
            lowestLabel: last?.querySelector("span")?.textContent,
            seriesLabels: live.series.map((s) => s.short),
            seriesMins: live.series.map((s) => Math.max(0, s.min)),
            statSeries: live.series.indexOf(live.stat.series),
            sweeps: window.__qtl.state.opts.sweeps,
            testflag: flag && !flag.hidden ? flag.textContent : "",
          };
        });
        out.demo.push({ mode: cfg.mode, tag, step: k, ms: Date.now() - t0, ...r });
        await overflow(`demo-${k}`);
        if (cfg.mode === "full" || (cfg.shots || []).includes(k)) {
          await page.evaluate(() => scrollTo(0, 0));
          await page.screenshot({ path: path.join(outDir, `${prefix}demo${k}-${tag}.png`), fullPage: k === 1 || k === 5 });
        }
      }
    } else {
      // manual app use: open a domain, pick an instance, run, check, Lean, copy
      await page.evaluate(() => { location.hash = "#energy"; });
      await page.waitForFunction(() => document.querySelector("#inst-title").textContent !== "Loading…" && window.__qtl.state.inst?.domain === "energy");
      const opt = await page.$$eval("#inst-select option", (os) => os.map((o) => o.value));
      const id = opt.find((v) => /peak-12-medium|fixture/.test(v)) || opt[0];
      await page.selectOption("#inst-select", id);
      await page.waitForFunction((id) => window.__qtl.state.inst?.id === id, id);
      await page.click("#btn-compile");
      await page.click("#btn-run");
      await page.waitForFunction(() => document.body.dataset.busy === "0" && window.__qtl.state.run, null, { timeout: 180000 });
      await page.click("#btn-check");
      await page.click("#btn-lean");
      await page.click("#btn-copy");
      const r = await page.evaluate(() => ({ pill: document.querySelector("#check-pill").textContent, valid: document.querySelector("#check-pill").dataset.valid, lean: document.querySelector("#lean-code").textContent.length }));
      out.app.push({ mode: cfg.mode, tag, id, ...r });
      await overflow("app");
      await page.evaluate(() => scrollTo(0, 0));
      await page.screenshot({ path: path.join(outDir, `app-energy-${tag}.png`), fullPage: true });
    }
    await ctx.close();
  }
} finally {
  await browser.close();
}
console.log(JSON.stringify(out));
