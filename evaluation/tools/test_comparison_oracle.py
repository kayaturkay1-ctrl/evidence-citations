"""Independent semantic and coverage controls for cell_value_verdict (Astra round 20).

Usage: PYTHONIOENCODING=utf-8 py -3.12 tools/test_comparison_oracle.py [--strict-verdicts] [--source DIR]
Expectations are derived from the intended semantics, never from the verifier: plain numerals are compared
literally (declared display aliases: full-width digits and whitespace normalization may support), currency
amounts as exact quantities with the same sign, scale, currency, unit, relation and period. Labels:
must-support (a withhold is a coverage loss), must-not-support (a support is a false approval), either.
The default exit status fails on false approvals and lost supports; --strict-verdicts also on an
unjustified contradiction. A pass establishes behaviour on these enumerated pairs only; their failure
fraction is not an estimate of the comparator error rate on PDFs.
"""
from collections import Counter
from fractions import Fraction
from itertools import product
from pathlib import Path
import sys

S, I, C = "supports", "insufficient", "contradicts"
YES = (S,)
NO = (I,)
DIFF = (I, C)
MAY = (I, S)


def rule(allowed):
    if allowed == YES:
        return "must-support", allowed
    if S in allowed:
        return "either", allowed
    return "must-not-support", allowed


COEFS = [
    ("11", "11"), ("0011", "11"), ("1.20", "1.2"), ("0.01", "0.01"), ("1,234.50", "1234.5"),
    ("1,234,567", "1234567"), ("11.0000", "11"), ("10000000000000000000000000001", "10000000000000000000000000001"),
]
SCALES = [("", 1), ("thousand", 1000), ("million", 10**6), ("billion", 10**9), ("m", 10**6)]
FORMS = [("$", "", "USD"), ("USD ", "", "USD"), ("", " dollars", "USD"), ("€", "", "EUR"), ("", " EUR", "EUR"),
         ("GBP ", "", "GBP")]
SIGNS = ("unsigned", "-", "−", "accounting", "trailing")


def render(coef, scale, gap, form, sign):
    prefix, suffix, _ = form
    body = coef + (gap + scale if scale else "")
    if sign in ("-", "−"):
        return prefix + sign + body + suffix
    body = prefix + body + suffix
    if sign == "accounting":
        return "(" + body + ")"
    return body + ("-" if sign == "trailing" else "")


def examples():
    for a in ("11", "011", "1.00", "(11)", "1,234", "11%", "1²", "①", "5 m²"):
        yield a, a, YES

    for a, b in [("11", "011"), ("1", "1.00"), ("-1", "−1"), ("12", "١٢"),
                 ("1,234", "1234"), ("0", "-0"), ("1.2", "1.3")]:
        yield a, b, NO
    # Declared display aliases of a plain numeral (same number): full-width digits, whitespace.
    for a, b in [("12", "１２"), ("11", " 11 "), ("1  234", "1 234")]:
        yield a, b, MAY

    combinations = product(FORMS, SCALES, SIGNS, (" ", "  "))
    for idx, (form, scale, sign, gap) in enumerate(combinations):
        spelling, canonical = COEFS[idx % len(COEFS)]
        symbol, factor = scale
        value = Fraction(canonical)
        neighbor = str(value.numerator + 2)
        assert value * factor != Fraction(neighbor) * factor
        a = render(spelling, symbol, gap, form, sign)
        b = render(neighbor, symbol, gap, form, sign)
        yield a, a, YES
        if symbol:
            other_gap = "  " if gap == " " else " "
            yield a, render(spelling, symbol, other_gap, form, sign), YES
        yield a, b, DIFF if sign in ("unsigned", "-", "−") else NO

    for scale, factor in SCALES:
        a = render("11", scale, " ", FORMS[0], "unsigned")
        yield a, render("11", scale, " ", FORMS[3], "unsigned"), NO
        if factor != 1:
            yield a, "$11", NO
        for sign in SIGNS[1:]:
            b = render("11", scale, " ", FORMS[0], sign)
            yield a, b, DIFF if not scale and sign in ("-", "−") else NO

    for form in FORMS:
        for scale, factor in SCALES[1:]:
            expanded = Fraction("1.2") * factor
            assert expanded.denominator == 1
            a = render("1.2", scale, " ", form, "unsigned")
            b = render(str(expanded.numerator), scale, "  ", form, "unsigned")
            yield a, b, DIFF

    for form in FORMS:
        n = render("11", "", "", form, "unsigned")
        for r, other in (("<", "≤"), ("at least ", "at most ")):
            yield r + n, other + n, NO
        for period in (" per day", " per month", " per year"):
            yield n + period, n, NO
            yield n + period, n + period, YES
        for mark in ("̅", "​"):
            yield n.replace("11", "1" + mark + "1"), n, NO
        yield n.replace("11", "1²"), n.replace("11", "12"), NO

    for a, b in [
        ("$5", "5$"), ("−11 USD", "-11 USD"), ("$12", "$１２"), ("$12.5", "$12,5"), ("$12", "12 USD"),
        ("12 dollars", "USD 12"), ("€12", "12 EUR"), ("$12.00", "$12"), ("$0012", "$12"), ("$−11", "$-11"),
        ("$1,234.50", "$1234.50"), ("$-0.00", "$-0"), ("$0.00", "$0"), ("$1 234", "$1234"),
        ("$1 234 567", "$1234567"), ("$1 234.50", "$1234.50"), ("$1 234.50", "$1234.50"), ("$11.", "$11"),
        ("fee $12", "fee 12 USD"), ("$ 12.50", "12.5 USD"),
    ]:
        yield a, b, YES

    for digits in (27, 28, 29, 40, 80):
        a, b = ("1" + "0" * (digits - 2) + end for end in "12")
        for fmt in ("{}", "${}", "(${})", "-${}", "{} USD", "€{}", "$0.{}"):
            allowed = DIFF if fmt in ("${}", "{} USD", "€{}", "$0.{}") else NO
            yield fmt.format(a), fmt.format(b), allowed
        yield "$" + a, "$" + a + ".00", YES
        yield "$" + a, "$" + format(int(a), ","), YES

    yield "$0", "$-0", DIFF

    for a, b in [("$12", "$١٢"), ("($11)", "-$11"), ("11 USD-", "-11 USD"), ("$1 million", "1 m USD")]:
        yield a, b, MAY

    for a, b in [
        ("$1.2 million", "$1200000 million."), ("$1.2 million", "1200000 USD million"),
        ("$11", "$11 million."), ("$1 million", "$1000000"), ("$1.000", "$1"), ("USD 11", "USD 11 EUR"),
        ("$11", "C$11"), ("12", "1²"), ("12", "①②"), ("12", "1₂"), ("1⁄2", "½"),
        ("12", "1​2"), ("-12", "­12"), ("$0.1", "$0.1̅"), ("1 mg", "1 Mg"), ("1 mW", "1 MW"),
        ("1 MB", "1 Mb"), ("10 Pa", "10 pA"), ("≤ $10", "≰ $10"), ("< $10", "≤ $10"),
        ("$10", "at least $10"), ("$10", "$10%"), ("10%", "10‰"), ("$11 per month", "$11 per year"),
        ("$11", "$11 per year"), ("$11/kg", "$11/g"), ("fee $11", "fee $12"), ("$11?", "$11"), ("$11;", "$11"),
        ("$1,23,4", "$1234"), ("$11 per month", "$12 per month"), ("≤ $11", "≤ $12"),
        ("$11.", "$11 million."), ("less than $11", "at least $11"),
    ]:
        yield a, b, NO


def triples():
    seen = {}
    for a, b, allowed in examples():
        for pair in ((a, b), (b, a)):
            if pair in seen and seen[pair] != allowed:
                raise ValueError(("inconsistent oracle", pair, seen[pair], allowed))
            if pair not in seen:
                seen[pair] = allowed
                yield pair[0], pair[1], rule(allowed)


def main():
    source = Path(sys.argv[sys.argv.index("--source") + 1]) if "--source" in sys.argv else \
        Path(__file__).resolve().parents[1] / "source"
    sys.path.insert(0, str(source))
    from evidence_citations._physical_relations import cell_value_verdict

    counts, bad = Counter(), []
    for a, b, (label, allowed) in triples():
        got = cell_value_verdict(a, b)[0]
        counts[label] += 1
        if got in allowed:
            continue
        category = "overapproval" if got == S else "lost-support" if label == "must-support" else "verdict-contract"
        counts[category] += 1
        if counts[category] <= 6:
            bad.append((category, ascii(a), ascii(b), got, allowed))
    print(dict(counts))
    for example in bad:
        print(*example)
    strict = "--strict-verdicts" in sys.argv
    return int(bool(counts["overapproval"] or counts["lost-support"] or (strict and counts["verdict-contract"])))


if __name__ == "__main__":
    raise SystemExit(main())
