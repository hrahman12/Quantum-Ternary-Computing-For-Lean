#!/usr/bin/env python3
"""Assemble the Quantum LEAN browser app into web/dist/ ("the link").

Output:
  dist/index.html        one page: CSS, core.js, engine.js and app.js inlined; the engine
                         Web Worker is created from an inline script through a Blob URL
  dist/data/catalog.json the instance index (ids, sizes, tolerances, reference summaries,
                         sha256 of every copied file, dataset card front matter)
  dist/data/instances/<domain>/<name>.json   copied byte for byte from
                         datasets/qtl-<domain>/instances/ (or web/fixtures/ when a domain has
                         no real instances yet; those are marked "fixture" everywhere)
  dist/data/stats/<domain>.json              copied from datasets/qtl-<domain>/stats.json
  dist/assets/           our own renders used by the overview
  dist/standalone.html   the same page with every data file above carried inside it (a JSON map
                         of relative URL -> file text, byte for byte) and the render as a data:
                         URI: one file that also works from file:// or as a single upload

Deterministic: the same inputs give the same bytes. Usage: python3 web/build.py [--fixtures]
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SRC = HERE / "src"
DIST = HERE / "dist"
DATASETS = ROOT / "datasets"
FIXTURES = HERE / "fixtures" / "instances"
DESIGN_ASSETS = ROOT / "design" / "assets"
DOMAINS = ("telecom", "energy", "finance", "math")
ASSETS = ("hero_cell.jpg",)

sys.path.insert(0, str(ROOT))
from qflux import core  # noqa: E402

EXPORT_RE = re.compile(r"^export\s+(?:async\s+)?(?:function\*?|const|let|class)\s+([A-Za-z_$][\w$]*)", re.M)
IMPORT_RE = re.compile(r'^import \* as (\w+) from "\./(\w+)\.js";[ \t]*\n', re.M)


# ----------------------------------------------------------------------------- JS bundling
def strip_module(src: str) -> str:
    body = IMPORT_RE.sub("", src)
    if re.search(r"^\s*import\s", body, re.M):
        raise SystemExit("build: unsupported import form left in a module")
    return re.sub(r"^export\s+", "", body, flags=re.M)


def as_iife(name: str, src: str) -> str:
    names = EXPORT_RE.findall(src)
    return f'const {name} = (() => {{\n"use strict";\n{strip_module(src)}\nreturn {{ {", ".join(names)} }};\n}})();\n'


def bundle() -> tuple[str, str]:
    core_js = (SRC / "core.js").read_text()
    engine_js = (SRC / "engine.js").read_text()
    app_js = (SRC / "app.js").read_text()
    worker = f'"use strict";\n{as_iife("core", core_js)}\n{strip_module(engine_js)}\n'
    main = f'(() => {{\n"use strict";\n{as_iife("core", core_js)}\n{as_iife("engine", engine_js)}\n{strip_module(app_js)}\n}})();\n'
    for label, js in (("worker", worker), ("main", main)):
        if re.search(r"</script", js, re.I):
            raise SystemExit(f"build: '</script' inside the {label} bundle")
    return worker, main


def build_html(embed: dict | None = None, assets: dict | None = None) -> str:
    html = (SRC / "index.html").read_text()
    worker, main = bundle()
    block = re.compile(r"<!-- BUILD:SCRIPTS -->.*?<!-- /BUILD:SCRIPTS -->", re.S)
    if not block.search(html):
        raise SystemExit("build: BUILD:SCRIPTS markers missing in src/index.html")
    scripts = (f'<script type="text/js-worker" id="qflux-worker-src">\n{worker}</script>\n'
               f"<script>\n{main}</script>")
    if embed is not None:
        # "<" only occurs inside JSON strings, so \u003c keeps "</script" out of the block
        data = json.dumps(embed, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
        scripts = f'<script type="application/json" id="qtl-data">{data}</script>\n' + scripts
    for rel, uri in (assets or {}).items():
        html = html.replace(f'src="{rel}"', f'src="{uri}"')
    html = block.sub(lambda _m: scripts, html)
    # the page must not reach the network: no external scripts, stylesheets or images
    for m in re.finditer(r'<(script|link|img|iframe)\b[^>]*(src|href)="([^"]+)"', html):
        url = m.group(3)
        if re.match(r"^(https?:)?//", url):
            raise SystemExit(f"build: external resource in the page: {url}")
    return html


# ----------------------------------------------------------------------------- data
def front_matter(readme: Path) -> dict:
    if not readme.exists():
        return {}
    text = readme.read_text()
    if not text.startswith("---"):
        return {}
    block = text.split("---", 2)[1]
    try:
        import yaml  # PyYAML, if installed
        fm = yaml.safe_load(block) or {}
    except Exception:  # minimal fallback: top-level "key: value" lines
        fm = {}
        for line in block.splitlines():
            m = re.match(r"^([A-Za-z_]+):\s*(.+)$", line)
            if m:
                fm[m.group(1)] = m.group(2).strip().strip("'\"")
    as_list = lambda v: [str(x) for x in v] if isinstance(v, list) else ([str(v)] if v else [])  # noqa: E731
    return {"pretty_name": fm.get("pretty_name"), "license": as_list(fm.get("license")),
            "source_datasets": as_list(fm.get("source_datasets"))}


def tol_of(inst: dict) -> dict:
    d, t = inst["data"], inst["template"]
    if t == "noClashWithin":
        return {"label": "budget", "value": d["budget"]}
    if t == "balancedWithin":
        return {"label": "tol W", "value": d["tol"]}
    if t == "hedgedWithin":
        beta = next((f for f in d["factors"] if "beta" in f["name"].lower()), d["factors"][-1])
        return {"label": f"k≥{d['k']} · {beta['name']} tol", "value": beta["tol"]}
    return {"label": "digits", "value": d["digits"]}


def entry_for(domain: str, path: Path, raw: bytes, inst: dict) -> dict:
    name = path.stem
    parts = name.rsplit("-", 1)
    ref = inst.get("reference") or {}
    witness_ok = None
    if ref.get("witness") is not None:
        witness_ok = bool(core.check(inst, ref["witness"])["valid"])
    return {
        "id": inst["id"],
        "file": f"data/instances/{domain}/{name}.json",
        "title": inst.get("title", inst["id"]),
        "template": inst["template"],
        "group": parts[0] if len(parts) == 2 else name,
        "rung": parts[1] if len(parts) == 2 else name,
        "n_trits": core.n_trits(inst),
        "tol": tol_of(inst),
        "reference": {k: ref.get(k) for k in ("value", "feasible", "optimal", "status", "method", "lower_bound", "seconds")}
        | {"has_witness": ref.get("witness") is not None, "witness_checks": witness_ok},
        "fixture": bool(inst.get("fixture")),
        "bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
    }


def collect(domain: str, force_fixtures: bool) -> tuple[dict, list[tuple[Path, bytes]]]:
    real_dir = DATASETS / f"qtl-{domain}" / "instances"
    real = sorted(real_dir.glob("*.json")) if real_dir.is_dir() else []
    fixture = force_fixtures or not real
    files = sorted((FIXTURES / domain).glob("*.json")) if fixture else real
    entries, copies, skipped = [], [], []
    for f in files:
        raw = f.read_bytes()
        try:
            inst = json.loads(raw)
            assert inst.get("schema") == core.SCHEMA and inst["template"] in core.TEMPLATES
            e = entry_for(domain, f, raw, inst)
        except Exception as err:  # keep building; the catalog lists what was skipped
            skipped.append({"file": f.name, "error": f"{type(err).__name__}: {err}"})
            continue
        entries.append(e)
        copies.append((DIST / e["file"], raw))
    card = front_matter(DATASETS / f"qtl-{domain}" / "README.md") if not fixture else {}
    stats_src = DATASETS / f"qtl-{domain}" / "stats.json"
    stats = None
    if not fixture and stats_src.exists():
        stats = f"data/stats/{domain}.json"
        copies.append((DIST / stats, stats_src.read_bytes()))
    dom = {
        "domain": domain,
        "dataset": f"qtl-{domain}" if not fixture else f"web-fixtures/{domain}",
        "pretty_name": card.get("pretty_name") or (f"Dev fixtures for {domain} (synthetic, not real data)" if fixture else f"qtl-{domain}"),
        "license": card.get("license") or [],
        "source_datasets": card.get("source_datasets") or [],
        "fixture": fixture,
        "stats": stats,
        "instances": entries,
        "skipped": skipped,
    }
    return dom, copies


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--fixtures", action="store_true", help="use web/fixtures for every domain (development)")
    args = ap.parse_args()
    if DIST.exists():
        shutil.rmtree(DIST)
    (DIST / "data").mkdir(parents=True)
    domains, copies = [], []
    for d in DOMAINS:
        dom, cp = collect(d, args.fixtures)
        if dom["instances"]:
            domains.append(dom)
            copies += cp
    catalog = {"schema": "qtl.web-catalog/v1", "domains": domains,
               "counts": {"instances": sum(len(d["instances"]) for d in domains),
                          "fixture_domains": [d["domain"] for d in domains if d["fixture"]]}}
    for dst, raw in copies:
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(raw)
    (DIST / "data" / "catalog.json").write_text(json.dumps(catalog, indent=1, ensure_ascii=False) + "\n")
    (DIST / "assets").mkdir()
    for a in ASSETS:
        src = DESIGN_ASSETS / a
        if src.exists():
            shutil.copyfile(src, DIST / "assets" / a)
    html = build_html()
    (DIST / "index.html").write_text(html)
    embed = {"data/catalog.json": (DIST / "data" / "catalog.json").read_text()}
    for dst, raw in copies:
        embed[dst.relative_to(DIST).as_posix()] = raw.decode("utf-8")
    uris = {f"assets/{a}": "data:image/jpeg;base64," + base64.b64encode((DIST / "assets" / a).read_bytes()).decode()
            for a in ASSETS if (DIST / "assets" / a).exists()}
    standalone = build_html(embed, uris)
    (DIST / "standalone.html").write_text(standalone)
    n = catalog["counts"]["instances"]
    size = sum(p.stat().st_size for p in DIST.rglob("*") if p.is_file())
    print(f"dist: {n} instances in {len(domains)} domains"
          f"{' (fixtures: ' + ', '.join(catalog['counts']['fixture_domains']) + ')' if catalog['counts']['fixture_domains'] else ''};"
          f" index.html {len(html.encode()):,} bytes; standalone.html {len(standalone.encode()):,} bytes; total {size:,} bytes")
    for d in domains:
        if d["skipped"]:
            print(f"  skipped in {d['domain']}: {d['skipped']}")


if __name__ == "__main__":
    main()
