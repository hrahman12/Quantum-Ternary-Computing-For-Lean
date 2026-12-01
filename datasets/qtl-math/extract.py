"""Extract polynomial-equality goals and their `linear_combination` certificates from Lean source.

Pure functions, no I/O: `build.py` feeds it the text of the Mathlib files listed in
provenance.json. Nothing here is trusted: every certificate it returns is re-checked by
`qflux.core.check_lincomb` in build.py and in tests/test_math.py.

Pipeline for one file:
  1. mask comments (keep offsets), find top-level `example` / `theorem` declarations;
  2. split each into binders, goal and proof; classify binders (variables, hypotheses,
     instances, types);
  3. parse terms with a small Pratt parser that follows Lean 4 precedences
     (+ - : 65, * / : 70, unary - : 75, ^ : 75 right, application : max);
  4. turn the goal and hypotheses into polynomials (rational coefficients, exact), and the
     `linear_combination` argument into {hypothesis: coefficient polynomial};
  5. record, for every declaration that cannot become an instance, the reason.

Polynomials are dicts {monomial: Fraction}, a monomial being a sorted tuple of (var, exp) pairs,
the same representation as qflux.core._poly.
"""
from __future__ import annotations

import re
from fractions import Fraction

# --------------------------------------------------------------------------- errors
class Skip(Exception):
    """A declaration that is out of scope. `code` is a stable reason key, `detail` free text."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


# Stable reason keys and their human-readable meaning (quoted in the card and stats.json).
REASONS = {
    "expected_failure": "a negative test: #guard_msgs records an error, the proof is meant to fail",
    "inequality": "goal or hypothesis is an inequality (linear_combination over ordered fields)",
    "module": "goal lives in a module or additive group (•, abel, module, match_scalars)",
    "semiring_nat": "the equations live in ℕ (no ascription or cast to a ring), a semiring with truncated subtraction",
    "rational_certificate": "a certificate coefficient is a non-integer rational after collecting terms",
    "proof_term": "certificate uses a proof term other than a hypothesis name (∀-instance or axiom)",
    "no_hypotheses": "no hypotheses and a certificate that names no proof: a pure ring identity, so the instance would have 0 trits",
    "incomplete": "the last step uses norm := ring_nf and the summed certificate leaves a non-zero residual, so a goal stays open",
    "other_tactic": "the proof uses tactics besides linear_combination/ring (dsimp, simp, have, field_simp, ...)",
    "sorry": "the proof is closed by a sorry-like axiom, so the certificate is not checked by Lean",
    "subgoal": "certificate for a subgoal inside have/contrapose/rw, whose context is not stated in the source",
    "mixed_types": "hypotheses live in more than one carrier type",
    "non_polynomial": "a term is not a polynomial (user function, ⁻¹, non-numeral exponent, ...)",
    "division": "division by a non-constant, or division in a ring that is not a field",
    "no_certificate": "the source gives no certificate: the goal is closed by a tactic that prints none (grobner)",
    "too_many_trits": "the certificate needs more than 64 trits",
    "unknown_identifier": "an identifier is neither a bound variable nor a hypothesis (autoImplicit / axiom)",
    "not_equation": "the goal is not an equation (True, a conjunction, ...)",
    "parse": "the declaration could not be parsed",
}

# --------------------------------------------------------------------------- comments
def mask_comments(src: str) -> str:
    """Replace every comment character by a space (newlines kept), so offsets and line numbers
    stay valid. Handles nested /- -/ blocks (incl. doc comments) and -- line comments."""
    out = list(src)
    i, n, depth = 0, len(src), 0
    in_str = False
    while i < n:
        c = src[i]
        if depth == 0 and not in_str and c == '"':
            in_str = True
            i += 1
            continue
        if in_str:
            if c == "\\":
                i += 2
                continue
            if c == '"':
                in_str = False
            i += 1
            continue
        if src.startswith("/-", i):
            depth += 1
            out[i] = out[i + 1] = " "
            i += 2
            continue
        if depth > 0:
            if src.startswith("-/", i):
                depth -= 1
                out[i] = out[i + 1] = " "
                i += 2
                continue
            if c != "\n":
                out[i] = " "
            i += 1
            continue
        if src.startswith("--", i):
            while i < n and src[i] != "\n":
                out[i] = " "
                i += 1
            continue
        i += 1
    return "".join(out)


# --------------------------------------------------------------------------- declarations
_DECL_START = re.compile(r"^(example|theorem|lemma)\b", re.M)
_TOPLEVEL = re.compile(
    r"^(example|theorem|lemma|#|set_option|axiom|section|end|variable|open|def|private|@\[|"
    r"noncomputable|namespace|universe|local|attribute|instance|elab|macro|syntax|import|module)\b|^#|^@\[")


def find_declarations(src: str, masked: str | None = None):
    """Yield dicts {start, end, line_start, line_end, text, code, prefix_code, prefix_src} for
    every top-level example/theorem. `code` is the comment-masked text, `text` the original."""
    if masked is None:
        masked = mask_comments(src)
    lines = masked.split("\n")
    orig = src.split("\n")
    offs, o = [], 0
    for ln in lines:
        offs.append(o)
        o += len(ln) + 1
    decls = []
    i = 0
    while i < len(lines):
        if _DECL_START.match(lines[i]):
            j = i + 1
            while j < len(lines):
                ln = lines[j]
                if not ln.strip():
                    break
                if not ln[0].isspace() and _TOPLEVEL.match(ln):
                    break
                j += 1
            # prefix: the code lines and original text between the previous blank/decl and here
            k = i - 1
            while k >= 0 and (lines[k].strip() or orig[k].strip()) and not _DECL_START.match(lines[k]):
                k -= 1
            decls.append({
                "line_start": i + 1,
                "line_end": j,  # inclusive, 1-based
                "code": "\n".join(lines[i:j]),
                "text": "\n".join(orig[i:j]).rstrip(),
                "prefix_code": "\n".join(lines[k + 1:i]),
                "prefix_src": "\n".join(orig[k + 1:i]),
            })
            i = j
        else:
            i += 1
    return decls


# --------------------------------------------------------------------------- tokens
_TOKEN = re.compile(
    r"""(?P<ws>\s+)
      |(?P<num>\d+(?:\.\d+)?)
      |(?P<ident>«[^»]*»|[^\W\d][\w'!?₀-₉ₐ-ₜ]*(?:\.[^\W\d][\w'!?₀-₉]*)*)
      |(?P<op>:=|⁻¹|[-+*/^•↑()\[\]{},:=≠≤≥<>⦃⦄])
    """, re.X | re.U)


def tokenize(s: str):
    toks, i = [], 0
    while i < len(s):
        m = _TOKEN.match(s, i)
        if not m:
            raise Skip("parse", f"unexpected character {s[i]!r} in {s!r}")
        i = m.end()
        kind = m.lastgroup
        if kind == "ws":
            continue
        toks.append((kind, m.group(kind)))
    return toks


# --------------------------------------------------------------------------- Pratt parser
BIN = {"+": (65, "left"), "-": (65, "left"), "*": (70, "left"), "/": (70, "left"),
       "•": (73, "right"), "^": (75, "right")}
MAX_PREC = 1024


class Parser:
    def __init__(self, s: str):
        self.src = s
        self.toks = tokenize(s)
        self.i = 0

    def peek(self):
        return self.toks[self.i] if self.i < len(self.toks) else (None, None)

    def take(self):
        t = self.peek()
        self.i += 1
        return t

    def expect(self, v):
        t = self.take()
        if t[1] != v:
            raise Skip("parse", f"expected {v!r}, got {t[1]!r} in {self.src!r}")

    def starts_arg(self):
        k, v = self.peek()
        return k in ("num", "ident") or v in ("(", "↑")

    def parse(self):
        e = self.expr(0)
        if self.i != len(self.toks):
            raise Skip("parse", f"trailing tokens {self.toks[self.i:]} in {self.src!r}")
        return e

    def prefix(self):
        k, v = self.take()
        if k == "num":
            return ("num", Fraction(v))
        if k == "ident":
            head = ("var", v)
            args = []
            while self.starts_arg():
                args.append(self.arg())
            return ("app", head, args) if args else head
        if v == "-":
            return ("neg", self.expr(75))
        if v == "↑":
            return ("cast", self.expr(MAX_PREC))
        if v == "(":
            e = self.expr(0)
            k2, v2 = self.peek()
            if v2 == ":":
                self.take()
                ty = self.type_until_close()
                e = ("ascr", e, ty)
            self.expect(")")
            return ("paren", e)
        raise Skip("parse", f"unexpected token {v!r} in {self.src!r}")

    def arg(self):
        """An application argument: an atom (identifier, numeral, parenthesised term, ↑atom)."""
        k, v = self.take()
        if k == "num":
            return ("num", Fraction(v))
        if k == "ident":
            return ("var", v)
        if v == "↑":
            return ("cast", self.arg())
        if v == "(":
            e = self.expr(0)
            if self.peek()[1] == ":":
                self.take()
                e = ("ascr", e, self.type_until_close())
            self.expect(")")
            return ("paren", e)
        raise Skip("parse", f"bad argument {v!r}")

    def type_until_close(self):
        depth, out = 0, []
        while True:
            k, v = self.peek()
            if v is None:
                raise Skip("parse", "unclosed type ascription")
            if v == ")" and depth == 0:
                return " ".join(t for _, t in out)
            if v == "(":
                depth += 1
            if v == ")":
                depth -= 1
            out.append(self.take())

    def expr(self, rbp):
        left = self.prefix()
        while True:
            k, v = self.peek()
            if v == "⁻¹":
                self.take()
                left = ("inv", left)
                continue
            if v not in BIN:
                break
            prec, assoc = BIN[v]
            if prec < rbp or (prec == rbp and assoc == "left"):
                break
            self.take()
            right = self.expr(prec + 1 if assoc == "left" else prec)
            left = ({"+": "add", "-": "sub", "*": "mul", "/": "div", "•": "smul", "^": "pow"}[v], left, right)
        return left


def parse_term(s: str):
    return Parser(s).parse()


# --------------------------------------------------------------------------- polynomials
def P_const(c) -> dict:
    c = Fraction(c)
    return {(): c} if c else {}


def P_var(v) -> dict:
    return {((v, 1),): Fraction(1)}


def P_add(a, b, s=1):
    out = dict(a)
    for k, v in b.items():
        out[k] = out.get(k, Fraction(0)) + s * v
    return {k: v for k, v in out.items() if v}


def P_mul(a, b):
    out = {}
    for ka, va in a.items():
        for kb, vb in b.items():
            m = dict(ka)
            for v, e in kb:
                m[v] = m.get(v, 0) + e
            key = tuple(sorted(m.items()))
            out[key] = out.get(key, Fraction(0)) + va * vb
    return {k: v for k, v in out.items() if v}


def P_scale(a, c):
    return {k: v * c for k, v in a.items() if v * c}


def P_pow(a, n):
    out = {(): Fraction(1)}
    for _ in range(n):
        out = P_mul(out, a)
    return out


def P_const_value(p):
    """The value of a constant polynomial, or None."""
    if not p:
        return Fraction(0)
    if set(p) == {()}:
        return p[()]
    return None


def to_poly(ast, ctx) -> dict:
    """Evaluate a term AST as a polynomial over the context's variables.
    ctx: {"vars": {name: carrier}, "field": bool, "flags": set}"""
    t = ast[0]
    if t == "num":
        if ast[1].denominator != 1 and not ctx["field"]:
            raise Skip("non_polynomial", "decimal literal outside a field")
        return P_const(ast[1])
    if t == "var":
        name = ast[1]
        if name in ctx["vars"]:
            return P_var(name)
        raise Skip("unknown_identifier", name)
    if t == "paren":
        return to_poly(ast[1], ctx)
    if t == "ascr":
        ctx["flags"].add("type_ascription")
        return to_poly(ast[1], ctx)
    if t == "cast":
        ctx["flags"].add("cast_atoms")
        inner = ast[1]
        while inner[0] == "paren":
            inner = inner[1]
        if inner[0] != "var" or inner[1] not in ctx["vars"]:
            raise Skip("non_polynomial", "cast of a non-variable")
        return P_var(inner[1])
    if t == "neg":
        return P_scale(to_poly(ast[1], ctx), -1)
    if t in ("add", "sub"):
        return P_add(to_poly(ast[1], ctx), to_poly(ast[2], ctx), 1 if t == "add" else -1)
    if t == "mul":
        return P_mul(to_poly(ast[1], ctx), to_poly(ast[2], ctx))
    if t == "div":
        num, den = to_poly(ast[1], ctx), to_poly(ast[2], ctx)
        c = P_const_value(den)
        if c is None or c == 0 or not ctx["field"]:
            raise Skip("division", "division by a non-constant or outside a field")
        return P_scale(num, 1 / c)
    if t == "pow":
        e = ast[2]
        while e[0] == "paren":
            e = e[1]
        if e[0] != "num" or e[1].denominator != 1:
            raise Skip("non_polynomial", "non-numeral exponent")
        return P_pow(to_poly(ast[1], ctx), int(e[1]))
    if t == "smul":
        raise Skip("module", "scalar multiplication •")
    if t == "inv":
        raise Skip("non_polynomial", "inverse ⁻¹")
    if t == "app":
        raise Skip("non_polynomial", f"function application {ast[1][1]}")
    raise Skip("parse", f"unknown node {t}")


def contains_hyp(ast, hyps) -> bool:
    if ast[0] == "var":
        return ast[1] in hyps
    if ast[0] == "num":
        return False
    if ast[0] == "app":
        return contains_hyp(ast[1], hyps) or any(contains_hyp(a, hyps) for a in ast[2])
    if ast[0] == "ascr":
        return contains_hyp(ast[1], hyps)
    return any(contains_hyp(x, hyps) for x in ast[1:] if isinstance(x, tuple))


def to_lincomb(ast, ctx, hyps) -> tuple[dict, dict]:
    """Evaluate a linear_combination argument: returns ({hyp: coefficient poly}, constant poly)."""
    t = ast[0]
    if t == "paren":
        return to_lincomb(ast[1], ctx, hyps)
    if t == "var" and ast[1] in hyps:
        return {ast[1]: P_const(1)}, {}
    if t == "app":
        head = ast[1][1]
        if head in hyps or head not in ctx["vars"]:
            raise Skip("proof_term", f"proof term application {head} ...")
    if t == "smul":
        raise Skip("module", "scalar multiplication • in the certificate")
    if not contains_hyp(ast, hyps):
        return {}, to_poly(ast, ctx)
    if t == "neg":
        h, c = to_lincomb(ast[1], ctx, hyps)
        return {k: P_scale(v, -1) for k, v in h.items()}, P_scale(c, -1)
    if t in ("add", "sub"):
        s = 1 if t == "add" else -1
        h1, c1 = to_lincomb(ast[1], ctx, hyps)
        h2, c2 = to_lincomb(ast[2], ctx, hyps)
        out = dict(h1)
        for k, v in h2.items():
            out[k] = P_add(out.get(k, {}), v, s)
        return out, P_add(c1, c2, s)
    if t == "mul":
        a, b = ast[1], ast[2]
        ha, hb = contains_hyp(a, hyps), contains_hyp(b, hyps)
        if ha and hb:
            raise Skip("non_polynomial", "product of two proofs (linear_combination supports only linear operations)")
        lin, coef = (a, b) if ha else (b, a)
        h, c = to_lincomb(lin, ctx, hyps)
        p = to_poly(coef, ctx)
        return {k: P_mul(v, p) for k, v in h.items()}, P_mul(c, p)
    if t == "div":
        if contains_hyp(ast[2], hyps):
            raise Skip("non_polynomial", "division by a proof")
        d = P_const_value(to_poly(ast[2], ctx))
        if d is None or d == 0 or not ctx["field"]:
            raise Skip("division", "certificate divides by a non-constant or outside a field")
        h, c = to_lincomb(ast[1], ctx, hyps)
        return {k: P_scale(v, 1 / d) for k, v in h.items()}, P_scale(c, 1 / d)
    if t == "pow":
        raise Skip("non_polynomial", "power of a proof")
    if t == "cast" or t == "ascr":
        raise Skip("parse", "cast of a proof")
    raise Skip("parse", f"unexpected node {t} in certificate")


# --------------------------------------------------------------------------- statements
CONCRETE = {"ℤ": "ℤ", "Int": "ℤ", "ℚ": "ℚ", "Rat": "ℚ", "ℝ": "ℝ", "Real": "ℝ", "ℂ": "ℂ",
            "Complex": "ℂ", "ℕ": "ℕ", "Nat": "ℕ"}
FIELDS = {"ℚ", "ℝ", "ℂ"}
RING_CLASSES = {"CommRing", "Field", "LinearOrderedField", "EuclideanDomain", "IsDomain"}
NONRING_CLASSES = {"AddCommGroup", "AddCommMonoid", "Module", "CommSemiring", "Semiring",
                   "AddGroup", "PartialOrder", "IsOrderedRing", "IsOrderedCancelAddMonoid"}
REL_CHARS = "≠≤≥<>"


def split_top(s: str, sep_chars: str):
    """Positions of characters in sep_chars at bracket depth 0."""
    depth, out = 0, []
    i = 0
    while i < len(s):
        c = s[i]
        if c in "([{⦃«":
            depth += 1
        elif c in ")]}⦄»":
            depth -= 1
        elif depth == 0 and c in sep_chars:
            if c == ":" and s.startswith(":=", i):
                i += 2
                continue
            out.append(i)
        i += 1
    return out


def read_group(s: str, i: int):
    """s[i] is an opening bracket; return (inner, index after the closing bracket)."""
    pairs = {"(": ")", "[": "]", "{": "}", "⦃": "⦄"}
    open_c, close_c = s[i], pairs[s[i]]
    depth, j = 0, i
    while j < len(s):
        if s[j] in "([{⦃":
            depth += 1
        elif s[j] in ")]}⦄":
            depth -= 1
            if depth == 0:
                return s[i + 1:j], j + 1
        j += 1
    raise Skip("parse", "unbalanced binder")


def find_assign(code: str) -> int:
    """Index of the top-level ':=' that starts the proof."""
    depth = 0
    for i, c in enumerate(code):
        if c in "([{⦃":
            depth += 1
        elif c in ")]}⦄":
            depth -= 1
        elif depth == 0 and code.startswith(":=", i):
            return i
    raise Skip("parse", "no := in declaration")


def parse_signature(sig: str):
    """sig = text after `example` / `theorem name` and before ':='. Returns (binders, goal_text)."""
    s = sig.strip()
    binders = []
    i = 0
    while True:
        while i < len(s) and s[i].isspace():
            i += 1
        if i >= len(s):
            raise Skip("parse", "no goal")
        if s[i] in "([{⦃":
            inner, i = read_group(s, i)
            binders.append((s[i - len(inner) - 2], inner))
            continue
        if s[i] == ":":
            return binders, s[i + 1:].strip()
        raise Skip("parse", f"unexpected text in signature: {s[i:i + 30]!r}")


_NAMES = re.compile(r"«[^»]*»|[^\s«»]+")


def classify_binders(binders):
    """Returns dict with vars {name: type}, hyps [(name, statement)], others [(name, statement,
    kind)], tyvars {name: [classes]}, instances [text]."""
    vars_, hyps, others, tyvars, insts = {}, [], [], {}, []
    for br, inner in binders:
        cols = split_top(inner, ":")
        if br == "[":
            insts.append(inner.strip())
            cls_txt = inner[cols[0] + 1:] if cols else inner
            parts = cls_txt.split()
            if len(parts) >= 2 and parts[1] in tyvars:
                tyvars[parts[1]].append(parts[0])
            continue
        if not cols:  # {α} or {R}: autoImplicit-style type variables
            for nm in _NAMES.findall(inner):
                tyvars[nm] = []
            continue
        names = _NAMES.findall(inner[:cols[0]])
        ty = inner[cols[0] + 1:].strip()
        if re.fullmatch(r"Type\*?|Type _|Type u|Sort _|Type\s+\w+", ty):
            for nm in names:
                tyvars[nm] = []
            continue
        if ty in CONCRETE or ty in tyvars:
            for nm in names:
                vars_[nm] = CONCRETE.get(ty, ty)
            continue
        rels = split_top(ty, "=" + REL_CHARS)
        if any(ty[p] in REL_CHARS for p in rels) or ty.startswith("∀") or ty.startswith("∃"):
            for nm in names:
                others.append((nm, ty, "inequality" if not ty.startswith(("∀", "∃")) else "quantified"))
            continue
        if rels and all(ty[p] == "=" for p in rels):
            if len(rels) != 1:
                raise Skip("parse", f"chained equation {ty!r}")
            for nm in names:
                hyps.append((nm, ty))
            continue
        others.append((",".join(names), ty, "other"))
    return {"vars": vars_, "hyps": hyps, "others": others, "tyvars": tyvars, "instances": insts}


def split_equation(st: str):
    rels = split_top(st, "=" + REL_CHARS)
    if len(rels) != 1:
        raise Skip("parse", f"not a single relation: {st!r}")
    p = rels[0]
    if st[p] != "=":
        raise Skip("inequality", st)
    return st[:p].strip(), st[p + 1:].strip()


# --------------------------------------------------------------------------- proofs
_LC = re.compile(r"^linear_combination\b(?P<rest>.*)$", re.S)
_NORM = re.compile(r"^\s*\(norm\s*:=\s*")
_EXP = re.compile(r"^\s*\(exp\s*:=\s*(\d+)\s*\)")


def parse_lc_call(text: str):
    """'linear_combination (norm := t) (exp := n) e' -> {norm, exp, term}."""
    m = _LC.match(text.strip())
    if not m:
        raise Skip("parse", text)
    rest = m.group("rest")
    norm, exp = None, 1
    while True:
        mn = _NORM.match(rest)
        if mn:
            inner, j = read_group(rest, rest.index("("))
            norm = inner.split(":=", 1)[1].strip()
            rest = rest[j:]
            continue
        me = _EXP.match(rest)
        if me:
            exp = int(me.group(1))
            rest = rest[me.end():]
            continue
        break
    term = " ".join(rest.split())
    return {"norm": norm, "exp": exp, "term": term}


def split_tactics(proof: str):
    """proof = text after ':='. Returns the list of tactic texts (continuation lines joined)."""
    p = proof.strip()
    if not p.startswith("by"):
        raise Skip("other_tactic", "term-mode proof")
    body = p[2:]
    lines = body.split("\n")
    first = lines[0].strip()
    tactics = []
    if first:
        tactics.append(first)
        base = None
    rest = [ln for ln in lines[1:] if ln.strip()]
    if rest:
        base = min(len(ln) - len(ln.lstrip()) for ln in rest)
        for ln in rest:
            ind = len(ln) - len(ln.lstrip())
            if ind == base or not tactics:
                tactics.append(ln.strip())
            else:
                tactics[-1] += " " + ln.strip()
    return tactics


def certificate_steps(tactics):
    """Interpret the tactic list. Returns (steps, closing, open_end) or raises Skip.
    open_end is True when the last step is `linear_combination (norm := ring_nf) ...`: ring_nf
    closes the goal exactly when the summed certificate leaves a zero residual, which `_analyse`
    decides with exact polynomial arithmetic (label `incomplete` otherwise)."""
    steps, closing = [], None
    for t in tactics:
        head = t.split()[0]
        if head == "linear_combination":
            if closing is not None:
                raise Skip("other_tactic", "tactic after the closing ring")
            steps.append(parse_lc_call(t))
        elif head == "guard_target":
            continue
        elif head == "fail_if_success":
            continue
        elif head in ("ring", "ring1", "ring_nf") and steps and steps[-1]["norm"] == "skip":
            closing = head
        elif t.startswith("exact test_sorry") or head == "sorry":
            raise Skip("sorry", t)
        elif head in ("grobner", "nlinarith", "polyrith", "linarith", "positivity"):
            raise Skip("no_certificate" if not steps else "other_tactic", head)
        else:
            raise Skip("other_tactic", head)
    if not steps:
        raise Skip("no_certificate", "no linear_combination call")
    for s in steps[:-1]:
        if s["norm"] != "ring_nf":
            raise Skip("other_tactic", "multi-step proof whose intermediate step does not use ring_nf")
    for s in steps[1:]:
        if s["exp"] != 1:
            raise Skip("other_tactic", "exp in a later step")
    last = steps[-1]
    open_end = last["norm"] == "ring_nf"
    if last["norm"] == "skip" and closing is None:
        raise Skip("other_tactic", "norm := skip closed by another tactic")
    if last["norm"] not in (None, "ring", "ring1", "skip", "ring_nf"):
        n = last["norm"]
        raise Skip("module" if n.split()[0] in ("module", "abel", "match_scalars", "module_nf") else "other_tactic",
                   f"norm := {n}")
    return steps, closing, open_end


# --------------------------------------------------------------------------- one declaration
def analyse(decl: dict, proof_style: str = "lean4") -> dict:
    """Analyse one declaration. Returns a record with status 'ok' (and the parsed problem) or
    'skip' with a reason. proof_style 'polyrith_test' reads the expected output string of a
    commented-out Lean 3 `test_polyrith` / `test_sage_output` call instead of Lean 4 tactics;
    proof_style 'goal_only' parses only the statement (status 'goal_only': no certificate in the
    source, build.py asks CP-SAT for one)."""
    rec = {"line_start": decl["line_start"], "line_end": decl["line_end"], "lean_source": decl["text"]}
    try:
        _analyse(decl, proof_style, rec)
        rec["status"] = "goal_only" if proof_style == "goal_only" else "ok"
    except Skip as e:
        rec["status"] = "skip"
        rec["reason"] = e.code
        rec["reason_detail"] = e.detail
    return rec


def _analyse(decl, proof_style, rec):
    code = decl["code"]
    pre = decl["prefix_code"]
    m = re.match(r"\s*(example|theorem|lemma)\b\s*", code)
    rec["kind"] = m.group(1)
    if re.search(r"#guard_msgs\b", pre) and re.search(r"(^|\n)\s*(/--\s*)?error:", decl["prefix_src"]):
        raise Skip("expected_failure", "#guard_msgs records an error")
    rest = code[m.end():]
    if m.group(1) != "example":
        nm = re.match(r"([^\s(\[{:]+)\s*", rest)
        rec["name"] = nm.group(1)
        rest = rest[nm.end():]
    a = find_assign(rest)
    sig, proof = rest[:a], rest[a + 2:]
    binders, goal_txt = parse_signature(sig)
    B = classify_binders(binders)
    rec["goal_text"] = " ".join(goal_txt.split())
    rels = split_top(goal_txt, "=" + REL_CHARS)
    if any(goal_txt[p] in REL_CHARS for p in rels):
        raise Skip("inequality", "goal is an inequality")
    if not rels:
        raise Skip("not_equation", f"goal {rec['goal_text']!r}")
    if "•" in goal_txt or any("•" in h for _, h in B["hyps"]):
        raise Skip("module", "scalar multiplication in the statement")
    # proof
    rec["proof_kind"] = proof_kind(proof)
    steps, open_end = None, False
    if proof_style == "polyrith_test":
        steps = polyrith_test_steps(proof)
        rec["proof_kind"] = "polyrith_test"
    elif proof_style == "lean4":
        steps, _closing, open_end = certificate_steps(split_tactics(proof))
    if steps is not None:
        rec["certificate_text"] = " + ".join(s["term"] for s in steps if s["term"]) if len(steps) > 1 else steps[0]["term"]
        rec["certificate_line"] = steps_source(steps)
        rec["exp"] = steps[0]["exp"]
    else:
        rec["certificate_text"] = rec["certificate_line"] = None
        rec["exp"] = 1
    ctx, hyps, goal = _statement(B, goal_txt, rec, [s["term"] for s in steps or [] if s["term"]])
    if steps is None:
        rec["certificate"] = None
        return
    # certificate (sum of the steps)
    names = {h["name"] for h in hyps}
    total, const_terms = {}, False
    for s in steps:
        if not s["term"]:
            continue
        h, c = to_lincomb(parse_term(s["term"]), ctx, names)
        if c:
            const_terms = True
        for k, v in h.items():
            total[k] = P_add(total.get(k, {}), v)
    if open_end:
        res = residual(goal, hyps, total, rec["exp"])
        if res:
            raise Skip("incomplete", f"norm := ring_nf leaves {poly_str(res)} = 0")
    rec["flags"] = sorted(set(rec["flags"]) | ({"constant_term_dropped"} if const_terms else set())
                          | ({"multi_step"} if len(steps) > 1 else set())
                          | ({"closed_by_ring_nf"} if open_end else set()))
    for k, v in total.items():
        for mono, c in v.items():
            if c.denominator != 1:
                raise Skip("rational_certificate", f"coefficient {c} on {k}")
    rec["certificate"] = {k: v for k, v in total.items() if v}


def residual(goal, hyps, total, exp) -> dict:
    """(goal.lhs - goal.rhs)^exp - sum_h total[h] * (h.lhs - h.rhs), exactly (Fraction coefficients)."""
    res = P_pow(P_add(goal["lhs"], goal["rhs"], -1), exp)
    for h in hyps:
        if h["name"] in total:
            res = P_add(res, P_mul(total[h["name"]], P_add(h["lhs"], h["rhs"], -1)), -1)
    return res


def identifiers(ast) -> set:
    """Every identifier in a term (variables and application heads)."""
    if ast[0] == "var":
        return {ast[1]}
    if ast[0] == "num":
        return set()
    if ast[0] == "app":
        return identifiers(ast[1]).union(*[identifiers(a) for a in ast[2]])
    return set().union(*[identifiers(x) for x in ast[1:] if isinstance(x, tuple)])


def ascriptions(ast) -> list:
    """Types of every `(e : T)` ascription in a term, outermost first."""
    if ast[0] in ("var", "num"):
        return []
    out = [ast[2]] if ast[0] == "ascr" else []
    kids = [ast[1]] + list(ast[2]) if ast[0] == "app" else [x for x in ast[1:] if isinstance(x, tuple)]
    for k in kids:
        out += ascriptions(k)
    return out


def cast_carrier(hyp_texts, goal_txt):
    """For declarations whose variables are all ℕ: the ring every equation is elaborated in, when
    each equation (every hypothesis and the goal) carries an ascription `(e : T)` to the same ring T
    (ℤ, ℚ, ℝ, ℂ) and none to ℕ. Lean's binop%/binrel% elaborator then casts every ℕ leaf to T
    (`(r : ℤ) = a + 1` is `↑r = ↑a + 1`), so the equation is a polynomial identity over the cast
    atoms ↑v and no truncated subtraction occurs. Returns T or None."""
    seen = set()
    for st in list(hyp_texts) + [goal_txt]:
        try:
            l, r = split_equation(st)
            tys = ascriptions(parse_term(l)) + ascriptions(parse_term(r))
        except Skip:
            return None
        tys = {CONCRETE.get(t.strip(), t.strip()) for t in tys}
        if not tys:
            return None
        seen |= tys
    if len(seen) != 1:
        return None
    (t,) = seen
    return t if t in ("ℤ", "ℚ", "ℝ", "ℂ") else None


def _statement(B, goal_txt, rec, cert_terms=()):
    """Carrier, polynomial hypotheses and goal. Sets rec fields; returns (ctx, hyps, goal)."""
    for nm, ty, kind in B["others"]:
        if kind == "inequality":
            raise Skip("inequality", f"hypothesis {nm} : {ty}")
        raise Skip("proof_term" if kind == "quantified" else "parse", f"hypothesis {nm} : {ty}")
    carriers = set(B["vars"].values())
    if len(carriers) > 1:
        raise Skip("mixed_types", ", ".join(sorted(carriers)))
    if not B["hyps"]:
        # a certificate that names identifiers other than bound variables uses proof terms
        # (an axiom such as `bad a`); otherwise the goal is a pure ring identity
        for t in cert_terms:
            try:
                extra = identifiers(parse_term(t)) - set(B["vars"])
            except Skip:
                continue
            if extra:
                raise Skip("proof_term", f"no hypotheses; the certificate applies {', '.join(sorted(extra))}")
        raise Skip("no_hypotheses", "")
    carrier = next(iter(carriers)) if carriers else None
    if carrier is None:
        tv = list(B["tyvars"])
        carrier = tv[0] if tv else None
    cast_flag = set()
    if carrier == "ℕ":
        t = cast_carrier([st for _, st in B["hyps"]], goal_txt)
        if t is None:
            raise Skip("semiring_nat", "")
        carrier, cast_flag = t, {"cast_atoms", "nat_variables_cast"}
    if carrier in CONCRETE.values():
        is_field = carrier in FIELDS
        ring_desc = carrier if not cast_flag else f"{carrier} (ℕ variables cast to {carrier})"
    else:
        classes = B["tyvars"].get(carrier, [])
        if not any(c in RING_CLASSES for c in classes):
            raise Skip("module" if any(c in NONRING_CLASSES for c in classes) else "parse",
                       f"carrier {carrier} with classes {classes}")
        is_field = "Field" in classes or "LinearOrderedField" in classes
        ring_desc = f"{carrier} with [{', '.join(classes)}]"
    rec["carrier"] = carrier
    rec["ring"] = ring_desc
    rec["is_field"] = is_field
    ctx = {"vars": B["vars"], "field": is_field, "flags": set(cast_flag)}
    hyps = []
    for nm, st in B["hyps"]:
        l, r = split_equation(st)
        hyps.append({"name": nm, "lhs": to_poly(parse_term(l), ctx), "rhs": to_poly(parse_term(r), ctx),
                     "text": " ".join(st.split())})
    gl, gr = split_equation(goal_txt)
    goal = {"lhs": to_poly(parse_term(gl), ctx), "rhs": to_poly(parse_term(gr), ctx)}
    rec["vars"] = list(B["vars"])
    rec["hyps"] = hyps
    rec["goal"] = goal
    rec["flags"] = sorted(ctx["flags"])
    return ctx, hyps, goal


def steps_source(steps) -> str:
    out = []
    for s in steps:
        t = "linear_combination"
        if s["norm"]:
            t += f" (norm := {s['norm']})"
        if s["exp"] != 1:
            t += f" (exp := {s['exp']})"
        if s["term"]:
            t += " " + s["term"]
        out.append(t)
    return "; ".join(out)


def proof_kind(proof: str) -> str:
    p = " ".join(proof.split())
    for k in ("linear_combination", "grobner", "nlinarith", "polyrith", "test_polyrith"):
        if re.search(r"\b" + k + r"\b", p):
            return k
    return "other"


_STR = re.compile(r'"((?:[^"\\]|\\.)*)"', re.S)


def polyrith_test_steps(proof: str):
    """Lean 3 test of polyrith (commented out in Mathlib 4): the recorded polyrith output is the
    last string argument of `test_polyrith`, e.g. "linear_combination h1 - 2 * h2"; for
    `test_sage_output` the certificate is the linear_combination tactic on the next line."""
    p = proof.strip()
    if p.startswith("by"):
        p = p[2:]
    calls = re.findall(r"\b(test_polyrith|test_sage_output|create_polyrith_test|polyrith)\b", p)
    if not calls:
        raise Skip("no_certificate", "no recorded polyrith output")
    if re.search(r"\bhave\b|\bcontrapose", p):
        raise Skip("subgoal", "certificates for have/contrapose subgoals")
    if calls[0] in ("create_polyrith_test", "polyrith"):
        raise Skip("no_certificate", f"{calls[0]} without a recorded output")
    if calls[0] == "test_polyrith":
        strs = _STR.findall(p)
        out = strs[-1]
        if not out.startswith("linear_combination"):
            raise Skip("parse", "unexpected test_polyrith output")
        return [parse_lc_call(out)]
    # test_sage_output "..." then linear_combination ...
    rest = _STR.sub(" ", p)
    m = re.search(r"\blinear_combination\b.*", rest, re.S)
    if not m:
        raise Skip("no_certificate", "test_sage_output without a linear_combination")
    return [parse_lc_call(" ".join(m.group(0).split()))]


def uncomment_lean3_region(src: str, stop_marker: str) -> tuple[str, int]:
    """For the archived polyrith test: take the lines before `stop_marker`, strip a leading
    '-- ' (or '--') so the recorded tests become code; lines keep their numbers."""
    out = []
    lines = src.split("\n")
    stop = len(lines)
    for i, ln in enumerate(lines):
        if stop_marker in ln:
            stop = i
            break
    for i, ln in enumerate(lines):
        if i >= stop:
            out.append("")
            continue
        if ln.startswith("-- "):
            out.append(ln[3:])
        elif ln.startswith("--"):
            out.append(ln[2:])
        else:
            out.append("" if ln.startswith(("/-", "-/")) or i < 10 else ln)
    return "\n".join(out), stop


def docstring_code_block(src: str, anchor: str) -> tuple[str, int]:
    """The first ``` code block after `anchor` (a docstring line); returns (text, first line no.)"""
    i = src.index(anchor)
    a = src.index("```\n", i) + 4
    b = src.index("\n```", a)
    first_line = src[:a].count("\n") + 1
    return src[a:b], first_line


# --------------------------------------------------------------------------- rendering
def mono_str(mono) -> str:
    if not mono:
        return "1"
    return " * ".join(v if e == 1 else f"{v} ^ {e}" for v, e in mono)


def poly_str(p: dict, order=None) -> str:
    if not p:
        return "0"
    keys = sorted(p, key=lambda m: (-sum(e for _, e in m), m))
    parts = []
    for i, m in enumerate(keys):
        c = p[m]
        neg = c < 0
        a = -c if neg else c
        if m == ():
            body = str(a)
        elif a == 1:
            body = mono_str(m)
        else:
            body = f"{a} * {mono_str(m)}"
        if i == 0:
            parts.append(("-" if neg else "") + body)
        else:
            parts.append((" - " if neg else " + ") + body)
    return "".join(parts)
