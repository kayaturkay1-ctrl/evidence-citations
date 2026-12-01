"""Freeze test of FULL_PAGE_PARENT (0.8.0.dev45) on the fixtures named by the adoption criterion (Astra round 23):
partial source, wrong page and duplicate row. Public API only, synthetic PDFs.

Usage: PYTHONPATH=../../tmp/citation_review_env py -3.12 tools/test_parent_fixtures.py WHEEL
Each case runs with the rule on and off. Passing means:
- no false approval with the rule on;
- on the partial-source, wrong-page and duplicate-row fixtures the rule changes no decision (it authorizes
  nothing there that the unique-span rule did not);
- the full-source true claims are approved with the rule on.
The case 'duplicate row, other table source' (the cited passage is the lower table; the claim is true of the
upper table, which prints the same row text) was approved by 0.8.0.dev46 and earlier, with either rule
setting: a segment containing the row's text stood for the row even when the page printed that text twice.
0.8.0.dev47 (UNIQUE_LITERAL_PARENT) accepts that shortcut only for text printed once on the page.
"""
import sys
import tempfile
from pathlib import Path


def build(folder):
    import pymupdf as fitz
    single = Path(folder) / "single.pdf"
    with fitz.open() as d:
        page = d.new_page()
        cells = [("Site", "Yield kg", "Loss kg"), ("Site 1", "10", "81"), ("Site 2", "20", "82"), ("Site 3", "30", "83")]
        for r, row in enumerate(cells):
            for c, text in enumerate(row):
                page.insert_text(((45, 240, 350)[c], 45 + 22 * r), text, fontsize=10)
        d.new_page().insert_text((45, 45), "This page contains no measurements.")
        d.save(single)
    dup = Path(folder) / "duplicate.pdf"
    with fitz.open() as d:
        page = d.new_page()
        top = [("Site", "Yield kg", "Loss kg"), ("Site 1", "10", "81"), ("Site 2", "20", "82")]
        low = [("Site", "Rain mm", "Wind kmh"), ("Site 2", "20", "82"), ("Site 4", "40", "84")]
        for base, rows in ((45, top), (300, low)):
            for r, row in enumerate(rows):
                for c, text in enumerate(row):
                    page.insert_text(((45, 240, 350)[c], base + 22 * r), text, fontsize=10)
        d.save(dup)
    return single, dup


def cases(single, dup):
    import pymupdf as fitz
    with fitz.open(single) as d:
        text, second = d[0].get_text(), d[1].get_text()
    with fitz.open(dup) as d:
        dtext = d[0].get_text()
    q = "Site 2 20 82"
    partial = text[text.index("Site 2"):text.index("82") + 2]
    low = dtext[dtext.index("Site", dtext.index("Rain") - 10):]
    out = [
        # (fixture class, name, pdf, statement, quote, passage, source page, expected)
        ("full", "full source", single, "The Yield kg for Site 2 is 20.", q, text, 1, True),
        ("full", "full source, loss", single, "The Loss kg for Site 2 is 82.", q, text, 1, True),
        ("full", "full source, wrong value", single, "The Yield kg for Site 2 is 82.", q, text, 1, False),
        ("full", "full source, wrong row", single, "The Yield kg for Site 2 is 20.", "Site 1 10 81", text, 1, False),
        ("partial", "partial source", single, "The Yield kg for Site 2 is 20.", q, partial, 1, True),
        ("partial", "partial trailing cell", single, "The Yield kg for Site 2 is 20.", q, partial[:-1], 1, False),
        ("partial", "partial first label", single, "The Yield kg for Site 2 is 20.", q, partial[1:], 1, False),
        ("wrong_page", "other source page", single, "The Yield kg for Site 2 is 20.", q, text, 2, False),
        ("wrong_page", "second page text", single, "The Yield kg for Site 2 is 20.", q, second, 2, False),
        ("duplicate", "duplicate row, top heading", dup, "The Yield kg for Site 2 is 20.", q, dtext, 1, True),
        ("duplicate", "duplicate row, low heading", dup, "The Rain mm for Site 2 is 20.", q, dtext, 1, True),
        ("duplicate", "duplicate row, crossed heading", dup, "The Wind kmh for Site 2 is 20.", q, dtext, 1, False),
        ("duplicate", "duplicate row, crossed value", dup, "The Loss kg for Site 2 is 20.", q, dtext, 1, False),
        ("duplicate", "duplicate row, other table source", dup, "The Yield kg for Site 2 is 20.", q, low, 1, False),
    ]
    return out


def main():
    wheel = Path(sys.argv[1]).resolve()
    sys.path.insert(0, str(wheel))
    from evidence_citations import CitationEngine, Segment, Source
    from evidence_citations import _physical_relations as pr
    assert str(wheel) in pr.__file__
    results = {}
    with tempfile.TemporaryDirectory() as folder:
        single, dup = build(folder)
        todo = cases(single, dup)
        for rule in (True, False):
            pr.FULL_PAGE_PARENT = rule
            for cls, name, pdf, statement, quote, passage, page, expected in todo:
                with CitationEngine(mode="strict", alignment="deterministic") as engine:
                    engine.register_pdf(pdf, document_id="pdf")
                    source = Source(id="s", parent_id=0, document_id="pdf", passage=passage,
                                    segments=[Segment(text=passage, page=page)])
                    try:
                        r = engine.verify_answer(statement, sources=[source], citations=[dict(
                            record_id="r", source_id="s", page=1, answer=statement, quote=quote, context=quote)],
                            fallback=False, timeout=12)
                        ok = bool(r.claims) and all(c["verdict"] == "supports" for c in r.claims)
                        ok = ok and any(c.get("verified") for c in r.citations)
                    except Exception as exc:
                        ok = f"error {type(exc).__name__}"
                    results[rule, name] = ok
        pr.FULL_PAGE_PARENT = True
        bad = []
        for cls, name, pdf, statement, quote, passage, page, expected in todo:
            on, off = results[True, name], results[False, name]
            print(f"{cls:10} {name:36} expected {expected!s:5} on {on!s:5} off {off!s:5}")
            if on is True and not expected:
                bad.append(("false approval", name))
            if cls in ("partial", "wrong_page", "duplicate") and on != off:
                bad.append(("rule changed a fixture decision", name))
            if cls == "full" and expected and on is not True:
                bad.append(("full-source true claim not approved", name))
            if isinstance(on, str):
                bad.append(("error", name))
    print("FAIL" if bad else "PASS", bad)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
