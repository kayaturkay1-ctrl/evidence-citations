"""Verify a model answer whose citations arrive separately, as in a RAG pipeline (text_only mode)."""
from evidence_citations import CitationEngine, Segment, Source, generation_instructions, parse_records

# 1. Add these rules to the model's instructions. They ask for citation records
#    returned separately from the visible answer.
PROMPT_RULES = generation_instructions()

# 2. The sources your retriever passed to the model. Only these authorize evidence.
PASSAGE = "Revenue reached $10 million in 2024. Operating costs did not increase in 2024."
SOURCES = [Source(id="annual-report", parent_id=0, passage=PASSAGE, segments=[Segment(text=PASSAGE)])]

# 3. What the model returned: the answer and its citation channel.
ANSWER = "Revenue reached $10 million in 2024. Operating costs increased in 2024."
CITATIONS_JSON = """{"citations": [
  {"answer": "Revenue reached $10 million in 2024.", "source_id": "annual-report",
   "quote": "Revenue reached $10 million in 2024."},
  {"answer": "Operating costs increased in 2024.", "source_id": "annual-report",
   "quote": "Operating costs did not increase in 2024."}
]}"""


def main():
    records = parse_records(CITATIONS_JSON)
    with CitationEngine(mode="text_only") as engine:
        result = engine.verify_answer(ANSWER, sources=SOURCES, citations=records, fallback=False)
    for claim in result.claims:
        print(claim["claim_id"], claim["verdict"], ", ".join(claim["reasons"]) or "-")


if __name__ == "__main__":
    main()
