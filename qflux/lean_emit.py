"""Emit Lean 4 source that proves an instance has a plan, from a witness (SPEC.md section 6).

The emitter is plain string formatting; it never decides anything. The Lean kernel checks the
witness with ``decide`` against the Bool checkers in ``lean/QFlux/Basic.lean``, whose exact
signatures (namespace ``QFlux``) are::

    def noClashWithin (n : Nat) (edges : List (Nat × Nat × Nat)) (budget : Nat) (c : List Int) : Bool
    def balancedWithin (loads : List (List Nat)) (tol : Nat) (p : List Int) : Bool
    def hedgedWithin (factors : List (List Int × Nat)) (k : Nat) (s : List Int) : Bool

Output formats
--------------
1. Industry templates, data inline (``emit_theorem(inst, witness, name)``)::

       theorem <name> : ∃ c : List Int, QFlux.noClashWithin 3 [(0, 1, 2), (1, 2, 1)] 0 c = true :=
         ⟨[-1, 0, 1], by decide⟩

   Data literals: noClashWithin ``n [(i, j, w), …] budget``; balancedWithin ``[[w_t, …], …] tol``;
   hedgedWithin ``[([c, …], tol), …] k`` (the energy weights lambda and mu are not part of the
   check, so they are not emitted). With ``with_length=True`` the statement is
   ``∃ c : List Int, c.length = N ∧ QFlux.<check> … c = true`` (closed the same way).

2. Industry templates, big data in a module (``emit_data(inst, name, namespace)`` gives a block of
   ``def``s for ``QFlux/Data/<Domain>.lean``; ``emit_theorem(..., data_ns=namespace)`` then refers
   to them by name)::

       namespace QFlux.Data.Telecom
       def uji_b0_n24_opt_n : Nat := 24
       def uji_b0_n24_opt_edges : List (Nat × Nat × Nat) := [(0, 1, 5), …]
       def uji_b0_n24_opt_budget : Nat := 180
       end QFlux.Data.Telecom

       theorem uji_b0_n24_opt : ∃ c : List Int, QFlux.noClashWithin QFlux.Data.Telecom.uji_b0_n24_opt_n
           QFlux.Data.Telecom.uji_b0_n24_opt_edges QFlux.Data.Telecom.uji_b0_n24_opt_budget c = true :=
         ⟨[…], by decide⟩

   Names: ``<prefix>_n``, ``_edges``, ``_budget`` (noClash); ``_loads``, ``_tol`` (balanced);
   ``_factors``, ``_k`` (hedged). ``lean_ident(inst["id"])`` gives the default prefix.

3. ``lincomb`` (math): a Mathlib theorem whose proof is one ``linear_combination`` line built from
   the certificate the trits encode (``core.lincomb_coefficients``)::

       theorem <name> (x y : ℚ) (h1 : x * y + 2 * x = 1) (h2 : x = y) : x * y = -2 * y + 1 := by
         linear_combination (exp := 1) h1 - 2 * h2

   The carrier comes from ``data.ring`` when given, else ℚ for field "Q" and ℝ for "R"
   (``ring_binders``). ``data.ring`` is recorded as Lean states it, and is turned into binders:

   - a plain type (``ℤ``, ``ℚ``, ``ℝ``, ...)    -> ``(x y : ℤ)``;
   - ``X with [C1, C2]`` (a generic carrier)    -> ``{X : Type*} [C1 X] [C2 X] (x y : X)``;
   - a type followed by a note in parentheses, e.g. ``ℤ (ℕ variables cast to ℤ)`` -> ``(x y : ℤ)``:
     each variable is stated as an element of the carrier, which is the identity linear_combination
     checks (a cast ``↑v`` is an atom of the ring) and implies the source statement by
     instantiation. ``emit_file`` records the note in a comment.

   Anything else raises ``ValueError`` rather than emitting a binder that does not parse.
   An equation with no variable on either side (``1 = 2``) would elaborate in ℕ, so its left side
   is ascribed: ``(1 : ℤ) = 2``. Polynomials are printed in expanded, collected form (``x + x`` is
   ``2 * x``), so a statement is ring-equal to the source's, not always textually identical. Term
   coefficients are written as integers or ``(num / den)``; monomials as ``x ^ 2 * y``. A zero
   certificate gives a bare ``linear_combination (exp := e)``.

``emit_file`` wraps either form with imports (``import QFlux.Basic``, or for lincomb
``import Mathlib.Tactic.LinearCombination`` and ``import Mathlib.Data.Real.Basic``). Witnesses are checked with ``core.check`` first and
an invalid witness raises ``ValueError`` (a false theorem would not compile) unless
``force=True``.
"""
from __future__ import annotations

import re
from fractions import Fraction
from typing import Optional, Sequence

from . import core

CHECKERS = {"noClashWithin", "balancedWithin", "hedgedWithin"}
RINGS = {"Q": "ℚ", "R": "ℝ", "Z": "ℤ"}
# linear_combination itself, plus the reals (which bring ℚ and ℤ with their ring instances)
LINCOMB_IMPORTS = "import Mathlib.Tactic.LinearCombination\nimport Mathlib.Data.Real.Basic"


# --------------------------------------------------------------------------- identifiers & literals
def lean_ident(s: str) -> str:
    """A Lean identifier from an instance id: 'telecom/uji-b0-n24-opt' -> 'uji_b0_n24_opt'."""
    s = s.split("/")[-1]
    s = re.sub(r"[^A-Za-z0-9_]", "_", s)
    s = re.sub(r"_+", "_", s).strip("_") or "inst"
    if s[0].isdigit():
        s = "i_" + s
    return s


def int_list(xs: Sequence[int]) -> str:
    return "[" + ", ".join(str(int(x)) for x in xs) + "]"


def edges_literal(edges) -> str:
    return "[" + ", ".join(f"({int(i)}, {int(j)}, {int(w)})" for i, j, w in edges) + "]"


def loads_literal(loads) -> str:
    return "[" + ", ".join(int_list(row) for row in loads) + "]"


def factors_literal(factors) -> str:
    return "[" + ", ".join(f"({int_list(f['coef'])}, {int(f['tol'])})" for f in factors) + "]"


def data_args(inst: dict) -> list[tuple[str, str, str]]:
    """[(suffix, Lean type, literal), ...] in the checker's argument order."""
    t, d = inst["template"], inst["data"]
    if t == "noClashWithin":
        return [("n", "Nat", str(int(d["n"]))), ("edges", "List (Nat × Nat × Nat)", edges_literal(d["edges"])),
                ("budget", "Nat", str(int(d["budget"])))]
    if t == "balancedWithin":
        return [("loads", "List (List Nat)", loads_literal(d["loads"])), ("tol", "Nat", str(int(d["tol"])))]
    if t == "hedgedWithin":
        return [("factors", "List (List Int × Nat)", factors_literal(d["factors"])), ("k", "Nat", str(int(d["k"])))]
    raise ValueError(f"template {t!r} has no Bool checker; use emit_lincomb")


def _validate(inst: dict, witness: Sequence[int], force: bool) -> list[int]:
    w = [int(x) for x in witness]
    res = core.check(inst, w)
    if not res["valid"] and not force:
        raise ValueError(f"witness fails core.check ({res}); the theorem would be false")
    return w


# --------------------------------------------------------------------------- industry templates
def emit_data(inst: dict, name: Optional[str] = None, namespace: Optional[str] = None) -> str:
    """`def`s holding the instance data (for QFlux/Data/<Domain>.lean)."""
    name = name or lean_ident(inst["id"])
    lines = []
    if namespace:
        lines.append(f"namespace {namespace}")
    lines.append(f"/-- {inst.get('title', inst['id'])} ({inst['id']}) -/")
    for suf, ty, lit in data_args(inst):
        lines.append(f"def {name}_{suf} : {ty} := {lit}")
    if namespace:
        lines.append(f"end {namespace}")
    return "\n".join(lines) + "\n"


def emit_theorem(inst: dict, witness: Sequence[int], name: str, *, data_ns: Optional[str] = None,
                 data_name: Optional[str] = None, with_length: bool = False, tactic: str = "decide",
                 force: bool = False) -> str:
    """`theorem name : ∃ c : List Int, QFlux.<check> <data> c = true := ⟨[...], by decide⟩`."""
    t = inst["template"]
    if t == "lincomb":
        return emit_lincomb(inst, witness, name, force=force)
    w = _validate(inst, witness, force)
    if data_ns is not None:
        dn = data_name or lean_ident(inst["id"])
        args = " ".join(f"{data_ns}.{dn}_{suf}" for suf, _, _ in data_args(inst))
    else:
        args = " ".join(lit for _, _, lit in data_args(inst))
    body = f"QFlux.{t} {args} c = true"
    if with_length:
        body = f"c.length = {len(w)} ∧ {body}"
    return (f"theorem {name} : ∃ c : List Int, {body} :=\n"
            f"  ⟨{int_list(w)}, by {tactic}⟩\n")


# --------------------------------------------------------------------------- lincomb (Mathlib)
def _num(q: Fraction) -> str:
    return str(q.numerator) if q.denominator == 1 else f"({q.numerator} / {q.denominator})"


def _mono(mono: dict, order: Sequence[str] = ()) -> str:
    """{'y': 1, 'x': 2} -> 'x ^ 2 * y' (variables in `order`, then alphabetically)."""
    rank = {v: k for k, v in enumerate(order)}
    parts = []
    for v, e in sorted(mono.items(), key=lambda ve: (rank.get(ve[0], len(rank)), ve[0])):
        if e:
            parts.append(v if e == 1 else f"{v} ^ {e}")
    return " * ".join(parts)


def poly_text(terms, order: Sequence[str] = ()) -> str:
    """[[num, den, {var: exp}], ...] -> 'x * y + 2 * x - 1' (terms in the given order)."""
    out = []
    for num, den, mono in terms:
        q = Fraction(num, den)
        if q == 0:
            continue
        m = _mono(mono, order)
        a = abs(q)
        if m:
            body = m if a == 1 else f"{_num(a)} * {m}"
        else:
            body = _num(a)
        if not out:
            out.append(("-" if q < 0 else "") + body)
        else:
            out.append((" - " if q < 0 else " + ") + body)
    return "".join(out) if out else "0"


def certificate_text(inst: dict, trits: Sequence[int]) -> str:
    """The linear_combination expression, e.g. 'h1 - 2 * h2' or '3 * x * h1 + h2'."""
    d = inst["data"]
    coeffs = core.lincomb_coefficients(inst, list(trits))
    out = []
    for hyp, row in zip(d["hyps"], coeffs):
        for c, mono in zip(row, d["multipliers"]):
            if not c:
                continue
            m = _mono(mono, d.get("vars", ()))
            factors = ([str(abs(c))] if abs(c) != 1 else []) + ([m] if m else []) + [hyp["name"]]
            body = " * ".join(factors)
            if not out:
                out.append(("-" if c < 0 else "") + body)
            else:
                out.append((" - " if c < 0 else " + ") + body)
    return "".join(out)


_RING_NOTE = re.compile(r"^(.*?\S)\s*\(([^()]*)\)$")  # "ℤ (ℕ variables cast to ℤ)"
_RING_WITH = re.compile(r"^(\S+)\s+with\s+\[([^\[\]]*)\]$")  # "R with [CommRing]"
_LEAN_TYPE_ATOM = re.compile(r"^[^\s()\[\]{}:,⟨⟩«»]+$")  # ℤ, ℚ, ℝ, ℂ, R, α, ...
_CLASS_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_.']*$")


def ring_binders(inst: dict) -> tuple[str, str, str]:
    """(type binders, carrier, note) for a lincomb instance's ``data.ring`` (see the module doc).

    'ℚ' -> ('', 'ℚ', ''); 'R with [CommRing]' -> ('{R : Type*} [CommRing R]', 'R', '');
    'ℤ (ℕ variables cast to ℤ)' -> ('', 'ℤ', 'ℕ variables cast to ℤ'). Raises ValueError for a
    carrier it cannot state as Lean binders."""
    d = inst["data"]
    raw = d.get("ring") or RINGS.get(d.get("field", "Q"), "ℚ")
    s = " ".join(str(raw).split())
    note = ""
    m = _RING_NOTE.match(s)
    if m and "[" not in m.group(1):
        s, note = m.group(1).strip(), m.group(2).strip()
    m = _RING_WITH.match(s)
    if m:
        carrier = m.group(1)
        classes = [c.strip() for c in m.group(2).split(",") if c.strip()]
        if not _LEAN_TYPE_ATOM.match(carrier) or not classes or not all(_CLASS_NAME.match(c) for c in classes):
            raise ValueError(f"cannot state ring {raw!r} as Lean binders")
        binders = "{" + carrier + " : Type*} " + " ".join(f"[{c} {carrier}]" for c in classes)
    elif _LEAN_TYPE_ATOM.match(s):
        carrier, binders = s, ""
    else:
        raise ValueError(f"cannot state ring {raw!r} as Lean binders")
    if carrier in d.get("vars", ()) or carrier in {h["name"] for h in d.get("hyps", ())}:
        raise ValueError(f"carrier {carrier!r} clashes with a variable or hypothesis name")
    return binders, carrier, note


def ring_of(inst: dict) -> str:
    """The carrier type as a Lean term (ℚ, ℤ, R, ...)."""
    return ring_binders(inst)[1]


def _has_var(terms) -> bool:
    return any(Fraction(num, den) != 0 and any(e for e in mono.values()) for num, den, mono in terms)


def equation_text(lhs, rhs, order: Sequence[str], carrier: str) -> str:
    """'lhs = rhs'; with no variable on either side the left side is ascribed to the carrier, since
    Lean would otherwise elaborate a bare numeral equation such as '1 = 2' in ℕ."""
    l, r = poly_text(lhs, order), poly_text(rhs, order)
    if not _has_var(lhs) and not _has_var(rhs):
        l = f"({l} : {carrier})"
    return f"{l} = {r}"


def emit_lincomb(inst: dict, witness: Sequence[int], name: str, *, force: bool = False) -> str:
    w = _validate(inst, witness, force)
    d = inst["data"]
    type_binders, ring, _ = ring_binders(inst)
    vs = " ".join(d["vars"])
    binders = " ".join(x for x in (type_binders, f"({vs} : {ring})" if d["vars"] else "") if x)
    vo = d["vars"]
    hyps = " ".join(f"({h['name']} : {equation_text(h['lhs'], h['rhs'], vo, ring)})" for h in d["hyps"])
    goal = equation_text(d["goal"]["lhs"], d["goal"]["rhs"], vo, ring)
    cert = certificate_text(inst, w)
    e = int(d.get("exp", 1))
    line = f"linear_combination (exp := {e})" + (f" {cert}" if cert else "")
    head = " ".join(x for x in (f"theorem {name}", binders, hyps) if x)
    return f"{head} :\n    {goal} := by\n  {line}\n"


# --------------------------------------------------------------------------- whole files
def emit_file(inst: dict, witness: Sequence[int], name: Optional[str] = None, *, with_length: bool = False,
              tactic: str = "decide", force: bool = False) -> str:
    """A self-contained Lean file (data inline) for one instance and witness."""
    name = name or lean_ident(inst["id"])
    src = inst.get("provenance", {})
    header = [f"-- Generated by qflux/lean_emit.py from {inst['id']} ({inst['template']}).",
              "-- The witness came from outside Lean; the kernel checks it."]
    if src.get("source") or src.get("dataset"):
        header.append(f"-- Data: {src.get('dataset', '')} {src.get('source', '')}".rstrip())
    if inst["template"] == "lincomb":
        imports = LINCOMB_IMPORTS
        _, carrier, note = ring_binders(inst)
        if note:
            header.append(f"-- Carrier as recorded: {inst['data'].get('ring')}; the variables are stated in {carrier}.")
        body = emit_lincomb(inst, witness, name, force=force)
    else:
        imports = "import QFlux.Basic"
        body = emit_theorem(inst, witness, name, with_length=with_length, tactic=tactic, force=force)
    return imports + "\n\n" + "\n".join(header) + "\n\n" + body
