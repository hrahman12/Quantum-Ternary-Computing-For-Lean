"""Command line for the QFlux engine and the Lean emitter.

    python3 -m qflux.cli solve <instance.json|-> [--physics tunnelling|thermal]
                               [--device 'trapped=0.1 flux_noise=0.3 readout=0.1 spares=4 reads=5']
                               [--seed N] [--sweeps N] [--replicas N] [--restarts N] [--pair-moves F]
                               [--protocol deck|end] [--json]
    python3 -m qflux.cli witness <instance.json|-> [same options]     # prints the trit list only
    python3 -m qflux.cli lean <instance.json|-> [--witness '[...]'|reference|engine] [--name foo]
                              [--data-ns NS] [--with-length] [--bare] [--tactic decide]
    python3 -m qflux.cli compile <instance.json|->                    # BEG sizes and scale

`solve` prints deck-style lines. An actual run (`solve datasets/qtl-telecom/instances/
uji-b0-n60-best.json --seed 0`, then the same with `--physics thermal`):

    QFlux · 60 fluxon loops · 912 overlaps · quantum phase slips
    try 1 · 217 sweeps · 11,176 phase slips (98% tunnelled)
    → ✓ clash weight 808 ≤ budget 808 · checked

    QFlux · 60 fluxon loops · 912 overlaps · thermal phase slips only (A_q = 0)
    try 1 · 1,000 sweeps · 8,227 phase slips · best: clash weight 831 > budget 808
    try 2 · 1,000 sweeps · 8,123 phase slips · best: clash weight 813 > budget 808
    try 3 · 1,000 sweeps · 8,131 phase slips · best: clash weight 816 > budget 808
    try 4 · 434 sweeps · 8,240 phase slips
    → ✓ clash weight 808 ≤ budget 808 · checked

and with --json the full engine result (plus the exact `check` of the returned trits), including
`checker_calls`, the number of read-outs the exact checker judged. `--restarts` is the maximum
number of tries. `--protocol deck` (default) reads the chip at 32 points per try and offers up to 3
read-outs to the checker at each, so a try can stop mid-schedule ("try 1 · 217 sweeps");
`--protocol end` offers one read-out per try, at the end of its schedule (engine module docstring).

Exit codes: `solve` and `witness` exit 0 when the checker accepts the returned trits and 1
otherwise; `lean` exits 1 when the witness fails the checker (the theorem would be false). Bad
input (unreadable instance, unknown or invalid --device option, a --witness that is not a JSON
list of trits, `--witness reference` on an instance whose reference proves it infeasible) prints
one `error: ...` line on stderr and exits 2 (QFLUX_DEBUG=1 re-raises a malformed-instance error
with its traceback). An instance path of "-" reads the instance JSON from
stdin.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from . import core, engine, lean_emit


class InputError(ValueError):
    """Bad command-line input: reported as one `error:` line, exit code 2."""


def _load(path: str) -> dict:
    where = "stdin" if path == "-" else path
    try:
        if path == "-":
            inst = json.load(sys.stdin)
        else:
            with open(path) as f:
                inst = json.load(f)
    except json.JSONDecodeError as e:
        raise InputError(f"{where}: not valid JSON ({e})") from None
    except OSError as e:
        raise InputError(f"{where}: {e.strerror or e}") from None
    if not isinstance(inst, dict) or inst.get("schema") != core.SCHEMA:
        raise InputError(f"{where}: not a {core.SCHEMA} instance")
    if inst.get("template") not in core.TEMPLATES or not isinstance(inst.get("data"), dict):
        raise InputError(f"{where}: template must be one of {', '.join(core.TEMPLATES)}, with a data object")
    return inst


def _witness(inst: dict, w: str) -> list:
    """--witness: a JSON list of trits, or 'reference' (the instance's reference witness)."""
    if w == "reference":
        ref = inst.get("reference") or {}
        if ref.get("witness") is None:
            if ref.get("feasible") is False:
                raise InputError(f"{inst.get('id')} has no reference witness: its reference "
                                 f"({ref.get('method', 'unknown method')}) proves the instance infeasible, "
                                 "so there is no theorem to emit")
            raise InputError(f"{inst.get('id')} has no reference witness")
        return list(ref["witness"])
    try:
        trits = json.loads(w)
    except json.JSONDecodeError:
        raise InputError(f"--witness must be a JSON list of trits such as [-1, 0, 1], 'reference' or "
                         f"'engine', not {w!r}") from None
    if not isinstance(trits, list) or not all(type(x) is int and x in core.TRITS for x in trits):
        raise InputError("--witness must be a JSON list of trits (-1, 0, 1)")
    return trits


def _fmt_int(x) -> str:
    return f"{x:,}" if isinstance(x, int) else str(x)


def header(inst: dict, beg_json: dict, physics: str) -> str:
    d, t = inst["data"], inst["template"]
    n = core.n_trits(inst)
    if t == "noClashWithin":
        what = f"{len(d['edges']):,} overlaps"
    elif t == "balancedWithin":
        T = len(d["loads"][0])
        what = f"{T:,} time step{'s' if T != 1 else ''}"
    elif t == "hedgedWithin":
        what = f"{len(d['factors'])} factors"
    else:
        what = f"{len(d['hyps'])} hypotheses × {len(d['multipliers'])} multipliers × {d['digits']} digits"
    kind = "quantum phase slips" if physics == "tunnelling" else "thermal phase slips only (A_q = 0)"
    return f"QFlux · {n} fluxon loops · {what} · {kind}"


def verdict(inst: dict, res: dict) -> str:
    """One phrase for a core.check result."""
    t = inst["template"]
    if res.get("metric") is None:
        return res.get("reason", "invalid")
    ok = res["valid"]
    if t == "noClashWithin":
        return f"clash weight {res['metric']:,} {'≤' if ok else '>'} budget {res['budget']:,}"
    if t == "balancedWithin":
        unit = inst.get("units", {}).get("tol") or inst.get("units", {}).get("loads") or ""
        unit = (" " + unit) if unit and len(unit) <= 4 else ""
        cmp_ = "≤" if res["metric"] <= res["tol"] else ">"
        return f"worst phase imbalance {res['metric']:,}{unit} {cmp_} tol {res['tol']:,}{unit}"
    if t == "hedgedWithin":
        tols = {f["name"]: f["tol"] for f in inst["data"]["factors"]}
        ex = ", ".join(f"{k} {v:+d} (±{tols[k]})" for k, v in res["exposures"].items())
        cmp_ = "≥" if res["active"] >= res["k"] else "<"
        return f"exposures {ex} · {res['active']} open {cmp_} k = {res['k']}"
    # lincomb
    if ok:
        return f"linear_combination {lean_emit.certificate_text(inst, res['_trits'])}".rstrip()
    return f"{res['residual_terms']} residual monomial(s) left"


def _check_phrase(inst, trits) -> str:
    r = dict(core.check(inst, trits))
    r["_trits"] = trits
    return verdict(inst, r)


def deck_lines(inst: dict, beg_json: dict, out: dict) -> list[str]:
    lines = [header(inst, beg_json, out["physics"])]
    dev = out["device"]
    opts = dev["options"]
    if any(opts[k] for k in ("trapped", "flux_noise", "readout", "spares")) or opts["reads"] > 1:
        v = dev["vote"]
        parts = [f"chip · {engine.device_string(opts)}"]
        if opts["trapped"] or opts["spares"]:
            parts.append(f"{len(dev['trapped_physical'])} trapped loops, {len(dev['flagged'])} flagged by the hot "
                         f"self-test, {dev['spares_used']} remapped to spares, {len(dev['trapped'])} still trapped")
        if opts["readout"]:
            parts.append(f"read errors {100 * v['raw_error_rate']:.1f}% raw → {100 * v['voted_error_rate']:.1f}% "
                         f"after {opts['reads']}-read vote")
        lines.append(" · ".join(parts))
    for t in out["tries"]:
        tun = f" ({100 * t['tunnelled_fraction']:.0f}% tunnelled)" if out["physics"] == "tunnelling" else ""
        line = f"try {t['try']} · {t['sweeps']:,} sweeps · {t['slips']:,} phase slips{tun}"
        if t["trits"] is not None and not t["valid"]:
            line += f" · best: {_check_phrase(inst, t['trits'])}"
        lines.append(line)
    ok = out["check"]["valid"]
    n_tries = out["tries_run"]
    tail = "" if ok else f" after {n_tries} {'try' if n_tries == 1 else 'tries'}"
    lines.append(f"→ {'✓' if ok else '✗'} {_check_phrase(inst, out['trits'])}{tail} · checked")
    return lines


def _device(spec):
    try:
        return engine.parse_device(spec)
    except ValueError as e:
        raise InputError(f"--device: {e}") from None


def _solve(args) -> tuple[dict, dict, dict]:
    inst = _load(args.instance)
    dev = _device(args.device)
    beg = core.compile_beg(inst).to_json()
    out = engine.solve_instance(
        inst, physics=args.physics, sweeps=args.sweeps, replicas=args.replicas, restarts=args.restarts,
        seed=args.seed, device=dev, pair_moves=args.pair_moves, trace=not args.no_trace,
        protocol=args.protocol,
    )
    return inst, beg, out


def cmd_solve(args) -> int:
    inst, beg, out = _solve(args)
    if args.json:
        print(json.dumps(out, ensure_ascii=False, default=str))
    else:
        print("\n".join(deck_lines(inst, beg, out)))
    return 0 if out["check"]["valid"] else 1


def cmd_witness(args) -> int:
    _, _, out = _solve(args)
    print(lean_emit.int_list(out["trits"]))
    return 0 if out["check"]["valid"] else 1


def cmd_lean(args) -> int:
    inst = _load(args.instance)
    w = args.witness
    if w in (None, "engine"):
        trits = engine.solve_instance(inst, physics=args.physics, sweeps=args.sweeps, seed=args.seed,
                                      trace=False)["trits"]
    else:
        trits = _witness(inst, w)
    name = args.name or lean_emit.lean_ident(inst["id"])
    try:
        if args.data_ns and inst["template"] != "lincomb":
            src = lean_emit.emit_theorem(inst, trits, name, data_ns=args.data_ns, with_length=args.with_length,
                                         tactic=args.tactic)
        elif args.bare:
            src = lean_emit.emit_theorem(inst, trits, name, with_length=args.with_length, tactic=args.tactic)
        else:
            src = lean_emit.emit_file(inst, trits, name, with_length=args.with_length, tactic=args.tactic)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    sys.stdout.write(src)
    return 0


def cmd_compile(args) -> int:
    inst = _load(args.instance)
    beg = core.compile_beg(inst).to_json()
    m = engine.Model(beg)
    info = {"instance": inst.get("id"), "template": inst["template"], "n": beg["n"],
            "delta_nonzero": sum(1 for x in beg["delta"] if x), "h_nonzero": sum(1 for x in beg["h"] if x),
            "J": len(beg["J"]), "K": len(beg["K"]), "c0": beg["c0"], "scale": m.scale, "note": beg["note"]}
    if args.json:
        print(json.dumps(info))
    else:
        print(f"{info['instance']} · {info['template']} · {info['n']} trits · Δ {info['delta_nonzero']} · "
              f"h {info['h_nonzero']} · J {info['J']} · K {info['K']} · scale {m.scale:g}")
    return 0


def _engine_opts(p: argparse.ArgumentParser) -> None:
    p.add_argument("instance", help="qtl.instance/v1 JSON file, or - for stdin")
    p.add_argument("--physics", choices=engine.PHYSICS, default="tunnelling")
    p.add_argument("--device", default=None, help="e.g. 'trapped=0.1 flux_noise=0.3 readout=0.1 spares=4 reads=5'")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--sweeps", type=int, default=engine.DEFAULTS["sweeps"])
    p.add_argument("--replicas", type=int, default=engine.DEFAULTS["replicas"])
    p.add_argument("--restarts", type=int, default=engine.DEFAULTS["restarts"])
    p.add_argument("--pair-moves", type=float, default=None,
                   help="fraction of moves that are Σn-conserving pair hops (default: per template, "
                        "engine.PAIR_MOVES_DEFAULT)")
    p.add_argument("--protocol", choices=sorted(engine.PROTOCOLS), default="deck",
                   help="read-out protocol: deck (32 read points x 3 read-outs per try, default) or end "
                        "(one read-out per try, at the end of its schedule)")
    p.add_argument("--no-trace", action="store_true")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m qflux.cli", description="QFlux fluxon engine and Lean emitter")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("solve", help="run the engine and check the answer exactly")
    _engine_opts(p)
    p.add_argument("--json", action="store_true", help="print the full result as JSON")
    p.set_defaults(func=cmd_solve)
    p = sub.add_parser("witness", help="run the engine and print only the witness trits")
    _engine_opts(p)
    p.set_defaults(func=cmd_witness)
    p = sub.add_parser("lean", help="emit the Lean theorem for a witness")
    p.add_argument("instance")
    p.add_argument("--witness", default=None, help="JSON trit list, 'reference', or 'engine' (default)")
    p.add_argument("--name", default=None)
    p.add_argument("--data-ns", default=None, help="refer to data defs in this namespace instead of inlining")
    p.add_argument("--with-length", action="store_true")
    p.add_argument("--bare", action="store_true", help="theorem only, no imports/header")
    p.add_argument("--tactic", default="decide", help="closing tactic for the industry templates (default decide)")
    p.add_argument("--physics", choices=engine.PHYSICS, default="tunnelling")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--sweeps", type=int, default=engine.DEFAULTS["sweeps"])
    p.set_defaults(func=cmd_lean)
    p = sub.add_parser("compile", help="show the compiled BEG sizes")
    p.add_argument("instance")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_compile)
    args = ap.parse_args(argv)
    try:
        return args.func(args)
    except InputError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except (KeyError, IndexError, TypeError, ValueError) as e:
        # malformed instance data (a missing field, a wrong type): report it, no traceback
        # (set QFLUX_DEBUG=1 to see the traceback)
        if os.environ.get("QFLUX_DEBUG"):
            raise
        what = f"missing field {e}" if isinstance(e, KeyError) else str(e)
        print(f"error: {args.instance}: malformed instance or input ({type(e).__name__}: {what})", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
