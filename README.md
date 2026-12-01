# Evidence Citations

Verify a numerical claim against a **specific cell in a born-digital PDF table**. The local table selector uses the row label, column heading, quotation and page geometry to select a cell before comparing its printed value with the claim. It can withhold approval when the evidence is ambiguous. It runs on a CPU.

This repository accompanies *Physical Cell Attribution for Numerical Claim Verification in PDF Tables*. The public Python distribution is **0.9.0.post1**, a packaging release of the 0.9.0 research engine. The 52 Python implementation modules match the modules in the frozen study wheel byte for byte. The public distribution has new packaging metadata and its own file hashes. The study's original wheel SHA-256 is `7d02bbe6ac83f2b07458b2d5b3f994089c41c6317a1f9d6b3ce393125d5b64f7`.

## What did the study find?

On three blind panels the study measured **cell-audited coverage**: the proportion of eligible plain positive claims that the verifier approved and whose selected words passed the independent coordinate audit. Observing the right number in a different cell cannot earn a pass. The table shows the paired comparison of the local verifier with the Docling grid on annotation-simple plain positives.

| Panel | Eligible | Local | Docling grid | Difference in percentage points [95% cluster-bootstrap interval] |
|---|---:|---:|---:|---|
| P1 · new PubTables-1M works | 244 | 183 | 121 | +25.4 [+16.9, +34.2] |
| P2 · new FinTabNet issuer families | 114 | 80 | 24 | +49.1 [+36.0, +62.3] |
| P2 · same targets, all-word sensitivity | 114 | 66 | 21 | +39.5 [+26.4, +53.1] |
| P3 · PubTables-1M journal holdout | 245 | 167 | 149 | +7.3 [−2.5, +17.0] |

P2's all-word analysis counts every selected row word, including leaders. P3's interval includes zero. The panels were held out from verifier development within two dataset families. They do not establish an advantage across all PDF tables or all recognizers.

**Reproduce the published table** from a repository checkout with Python 3.12:

```sh
python -B evaluation/tools/table1.py
```

This command uses the recorded cluster counts and checks estimates and intervals against the archived aggregates. It requires neither a GPU nor downloads. It does not rerun PDF extraction. The [public scoring deposit](https://doi.org/10.5281/zenodo.24731971) includes the scorer, aggregate outcomes for eight arms and timings. The separately deposited [full research archive](https://doi.org/10.5281/zenodo.24726819) has restricted file access. Its manifests and logs are needed to repeat the individual coordinate audits. The upstream PDFs are obtained separately.

## Install and use the library

Requires Python 3.10 or later. To install from this release's source, clone this repository, select tag `v0.9.0.post1`, then run:

```sh
python -m pip install ".[pdf]"
```

The `pdf` extra installs PyMuPDF. The study used Python 3.12.10 and PyMuPDF 1.26.6. A prebuilt wheel and source distribution are provided on the [GitHub release page](https://github.com/kayaturkay1-ctrl/evidence-citations/releases/tag/v0.9.0.post1).

Here is the public API used by the source-authority fixtures. It takes the PDF, the authorized passage on a one-based page, the claim and the quotation as explicit inputs.

```python
from evidence_citations import CitationEngine, Segment, Source

def verify_table_claim(pdf_path, page, passage, statement, quotation):
    with CitationEngine(mode="strict", alignment="deterministic") as engine:
        engine.register_pdf(pdf_path, document_id="document")
        source = Source(id="s", parent_id=0, document_id="document",
                        passage=passage, segments=[Segment(text=passage, page=page)])
        return engine.verify_answer(
            statement, sources=[source],
            citations=[dict(record_id="r", source_id="s", page=page,
                            answer=statement, quote=quotation, context=quotation)],
            fallback=False,
        )
```

Inspect the returned `claims` for verdicts and `citations` for verified locations. Supply text extracted from the authorized page. Scanned pages requiring OCR and open-ended semantic entailment are outside this table evaluation.

## Existing tests and what they check

* **Source authority on PDFs.** The original study fixture draws a table in which Site 2 has yield 20 and loss 82. Claiming a yield of 82 puts a genuine row value under the wrong heading. Other cases supply the wrong page, a truncated passage, or a duplicate row in another table. The test checks that these situations cannot acquire an unsupported approval. [Fixture and original assertions](https://github.com/kayaturkay1-ctrl/evidence-citations/blob/v0.9.0.post1/tests/test_parent_fixtures.py).
* **Numerical comparison.** The archived comparator oracle enumerates 867 must-support, 954 must-not-support and 14 either-verdict pairs. The frozen wheel passed strict verdict checking. These counts describe the enumerated inputs and do not estimate the error rate on arbitrary PDFs. [Original oracle](https://github.com/kayaturkay1-ctrl/evidence-citations/blob/v0.9.0.post1/evaluation/tools/test_comparison_oracle.py).
* **Scoring.** The scorer's existing synthetic self-test checks duplicate or missing jobs, restricted false-control denominators, and coordinate or ancestor failures. The paired table above is a separate calculation on the real study outcomes.

To run the existing checks yourself from a checkout, substitute the actual wheel path for `PATH_TO_WHEEL`. The two wheel commands use the modules inside that wheel. The PDF fixtures also require PyMuPDF.

```sh
python -B tests/test_parent_fixtures.py PATH_TO_WHEEL
python -B evaluation/tools/test_comparison_oracle.py --strict-verdicts --source PATH_TO_WHEEL
python -B evaluation/tools/score_v090.py selftest
```

## Source and licences

The engine is licensed under GNU AGPL-3.0-only. The Python package does not bundle PyMuPDF. The evaluation tools use Apache-2.0 and the author's public panel results use CDLA-Permissive-2.0. See the [component notice](https://github.com/kayaturkay1-ctrl/evidence-citations/blob/v0.9.0.post1/COMPONENTS.txt) and the [scoring release's licence map](https://github.com/kayaturkay1-ctrl/evidence-citations/blob/v0.9.0.post1/evaluation/LICENSE.md). The repository includes the arithmetic kernel generator and its original input under `tools/`; use Python 3.12 to regenerate the module. The public library distribution excludes the evaluation data.
