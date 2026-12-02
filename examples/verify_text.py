"""Check claims against a plain-text source, without a PDF (text_only mode)."""
from evidence_citations import CitationEngine, Segment, Source

PASSAGE = (
    "Revenue reached $10 million in 2024. "
    "Operating costs did not increase in 2024. "
    "Management said revenue may increase next year. "
    "The company acquired a French firm in March."
)

CASES = [
    # (claim, quotation the answer cites)
    ("Revenue reached $10 million in 2024.", "Revenue reached $10 million in 2024."),
    ("Revenue reached $20 million in 2024.", "Revenue reached $10 million in 2024."),
    ("Operating costs increased in 2024.", "Operating costs did not increase in 2024."),
    ("Revenue will increase next year.", "Management said revenue may increase next year."),
    ("The company purchased a French business.", "The company acquired a French firm in March."),
    ("Revenue reached $10 million in 2024.", "Revenue reached $10 million in 2025."),
]


def main():
    source = Source(id="report", parent_id=0, passage=PASSAGE, segments=[Segment(text=PASSAGE)])
    with CitationEngine(mode="text_only") as engine:
        for claim, quote in CASES:
            citation = dict(record_id="r", source_id="report", answer=claim, quote=quote, context=quote)
            result = engine.verify_answer(claim, sources=[source], citations=[citation], fallback=False)
            verified = any(c.get("verified") for c in result.citations)
            reasons = [r for c in result.claims for r in c["reasons"]]
            decision = "supported" if verified and not reasons else "withheld"
            print(f"{decision:9} {', '.join(reasons) or '-':30} {claim}")


if __name__ == "__main__":
    main()
