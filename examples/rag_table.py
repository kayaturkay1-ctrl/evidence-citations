"""Check the table numbers in a model answer against the cited PDF page, as in a RAG pipeline (strict mode)."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import pymupdf
from evidence_citations import CitationEngine, Segment, Source, parse_records

# A one-page report. The North row prints 158 under both years.
ROWS = [("Region", "2023", "2024"), ("North", "158", "158"), ("South", "120", "133")]
X = (45, 240, 330)

# What the model returned: the answer and its citation records. The two table claims use the
# two supported forms, and each quote copies the whole printed row.
CLAIMS = [
    ("The 2024 for North is 158.", "North 158 158"),
    ("For South, column 2024, the table lists 120.", "South 120 133"),
]
ANSWER = " ".join(claim for claim, _ in CLAIMS)
CITATIONS_JSON = json.dumps({"citations": [
    {"answer": claim, "source_id": "report", "quote": quote, "page": 1} for claim, quote in CLAIMS]})


def write_report(path):
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        for i, row in enumerate(ROWS):
            for x, text in zip(X, row):
                page.insert_text((x, 45 + 22 * i), text, fontsize=10)
        pdf.save(path)


def main():
    with TemporaryDirectory() as folder:
        path = Path(folder) / "report.pdf"
        write_report(path)
        with pymupdf.open(path) as pdf:
            passage = pdf[0].get_text()  # the text your retriever returned for page 1

        with CitationEngine(mode="strict") as engine:
            engine.register_pdf(path, document_id="report")  # keep the original PDF and its page
            sources = [Source(id="report", parent_id=0, document_id="report", passage=passage,
                              segments=[Segment(text=passage, page=1)])]
            result = engine.verify_answer(ANSWER, sources=sources,
                                          citations=parse_records(CITATIONS_JSON), fallback=False)

    for (claim, _), verdict, link in zip(CLAIMS, result.claims, result.audit):
        cell = link.get("support_details") or {}
        if cell.get("regions"):
            column = ROWS[0][X.index(round(cell["regions"][-1][0]))]
            found = f"cell {cell['observed']} under {column}"
        else:
            found = "no table cell"
        reason = ", ".join(verdict["reasons"]) or "-"
        print(f"{verdict['verdict']:<13}{reason:<24}{found:<21}{claim}")


if __name__ == "__main__":
    main()
