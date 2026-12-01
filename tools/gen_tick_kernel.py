"""Generate source/evidence_citations/_column_ticks.py: the gutter witness in integer ticks (Astra round 19).

Usage: python tools/gen_tick_kernel.py --output kernel.py (Python 3.12).
BLOB: the git blob of the reference _column_model.py (0.8.0.dev36: 4b98466c1e0429c5b433ff48c81acd7aa6ed6664).

The decision rules are not rewritten by hand: the witness functions of the reference blob are copied with
their arithmetic specialized (AST transformation): coordinates in ticks of K = 400 D (D the largest
denominator of the inputs' binary64 values), so centres, half-widths, 57h/100, 2h/5, h/2, 7h/2, h/4 and
the placement midpoints are integers; every division is checked exact (_it_div). Placement u becomes the
displacement h*u in ticks. Order, ties, inclusivity and the first-veto order are those of the reference.
tick_witness() returns None for any input outside the contract (then the Fraction path decides).
A change of the reference geometry requires regenerating this module from the new blob and re-checking it
call by call (tools/check_equivalent.py) before it enters a version.
"""
import ast
import argparse
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAMES = set("""
    row_line _lines _fragments body_block partition _split_margin
    _order_margin _run_margin affix_data _affix_guards _ordinary_S
    _ordinary_L safety_radius local_safety_radius family_radii
""".split())
REDIRECT = NAMES | {"centre", "limits", "_vertical_band"}

HELPERS = '''
def _it_div(x, n):
    if x == INF:
        return INF
    assert type(x) is int and x % n == 0, (x, n)
    return x // n


def _it_mul(x, factor):
    if x == INF:
        return INF
    if type(factor) is int:
        return x * factor
    return _it_div(x * factor.numerator, factor.denominator)


def _it_centre(w):
    return _it_div(w[0] + w[2], 2), _it_div(w[1] + w[3], 2)


def _it_limits(rb, tracks, h, u=0):
    # In this kernel u is the displacement h*u, in ticks.
    return (rb[0] - h - u,
            tracks[0][0] - h - u,
            max(t[2] for t in tracks) + 2*h + u)


class _TickWords(list):
    pass


def _it__vertical_band(words, top, bottom):
    key = top, bottom
    if key not in words.bands:
        words.bands[key] = tuple(
            i for i, w in enumerate(words)
            if top < _it_centre(w)[1] <= bottom and w[4].strip()
        )
    return words.bands[key]


def _tick_inputs(words, row_box, height):
    if type(height) is not float or not math.isfinite(height) or height <= 0:
        return None
    if len(row_box) != 4:
        return None
    den = 1

    def ratios(values):
        nonlocal den
        result = []
        for v in values:
            if type(v) is not float or not math.isfinite(v):
                return None
            a, b = v.as_integer_ratio()
            if max(a.bit_length(), b.bit_length()) > 200:
                return None
            den = max(den, b)
            result.append((a, b))
        return result

    fixed = ratios((*row_box, height))
    if fixed is None:
        return None
    boxes = []
    for w in words:
        if type(w) not in (tuple, list) or len(w) < 7 or type(w[4]) is not str:
            return None
        r = ratios(w[:4])
        if r is None or w[0] > w[2] or w[1] > w[3]:
            return None
        boxes.append(r)
    k = 400 * den

    def ticks(r):
        return tuple(a * _it_div(k, b) for a, b in r)

    result = _TickWords(ticks(r) + tuple(w[4:]) for r, w in zip(boxes, words))
    result.bands = {}
    *rb, h = ticks(fixed)
    return result, tuple(rb), h, k


# Whether column_witness_uncached() tries the integer kernel first (0.8.0.dev38). Off for arms that
# replace a reference witness function (the generated call graph would bypass the replacement).
TICK_KERNEL = True


def reference_in_force():
    """Whether _column_model is exactly as imported: no function replaced, no flag rebound, no name
    added (0.8.0.dev40). An ablation that alters the reference witness thus turns the kernel off."""
    from . import _column_model
    now = {n: id(v) for n, v in vars(_column_model).items() if n != '_PRISTINE'}
    return now == _column_model._PRISTINE


def tick_witness(words, header, row_box, cells, selected, height, figure):
    """The gutter witness of column_witness_uncached() in integer ticks: the same radius (heights),
    rounded and clamped the same way, or None when the inputs leave the contract or the reference
    witness code is not the one in force (reference_in_force)."""
    if not reference_in_force():
        return None
    # Canonical word ids only (0.8.0.dev42): the reference converts by enumerate() position, so an
    # alias such as -1 for the last word is decided there, not here.
    n = len(words) if type(words) in (tuple, list) else -1
    canonical = lambda ids: (type(ids) in (tuple, list) and bool(ids)
                             and all(type(i) is int and 0 <= i < n for i in ids))
    if (n < 0 or not canonical(header) or type(cells) not in (tuple, list)
            or type(selected) is not int or not 0 <= selected < len(cells)
            or not all(canonical(c) for c in cells)):
        return None
    inp = _tick_inputs(words, row_box, height)
    if inp is None:
        return None
    w, rb, h, _ = inp
    points = max(_it_family_radii(w, header, rb, cells, selected, h, is_figure=figure))
    if points == INF:
        return None  # the reference path handles it
    if 50 * points < h:
        return 0
    safe = Fraction(points, h)
    if safe > Fraction(sys.float_info.max):
        return sys.float_info.max
    f = float(safe)
    return math.nextafter(f, 0.) if Fraction(f) > safe else f
'''


def name(s):
    return ast.Name(s, ast.Load())


def call(s, *args):
    return ast.Call(name(s), list(args), [])


class Specialize(ast.NodeTransformer):
    family = False

    def visit_Name(self, node):
        if node.id in REDIRECT:
            return name("_it_" + node.id)
        if self.family and node.id == "BOUNDARY_WIDTH":
            return call("_it_mul", name("height"), node)
        return node

    def visit_Constant(self, node):
        if type(node.value) is float and node.value == 0:
            return ast.Constant(0)
        return node

    def visit_Call(self, node):
        node = self.generic_visit(node)
        if isinstance(node.func, ast.Name) and node.func.id == "Fraction":
            assert len(node.args) == 1 and not node.keywords
            return node.args[0]
        return node

    def visit_BinOp(self, node):
        node = self.generic_visit(node)
        a, b = node.left, node.right
        if isinstance(node.op, ast.Div):
            if self.family and isinstance(b, ast.Name) and b.id == "height":
                return a  # family event = distance / h  ->  displacement in ticks
            assert isinstance(b, ast.Constant) and b.value == 2, ast.unparse(node)
            return call("_it_div", a, b)
        if isinstance(node.op, ast.Mult) and isinstance(a, ast.Name):
            if a.id in {"RUN_T", "LINE_SEP", "HALF", "ROW_LIKE", "t", "gutter", "gap"}:
                return call("_it_mul", b, a)
        return node


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    data = (ROOT / "tools/kernel_reference.py").read_bytes()
    blob = hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()
    if blob != "4b98466c1e0429c5b433ff48c81acd7aa6ed6664":
        raise ValueError("Reference source differs from the frozen generator input")
    source = data.decode("utf-8")
    tree = ast.parse(source)
    generated = []
    for fn in tree.body:
        if not isinstance(fn, ast.FunctionDef) or fn.name not in NAMES:
            continue
        tx = Specialize()
        tx.family = fn.name == "family_radii"
        fn.name = "_it_" + fn.name
        if ast.get_docstring(fn):
            fn.body.pop(0)
        fn = tx.visit(fn)
        generated.append(ast.unparse(ast.fix_missing_locations(fn)))
    assert len(generated) == len(NAMES), len(generated)
    body = HELPERS + "\n\n" + "\n\n\n".join(generated) + "\n"
    defined = {n.name for n in ast.parse(body).body if isinstance(n, (ast.FunctionDef, ast.ClassDef))} | {"TICK_KERNEL"}
    used = {n.id for n in ast.walk(ast.parse(body)) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    top = set()
    for n in tree.body:
        if isinstance(n, (ast.FunctionDef, ast.ClassDef)):
            top.add(n.name)
        elif isinstance(n, ast.Assign):
            top |= {t.id for t in n.targets if isinstance(t, ast.Name)}
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            top |= {(a.asname or a.name).split(".")[0] for a in n.names}
    imports = sorted((used & top) - defined - {"Fraction", "math", "sys"})
    head = (f'"""Generated by tools/gen_tick_kernel.py from blob {blob} (_column_model.py): the gutter\n'
            'witness in integer ticks. Do not edit by hand; regenerate and re-check call by call."""\n'
            "from fractions import Fraction\nimport math\nimport sys\n\n"
            f"from ._column_model import {', '.join(imports)}  # noqa: F401\n")
    generated_bytes = (head + body).encode("utf-8")
    if args.output:
        args.output.write_bytes(generated_bytes)
    else:
        sys.stdout.buffer.write(generated_bytes)


if __name__ == "__main__":
    main()
