"""The browser app (web/): node parity of web/src/core.js with qflux/core.py on every
instance (real and fixtures) and on random trits, Lean headers equal to qflux/lean_emit.py's,
the engine port under node, the colour contract of web/src/index.html (tokens only, contrast),
the build (deterministic, self-contained, data copied byte for byte, also inside
standalone.html), and an end-to-end run of the built page in Chromium: the six demo steps at the
real demo settings and in ?test=1, the standalone file from file://, no console errors, no
foreign requests, no horizontal scroll at 400 px; screenshots at 1280 and 400 px, light and dark,
in web/screens/.
"""
from __future__ import annotations

import base64
import hashlib
import json
import random
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
sys.path.insert(0, str(ROOT))
from qflux import core  # noqa: E402

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")


def instance_paths() -> list[Path]:
    real = sorted(ROOT.glob("datasets/qtl-*/instances/*.json"))
    fixtures = sorted((WEB / "fixtures" / "instances").glob("*/*.json"))
    return real + fixtures


def py_json(x):
    """Python checker/BEG output in the same JSON shape node writes (ints that do not fit
    a double as strings, like the JS side's BigInts)."""
    if isinstance(x, bool) or x is None or isinstance(x, (float, str)):
        return x
    if isinstance(x, int):
        return x if abs(x) <= 2**53 - 1 else str(x)
    if isinstance(x, dict):
        return {k: py_json(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [py_json(v) for v in x]
    raise TypeError(type(x))


def beg_json_as_strings(b: dict) -> dict:
    return {**b, "c0": str(b["c0"]), "delta": [str(v) for v in b["delta"]], "h": [str(v) for v in b["h"]],
            "J": [[i, j, str(v)] for i, j, v in b["J"]], "K": [[i, j, str(v)] for i, j, v in b["K"]]}


@pytest.fixture(scope="module")
def parity(tmp_path_factory):
    paths = instance_paths()
    assert paths, "no instances found (datasets or web/fixtures)"
    jobs, insts = [], {}
    for p in paths:
        inst = json.loads(p.read_text())
        n = core.n_trits(inst)
        rng = random.Random(f"web-parity:{p.name}")
        trits = [[rng.choice((-1, 0, 1)) for _ in range(n)] for _ in range(5)]
        trits.append([0] * n)
        if inst.get("reference", {}).get("witness") is not None:
            trits.append(list(inst["reference"]["witness"]))
        trits.append([1] * (n + 1))  # wrong length: both sides must reject the shape
        jobs.append({"path": str(p), "trits": trits})
        insts[str(p)] = inst
    d = tmp_path_factory.mktemp("parity")
    (d / "jobs.json").write_text(json.dumps(jobs))
    subprocess.run([NODE, str(WEB / "test" / "parity.mjs"), str(d / "jobs.json"), str(d / "out.json")], check=True, timeout=600)
    out = {r["path"]: r for r in json.loads((d / "out.json").read_text())}
    return jobs, insts, out


def test_parity_covers_every_instance(parity):
    jobs, _insts, out = parity
    assert len(out) == len(jobs)
    errors = {p: r["error"] for p, r in out.items() if "error" in r}
    assert not errors, errors


def test_beg_compilers_match_exactly(parity):
    jobs, insts, out = parity
    for job in jobs:
        inst = insts[job["path"]]
        want = beg_json_as_strings(core.compile_beg(inst).to_json())
        got = out[job["path"]]
        assert got["n_trits"] == core.n_trits(inst)
        assert got["beg"] == want, job["path"]
        assert got["roundtrip"] is True


def test_checkers_and_energies_match_exactly(parity):
    jobs, insts, out = parity
    n_checks = 0
    for job in jobs:
        inst = insts[job["path"]]
        beg = core.compile_beg(inst)
        got = out[job["path"]]
        for t, c_js, e_js in zip(job["trits"], got["checks"], got["energies"]):
            assert c_js == py_json(core.check(inst, t)), (job["path"], t)
            if len(t) == beg.n:
                assert e_js == str(beg.energy(t)), (job["path"], t)
            else:
                assert e_js is None
            n_checks += 1
    assert n_checks >= 8 * len(jobs) - len(jobs)


def test_lean_text_for_reference_witnesses(parity):
    from qflux import lean_emit
    jobs, insts, out = parity
    n_lincomb = 0
    for job in jobs:
        inst = insts[job["path"]]
        if inst.get("reference", {}).get("witness") is None:
            continue
        text = out[job["path"]]["lean"]
        # the import header must be the one qflux/lean_emit.py writes for the same instance
        head = text.split("\n\n")[0]
        try:
            want = lean_emit.emit_file(inst, inst["reference"]["witness"]).split("\n\n")[0]
        except ValueError:  # a carrier lean_emit cannot state: compare with its constants
            want = lean_emit.LINCOMB_IMPORTS if inst["template"] == "lincomb" else "import QFlux.Basic"
        assert head == want, job["path"]
        if "ℝ" in text:
            assert "import Mathlib.Data.Real.Basic" in head, job["path"]
        n_lincomb += inst["template"] == "lincomb"
        w = "[" + ", ".join(str(x) for x in inst["reference"]["witness"]) + "]"
        if inst["template"] == "lincomb":
            assert "linear_combination" in text
        else:
            fn = {"noClashWithin": "QFlux.noClashWithin", "balancedWithin": "QFlux.balancedWithin", "hedgedWithin": "QFlux.hedgedWithin"}[inst["template"]]
            assert fn in text and w in text and "by decide" in text, job["path"]
    assert n_lincomb > 0


def test_lean_import_constants_match_lean_emit():
    from qflux import lean_emit
    js = subprocess.run([NODE, "--input-type=module", "-e",
                         "import * as c from './src/core.js'; console.log(JSON.stringify([c.DECIDE_IMPORTS, c.LINCOMB_IMPORTS]))"],
                        cwd=str(WEB), capture_output=True, text=True, check=True, timeout=60)
    decide, lincomb = json.loads(js.stdout)
    assert lincomb == lean_emit.LINCOMB_IMPORTS
    assert decide == "import QFlux.Basic"


# --------------------------------------------------------------------------- colour contract
TOKEN_BLOCK = re.compile(r':root\s*\{[^}]*\}|:root\[data-theme="dark"\]\s*\{[^}]*\}|:root:not\(\[data-theme="light"\]\)\s*\{[^}]*\}')
COLOUR_LITERAL = re.compile(r"#[0-9a-fA-F]{3,8}\b|rgba?\([^)]*\)|hsla?\([^)]*\)")


def css_tokens(block: str) -> dict:
    return dict(re.findall(r"(--[\w-]+)\s*:\s*([^;]+);", block))


def contrast(fg: str, bg: str, under: str = "#ffffff") -> float:
    def rgb(c):
        c = c.strip()
        m = re.match(r"rgba?\(([^)]*)\)", c)
        if m:
            v = [float(x) for x in m.group(1).split(",")]
            base = rgb(under)
            a = v[3] if len(v) > 3 else 1.0
            return tuple(v[i] * a + base[i] * (1 - a) for i in range(3))
        c = c.lstrip("#")
        return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))

    def lum(c):
        ch = [x / 255 for x in rgb(c)]
        ch = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in ch]
        return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2]

    def to_hex(t):
        return "#" + "".join(f"{round(x):02x}" for x in t)

    a, b = lum(fg), lum(to_hex(rgb(bg)))
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


def test_colours_are_tokens_with_enough_contrast():
    html = (WEB / "src" / "index.html").read_text()
    css = html[html.index("<style>"):html.index("</style>")]
    blocks = TOKEN_BLOCK.findall(css)
    assert len(blocks) == 3
    light, dark_auto, dark_forced = (css_tokens(b) for b in blocks)
    assert dark_auto == dark_forced  # the prefers-color-scheme block and [data-theme="dark"] agree
    rest = TOKEN_BLOCK.sub("", css)
    assert COLOUR_LITERAL.findall(rest) == []  # every colour in a rule is a token
    assert re.findall(r"#[0-9a-fA-F]{3,8}\b", html[html.index("</style>"):]) == []  # markup too
    assert re.search(r"body\s*\{[^}]*background:\s*var\(--bg\)", css)
    for theme in (light, {**light, **dark_auto}):
        t = lambda k: theme[k].strip()  # noqa: E731
        for bg in ("--panel", "--panel-2", "--bg"):
            assert contrast(t("--ink"), t(bg)) >= 7, bg
            assert contrast(t("--muted"), t(bg)) >= 4.5, bg
        assert contrast(t("--gold-ink"), t("--gold")) >= 4.5           # primary button
        assert contrast(t("--gold-ink"), t("--gold-hover")) >= 4.5     # primary button, hover
        for pill, pill_bg in (("--bad", "--bad-bg"), ("--ok", "--ok-bg")):
            for bg in ("--panel", "--panel-2"):
                assert contrast(t(pill), t(pill_bg), under=t(bg)) >= 4.5, (pill, bg)
        for mark in ("--t-neg", "--t-zero", "--t-pos", "--clash", "--cyan", "--gold"):
            assert contrast(t(mark), t("--panel")) >= 3, mark  # WCAG 1.4.11 for chart marks
    assert contrast(light["--ice"].strip(), light["--hero-scrim"].strip(), under="#ffffff") >= 4.5  # hero caption


def test_engine_port_under_node(tmp_path):
    """The JS engine's answers are judged by the Python checker; its exact energy matches."""
    picks = []
    for pattern in ("datasets/qtl-telecom/instances/*-near.json", "datasets/qtl-energy/instances/uci-peak-12-loose.json",
                    "datasets/qtl-finance/instances/sp500-n16-db-k12-tol5.json", "datasets/qtl-math/instances/lct-l027-mathlib.json"):
        found = sorted(ROOT.glob(pattern))
        if found:
            picks.append(found[0])
    picks += sorted((WEB / "fixtures" / "instances").glob("*/*.json"))
    jobs = [{"path": str(p), "trits": [], "solve": {"sweeps": 400, "seed": 3}} for p in picks]
    jobs.append({"path": str(picks[0]), "trits": [], "solve": {"sweeps": 200, "seed": 3, "physics": "thermal",
                                                               "device": {"trapped": 0.2, "readout": 0.1, "reads": 5, "spares": 4, "flux_noise": 0.05}}})
    (tmp_path / "jobs.json").write_text(json.dumps(jobs))
    subprocess.run([NODE, str(WEB / "test" / "parity.mjs"), str(tmp_path / "jobs.json"), str(tmp_path / "out.json")], check=True, timeout=600)
    out = json.loads((tmp_path / "out.json").read_text())
    valid = 0
    for job, r in zip(jobs, out):
        assert "error" not in r, r.get("error")
        inst = json.loads(Path(job["path"]).read_text())
        s = r["solve"]
        c = core.check(inst, s["trits"])
        assert c["valid"] == s["valid"]
        assert py_json(c["metric"]) == s["metric"]
        assert str(core.compile_beg(inst).energy(s["trits"])) == s["energy"]
        assert s["trace_len"] == s["sweeps"] <= job["solve"]["sweeps"] * s["tries"]  # a try stops early once a read-out checks
        assert 1 <= s["tries"] <= 6
        if job["solve"].get("physics") == "thermal":
            assert s["tunnelled"] == 0
        elif s["slips"]:
            assert 0 < s["tunnelled"] <= s["slips"]
        valid += s["valid"]
    assert valid >= len(jobs) - 2  # the ideal chip solves these easy instances


def build():
    r = subprocess.run([sys.executable, str(WEB / "build.py")], check=True, capture_output=True, text=True, timeout=600)
    return r.stdout


def test_build_is_deterministic_and_self_contained():
    build()
    h1 = {p.relative_to(WEB / "dist"): hashlib.sha256(p.read_bytes()).hexdigest() for p in (WEB / "dist").rglob("*") if p.is_file()}
    build()
    h2 = {p.relative_to(WEB / "dist"): hashlib.sha256(p.read_bytes()).hexdigest() for p in (WEB / "dist").rglob("*") if p.is_file()}
    assert h1 == h2
    html = (WEB / "dist" / "index.html").read_text()
    assert "<title>Quantum LEAN</title>" in html
    assert 'id="qflux-worker-src"' in html and "new Blob(" in html
    assert 'src="app.js"' not in html and "import * as" not in html
    for bad in ('src="http', "src='http", 'href="http', "src=\"//"):
        assert bad not in html
    assert "@media (prefers-color-scheme: dark)" in html and ':root[data-theme="dark"]' in html
    cat = json.loads((WEB / "dist" / "data" / "catalog.json").read_text())
    real_domains = {p.parent.parent.name.replace("qtl-", "") for p in ROOT.glob("datasets/qtl-*/instances/*.json")}
    n = 0
    for d in cat["domains"]:
        assert d["fixture"] == (d["domain"] not in real_domains)
        src_dir = (ROOT / "datasets" / f"qtl-{d['domain']}" / "instances") if not d["fixture"] else (WEB / "fixtures" / "instances" / d["domain"])
        for e in d["instances"]:
            copied = (WEB / "dist" / e["file"]).read_bytes()
            assert copied == (src_dir / Path(e["file"]).name).read_bytes()
            assert hashlib.sha256(copied).hexdigest() == e["sha256"]
            if e["reference"]["has_witness"]:
                assert e["reference"]["witness_checks"] == e["reference"]["feasible"], e["id"]
            n += 1
        if d["stats"]:
            assert (WEB / "dist" / d["stats"]).read_bytes() == (ROOT / "datasets" / f"qtl-{d['domain']}" / "stats.json").read_bytes()
    assert n == cat["counts"]["instances"] > 0
    # standalone.html: the same page with every data file inside it, byte for byte
    sa = (WEB / "dist" / "standalone.html").read_text()
    m = re.search(r'<script type="application/json" id="qtl-data">(.*?)</script>', sa, re.S)
    assert m and "<" not in m.group(1)
    embed = json.loads(m.group(1))
    dist_files = {p.relative_to(WEB / "dist").as_posix() for p in (WEB / "dist" / "data").rglob("*.json")}
    assert set(embed) == dist_files
    for rel, text in embed.items():
        assert text.encode("utf-8") == (WEB / "dist" / rel).read_bytes(), rel
    assert 'src="assets/' not in sa
    hero = (WEB / "dist" / "assets" / "hero_cell.jpg")
    if hero.exists():
        assert "data:image/jpeg;base64," + base64.b64encode(hero.read_bytes()).decode() in sa
    for bad in ('src="http', "src='http", 'href="http', "src=\"//"):
        assert bad not in sa
    assert len(sa.encode()) < 16_000_000


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def playwright_ok() -> bool:
    r = subprocess.run([NODE, "-e", "require('playwright')"], capture_output=True, cwd=str(WEB))
    return r.returncode == 0


def trace_number(text: str) -> float:
    return float(text.replace(",", ""))


@pytest.mark.skipif(NODE is None or not playwright_ok(), reason="playwright is not available")
def test_browser_end_to_end():
    build()
    port = free_port()
    srv = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1"], cwd=str(WEB / "dist"),
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        base = f"http://127.0.0.1:{port}"
        for _ in range(100):
            try:
                urllib.request.urlopen(base + "/data/catalog.json", timeout=1).read()
                break
            except OSError:
                time.sleep(0.05)
        screens = WEB / "screens"
        standalone = (WEB / "dist" / "standalone.html").as_uri()
        r = subprocess.run([NODE, str(WEB / "test" / "e2e.mjs"), base, str(screens), standalone], capture_output=True, text=True,
                           timeout=900, cwd=str(WEB))
        assert r.returncode == 0, r.stderr[-4000:]
        out = json.loads(r.stdout.strip().splitlines()[-1])
    finally:
        srv.terminate()
        srv.wait(timeout=10)
    assert out["errors"] == []
    assert out["foreign"] == []
    assert out["overflow"] == []
    by_mode = {}
    for d in out["demo"]:
        by_mode.setdefault(d["mode"], []).append(d)
    assert {m: len(v) for m, v in by_mode.items()} == {"full": 12, "test": 6, "standalone": 6}
    for d in out["demo"]:
        assert d["valid"] in ("true", "false"), d
        assert d["pill"] in ("Valid", "Not valid", "Over budget", "Over tolerance"), d
        assert d["lean"] > 0 and d["tries"] >= 1 and "Result:" in d["text"], d
        assert d["compare"] == (d["step"] in (5, 6)), d
        assert "≤ 1 passes" not in d["check"], d  # hedged metric is not a pass threshold
        assert d["leanHead"] == ("import Mathlib.Tactic.LinearCombination\nimport Mathlib.Data.Real.Basic" if d["step"] == 4 else "import QFlux.Basic")
        # the live cells describe one run: "lowest E" is that run's minimum
        k = d["statSeries"]
        assert k == len(d["seriesMins"]) - 1, d
        assert trace_number(d["lowestValue"]) == pytest.approx(round(d["seriesMins"][k]), rel=0.006, abs=0.5), d
        if len(d["seriesLabels"]) > 1:
            assert d["lowestLabel"].endswith(d["seriesLabels"][k]), d
        # test mode says so on the page; the real demo runs the default sweeps
        if d["mode"] == "full":
            assert d["testflag"] == "" and d["sweeps"] == 1000, d
        else:
            assert d["testflag"].startswith("test mode: 200 sweeps") and d["sweeps"] == 200, d
    # the two full-sweep demo passes (1280 light, 400 dark) give the same, seeded, outcomes
    full = by_mode["full"]
    assert [x["text"] for x in full[:6]] == [x["text"] for x in full[6:]]
    six = full[5]
    assert "slips per sweep" in six["text"] and "expected" in six["text"]
    assert "loops trapped (physical)" in full[4]["compareText"] and "still trapped after remap" in full[4]["compareText"]
    assert len(out["app"]) == 2 and all(a["valid"] in ("true", "false") and a["lean"] > 0 for a in out["app"])
    for name in ("overview-1280-light", "overview-1280-dark", "overview-400-light", "overview-400-dark",
                 "demo1-1280-light", "demo6-400-dark", "app-energy-400-light", "test-demo3-1280-light",
                 "standalone-demo1-1280-light"):
        assert (WEB / "screens" / f"{name}.png").stat().st_size > 10_000


def test_engine_constants_follow_qflux_engine():
    """web/src/engine.js uses the same model constants and defaults as qflux/engine.py."""
    engine = pytest.importorskip("qflux.engine")
    js = subprocess.run([NODE, "--input-type=module", "-e",
                         "import * as e from './src/engine.js'; console.log(JSON.stringify({PHYS: e.PHYS, D: e.DEFAULTS, PAIR: e.PAIR_MOVES_DEFAULT,"
                         " kin: [0.001, 0.25, 0.5, 1].map((s) => [e.slipRate(s, e.PHYS.Aq), e.slipRate(s, 0)])}))"],
                        cwd=str(WEB), capture_output=True, text=True, check=True, timeout=60)
    c = json.loads(js.stdout)
    assert c["PHYS"]["U0"] == engine.U_SLOPE_K and c["PHYS"]["kT"] == engine.KT_K and c["PHYS"]["Aq"] == engine.A_Q_DEFAULT
    assert c["PHYS"]["Eq"] == pytest.approx(engine.E_Q_K, rel=1e-15)
    for k in ("sweeps", "replicas", "restarts"):
        assert c["D"][k] == engine.DEFAULTS[k], k
    assert c["D"]["drift_step"] == engine.DRIFT_STEP and c["D"]["selftest_sweeps"] == engine.SELFTEST_SWEEPS
    assert c["D"]["beta0_factor"] == engine.BETA0_FACTOR and c["D"]["beta1_factor"] == engine.BETA1_FACTOR
    assert c["PAIR"] == engine.PAIR_MOVES_DEFAULT
    for s, (tun, th) in zip((0.001, 0.25, 0.5, 1), c["kin"]):
        v, q = engine.kinetics(s, "tunnelling")
        assert tun["v"] == pytest.approx(v, rel=1e-12) and tun["fq"] == pytest.approx(q, rel=1e-12)
        v, q = engine.kinetics(s, "thermal")
        assert th["v"] == pytest.approx(v, rel=1e-12) and th["fq"] == q == 0
