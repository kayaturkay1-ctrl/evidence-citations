"""Verify two claims against the same row of a small, locally generated PDF."""
from pathlib import Path
from tempfile import TemporaryDirectory

import pymupdf
from evidence_citations import CitationEngine, Segment, Source


def write_example(path):
    rows = [
        ("Site", "Yield kg", "Loss kg"),
        ("Site 1", "10", "81"),
        ("Site 2", "20", "82"),
        ("Site 3", "30", "83"),
    ]
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        for i, row in enumerate(rows):
            for x, text in zip((45, 240, 350), row):
                page.insert_text((x, 45 + 22 * i), text, fontsize=10)
        pdf.save(path)



def main():
    with TemporaryDirectory() as folder:
        path = Path(folder) / "sites.pdf"
        write_example(path)
        with pymupdf.open(path) as pdf:
            passage = pdf[0].get_text()

        with CitationEngine(mode="strict", alignment="deterministic") as engine:
            engine.register_pdf(path, document_id="sites")
            source = Source(id="s", parent_id=0, document_id="sites", passage=passage,
                            segments=[Segment(text=passage, page=1)])
            quote = "Site 2 20 82"
            for value in (20, 82):
                claim = f"The Yield kg for Site 2 is {value}."
                citation = dict(record_id="r", source_id="s", page=1, answer=claim,
                                quote=quote, context=quote)
                result = engine.verify_answer(claim, sources=[source],
                                              citations=[citation], fallback=False)
                located = any(c.get("verified") for c in result.citations)
                supported = bool(result.claims) and all(
                    c["verdict"] == "supports" for c in result.claims
                )
                print(value, "approved" if located and supported else "withheld")


if __name__ == "__main__":
    main()
