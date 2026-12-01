#!/usr/bin/env python3
"""Build web/dist/demo.html: the stage demo page.

One page, in the Artifact page format (no doctype/html/head/body tags of its own):
  hero  ->  "Where Lean lives in the chip" (src/chip.*)  ->  the live demos (src/live.*)

Everything is inlined: the QFlux browser engine (src/core.js + src/engine.js, bundled as one
classic script), the toy problems (src/toy.json, written by demo/make_toy.py), three.js 0.147.0
(vendor/). Beside the page it needs only assets/qfx1_assembly.b64.txt (the 3D model, base64) and
assets/exploded_layers.jpg.

    python3 web/build_demo.py            # -> web/dist/demo.html, web/dist/demo_preview.html
"""
import base64
import json
import pathlib
import re
import shutil

WEB = pathlib.Path(__file__).resolve().parent
ROOT = WEB.parent
SRC, DIST, VENDOR = WEB / "src", WEB / "dist", WEB / "vendor"

FONTS = ("https://fonts.googleapis.com/css2?family=Outfit:wght@300;400;500"
         "&family=Instrument+Sans:wght@400;500;600&family=JetBrains+Mono:wght@400;500&display=swap")


def read(p):
    return pathlib.Path(p).read_text(encoding="utf-8")


def script(js):
    return "<script>\n" + js.replace("</script", "<\\/script") + "\n</script>\n"


def engine_bundle():
    """core.js and engine.js are ES modules; make one classic script that sets window.QFLUX."""
    core = read(SRC / "core.js")
    names = re.findall(r"^export (?:function|const) (\w+)", core, re.M)
    core = re.sub(r"^export ", "", core, flags=re.M)
    eng = read(SRC / "engine.js")
    assert 'import * as core from "./core.js";' in eng
    eng = eng.replace('import * as core from "./core.js";', "")
    eng = re.sub(r"^export ", "", eng, flags=re.M)
    return ("(function () {\n'use strict';\nconst core = (function () {\n" + core + "\nreturn { " + ", ".join(names) + " };\n})();\n"
            + eng + "\nwindow.QFLUX = { core: core, solve: solve };\n})();")


PAGE = """<title>Quantum LEAN Live</title>
<meta name="claude:viewport-fit-sides" content="cover">
<link rel="stylesheet" href="{fonts}">
<style>
{css}
</style>

<header class="qn">
  <div class="qn-mark"><span class="qn-dots" aria-hidden="true"><i></i><i></i><i></i></span><span class="w">quantum lean</span></div>
  <nav class="qn-links" aria-label="Sections">
    <button type="button" data-go="chip-section">Inside the chip</button>
    <button type="button" data-go="demo" data-demo="0">Telecom</button>
    <button type="button" data-go="demo" data-demo="1">Energy</button>
    <button type="button" data-go="demo" data-demo="2">Finance</button>
  </nav>
  <button type="button" class="qn-go" data-go="demo" data-demo="0">Run the demo</button>
</header>

<section class="hero" id="home">
  <div>
    <button type="button" class="hero-news" data-go="chip-section"><i aria-hidden="true"></i><span class="k">QFX-1 is fabricated</span><span class="v">Measurements next</span><b aria-hidden="true">→</b></button>
    <h1>Quantum ternary computing for Lean</h1>
    <p class="sub">Physics proposes. Lean proves.</p>
    <div class="cta">
      <button type="button" class="pill pri" data-go="demo" data-demo="0">Run the live demo</button>
      <button type="button" class="pill sec" data-go="chip-section">See inside the chip</button>
    </div>
    <p class="stat"></p>
  </div>
</section>

{chip}

<section class="lv" id="demo" aria-labelledby="lv-h">
  <div class="lv-in">
    <p class="lv-kick">Live demo</p>
    <h2 id="lv-h">The chip and Lean, side by side</h2>
    <div class="lv-bar">
      <div class="lv-tabs" role="tablist" aria-label="Demo"></div>
      <button type="button" class="lv-run">Run<span aria-hidden="true">→</span></button>
    </div>
    <h3 class="lv-title"></h3>
    <div class="lv-split">
      <div class="lv-pane">
        <div class="lv-head"><span><i class="lv-dot"></i>Fluxon chip · simulated</span><span class="lv-simhead"></span></div>
        <div class="lv-fig"><canvas role="img" aria-label="The problem, coloured by the chip’s current trits"></canvas></div>
        <div class="lv-legend"></div>
        <div class="lv-chip"><canvas role="img" aria-label="The loops of the chip between a pair of rails, and the energy sweep by sweep"></canvas></div>
        <dl class="lv-stats">
          <div><dt>sweeps</dt><dd class="st-sweeps">0</dd></div>
          <div><dt>phase slips</dt><dd class="st-slips">0</dd></div>
          <div><dt>tunnelled</dt><dd class="st-tun">–</dd></div>
          <div><dt class="st-metric-lab"></dt><dd class="st-metric">–</dd></div>
        </dl>
      </div>
      <div class="lv-arrow" aria-hidden="true"><span>→</span></div>
      <div class="lv-pane">
        <div class="lv-head"><span><i class="lv-dot"></i>Lean</span><span class="lv-file"></span></div>
        <pre class="lv-code" tabindex="0" aria-live="polite"></pre>
      </div>
    </div>
    <p class="lv-foot"></p>
  </div>
</section>

<footer class="foot">
  <p>Quantum LEAN, stage demo. QFX-1, our first fluxon chip, has been fabricated. No measurements from it appear on this page, and the 3D view is drawn from our CAD, not a photo. The chip in the live demos is simulated: a stochastic model of phase-slip kinetics with a tunnelling-rate term. It has more loops than QFX-1 and is not yet calibrated against it. No speedup over classical solvers is claimed. Each run above is computed in this page and shown at viewing speed; its answer is judged by the exact checker. The Lean kernel does not run in this page: the lines under “On stage in Lean” are quoted from the deck. The three problems are toy data in the shapes the deck states.</p>
</footer>
"""

SKELETON = ('<!doctype html><html><head><meta charset=utf8><meta name=viewport content="width=device-width,initial-scale=1,viewport-fit=cover">'
            "<style>:root{color-scheme:light;padding-top:env(safe-area-inset-top,0px);padding-bottom:env(safe-area-inset-bottom,0px)}"
            "body{margin:0;font:14px system-ui}img{max-width:100%}[hidden]{display:none!important}</style></head><body>")


def main():
    toy = json.loads(read(SRC / "toy.json"))
    page = PAGE.format(fonts=FONTS, css=read(SRC / "live.css") + "\n" + read(SRC / "chip.css"), chip=read(SRC / "chip.html"))
    page += script("window.QL_TOY = " + json.dumps(toy, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c") + ";")
    page += script(engine_bundle())
    for v in ("three.min.js", "GLTFLoader.js", "RoomEnvironment.js"):
        page += script(read(VENDOR / v))
    page += script(read(SRC / "chip.js")) + script(read(SRC / "live.js"))
    DIST.mkdir(exist_ok=True)
    (DIST / "assets").mkdir(exist_ok=True)
    q = ROOT / "design" / "assets" / "qfx1"
    shutil.copyfile(q / "exploded_layers.jpg", DIST / "assets" / "exploded_layers.jpg")
    # the 3D model travels as base64 text: .glb is not a file type every static host serves
    (DIST / "assets" / "qfx1_assembly.b64.txt").write_text(base64.b64encode((q / "qfx1_assembly.glb").read_bytes()).decode("ascii"), encoding="ascii")
    (DIST / "demo.html").write_text(page, encoding="utf-8")
    # the same page inside the wrapper the Artifact host adds, for local preview and tests
    (DIST / "demo_preview.html").write_text(SKELETON + page + "</body></html>", encoding="utf-8")
    print("demo.html", len(page.encode("utf-8")), "bytes")


if __name__ == "__main__":
    main()
