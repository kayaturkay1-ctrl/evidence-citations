# Evidence Citations

**Verify which cell a numerical claim cites in a PDF table.** The local verifier reads the row label, column heading and positions of the printed words. It selects the entry before it sees the claimed value. The lookup runs on a CPU and can work without a grid for the whole table.

![Indonesia row with two adjacent values of 158. Local lookup selected word 198 under the requested heading. The Docling grid selected word 199 in the next column.](https://raw.githubusercontent.com/kayaturkay1-ctrl/evidence-citations/3f058186a2431c371b86199ba9845896c472fbd0/docs/figures/which-158.png)

Both systems approved **158**. Both withheld approval when the claimed value was changed. Only one selected the cell marked by the independent XML reference. This recorded ICDAR development example is why the library keeps the **word IDs** behind a proposal: two identical verdicts can point a reader to two different places on a page.

[Compare all eight methods](#eight-methods-on-the-same-claims) · [How lookup works](#how-lookup-works) · [Try it on a PDF](#try-it-on-a-pdf) · [Reproduce the comparison](#reproduce-the-comparison)

## Results and runtime

### Eight methods on the same claims

Each panel column counts **correct claims that were both approved and traced to the reference cell**. The denominator in the heading includes every eligible plain claim, including abstentions. P1 holds out PubTables-1M articles, P2 FinTabNet issuer families and P3 PubTables-1M journals from verifier development.

| Method | P1 (244) | P2 (114) | P3 (245) | False approvals (1,497 controls) | Seconds/page (P1 / P2 / P3) |
|---|---:|---:|---:|---:|---|
| Local word geometry | 183 | 80 | 167 | 0 | 0.73 / 0.17 / 0.70 |
| Docling grid | 121 | 24 | 149 | 0 | 3.53 / 2.56 / 3.38 |
| Docling + local | 187 | 80 | 168 | 0 | 3.68 / 2.58 / 3.26 |
| PyMuPDF grid | 15 | 0 | 9 | 0 | 1.40 / 0.65 / 0.93 |
| PyMuPDF + local | 186 | 80 | 167 | 0 | 1.49 / 0.69 / 1.77 |
| TATR grid | 45 | 9 | 30 | 0 | 1.80 / 1.83 / 1.01 |
| TATR + local | 186 | 80 | 167 | 0 | 2.07 / 1.87 / 1.13 |
| Nearest-column baseline | 195 | 56 | 191 | 9 | 0.43 / 0.16 / 0.49 |

The false-approval column pools the separately scored, definitely false controls across panels: 718 same-row substitutions and 779 wrong-row requests. All nine false approvals by the nearest-column baseline were same-row substitutions. This distinction matters on P1 and P3, where that baseline also has the highest audited positive count. [P1 report][p1] · [P2 report][p2] · [P3 report][p3]

Times are end-to-end medians from three rounds on the study machine. Local word geometry, PyMuPDF and nearest-column lookup ran on CPU. Docling and TATR times include GPU grid production. Model initialization is excluded. [Timing data][timings]

### Primary comparison: local word geometry versus the Docling grid

![Cell-audited coverage on three holdouts. P1 local 183 of 244 versus Docling 121. P2 80 of 114 versus 24. P3 167 of 245 versus 149. The P3 interval crosses zero.](https://raw.githubusercontent.com/kayaturkay1-ctrl/evidence-citations/3f058186a2431c371b86199ba9845896c472fbd0/docs/figures/audited-coverage.png)

| Panel | Eligible claims | Local approved and audited | Docling grid approved and audited | Local minus Docling, percentage points [95% interval] |
|---|---:|---:|---:|---|
| P1 · PubTables-1M works | 244 | 183 | 121 | +25.4 [+16.9, +34.2] |
| P2 · FinTabNet issuer families | 114 | 80 | 24 | +49.1 [+36.0, +62.3] |
| P2 · same targets, all selected row words | 114 | 66 | 21 | +39.5 [+26.4, +53.1] |
| P3 · PubTables-1M journal holdout | 245 | 167 | 149 | +7.3 [−2.5, +17.0] |

The primary P2 audit can exempt designated dot leaders outside a text-tight row-label box. The sensitivity includes every selected word. On P3 the interval includes zero. [Design and panel definitions][evaluation]

## How lookup works

A claim asks for one entry. On a table that reads *Site 2 | 20 | 82*, the quotation “Site 2 20 82” identifies the row. The heading “Yield kg” identifies which measurement to check. Changing the claimed yield from 20 to 82 leaves the row, the heading and the selected cell unchanged.

**1. Bind the quotation to its source.** The caller supplies the PDF, page and passage the claim may cite. The verifier locates the quotation within that evidence. If a row label repeats, the quotation can distinguish its occurrences. A row printed in another table on the same page can have exactly the same text, which is why the authorized passage matters.

**2. Establish the column from nearby print.** The local selector finds candidate entries on the cited row and checks them against the named heading. Aligned peer rows, a heading row with distinct matches, or the **body-gutter test** can supply column evidence. A request naming a group heading also has to match its printed scope. The lookup can return a cell without assigning every word on the page to a table cell.

![Body-gutter test on the SEE finance table. Three peer rows support two separate horizontal spans. The 2012 heading and the Total entry of $4.6 overlap the same span. The $9.8 entry lies across the gutter.](https://raw.githubusercontent.com/kayaturkay1-ctrl/evidence-citations/3f058186a2431c371b86199ba9845896c472fbd0/docs/figures/body-gutter.png)

**Where the virtual column comes from.** In this financial statement, three other lines print amounts in the same two horizontal regions as the *Total* row. Project the ink from these lines onto the horizontal axis: their left and right edges vary, but a strip of whitespace persists between the two groups. That gives the verifier two candidate column spans. The heading *2012* overlaps just the first one; so does *$4.6*. Ask for *$9.8* under *2012* and the lookup still selects the words for *$4.6*.

<details>
<summary>Inside the body-gutter test: geometry, tolerances and abstention</summary>

- The unit `h` is the median height of the row-label words. Starting at the cited entries’ baseline, the verifier collects nearby body lines. A large vertical gap (over `3.5h`) or a figure-free line with text spanning two entry centres stops the walk.
- On a retained baseline, words less than `0.57h` apart join the same run, measured from its covered right edge. The verifier projects eligible fragments onto the horizontal axis and joins intervals with a gap below `0.5h`. Eligible detached currency signs fold into an amount to their right and percent signs into an amount to their left.
- Each entry of the cited row must meet exactly one span, and different entries must meet different spans. The heading’s horizontal extent must overlap only the proposed entry’s span. For a wrapped heading, at least one of its printed lines must overlap that span. Another body line must put ink in the selected span and in at least one other span.
- To check dependence on the crop, the verifier shifts the admission edges and the value cut together by up to `h/4`. It checks the placements where a word crosses a limit, the endpoints and intervening midpoints. All placements must identify the same entry, and the best horizontal margin must reach `h/50`. If this test declines, other enabled selection routes may still supply evidence.

The figure redraws the horizontal marks from the study’s SEE 2012 example. When the body-gutter route was disabled in the development ablation, this claim lost its proposal. Across development panels, disabling it lost 39 positive approvals in 25 tables and gained one elsewhere. [Column model][model] · [Local selector][selector]

</details>

**3. Compare the selected entry and retain its location.** The comparator reads the claimed value at this point. It handles ordinary numerals as printed, with declared display aliases, and recognized currency spellings as exact quantities with their qualifiers. The proposal records word IDs for the row label, heading and value, plus group headings where available. Claim support and quotation location are reported separately.

### What happens when a grid proposes a cell?

A grid supplies a reconstructed table. In the **grid-only** comparison, the verifier looks up the claim in that structure. The **hybrid** tries local lookup first and can also check a grid proposal against the printed row and heading. The **Docling grid** results below refer to our verifier using Docling’s table structure; the verifier issues the claim verdict.

![One column with a reference row and a lower row. The local verifier approved the reference cell. The Docling-grid proposal pointed lower and the claim was withheld.](https://raw.githubusercontent.com/kayaturkay1-ctrl/evidence-citations/3f058186a2431c371b86199ba9845896c472fbd0/docs/figures/different-row.png)

On this correct claim from the P1 holdout, both proposals identified the right heading. The Docling-grid proposal took the row label and value from lower on the page. Its quotation could not be located for that proposal, so the verifier withheld approval. The local proposal passed all three coordinate checks and the claim was approved. Auditing proposed cells even on withheld claims makes this kind of error visible. [P1 aggregate audit][p1] · [Per-job research archive, restricted access][full]

## Try it on a PDF

Install the library from PyPI on Python 3.10 or later:

```sh
python -m pip install evidence-citations
```

For PDF verification, install the PDF extra (it supplies PyMuPDF):

```sh
python -m pip install "evidence-citations[pdf]"
```

Download the [standalone example](https://github.com/kayaturkay1-ctrl/evidence-citations/blob/3f058186a2431c371b86199ba9845896c472fbd0/examples/verify_cell.py) as `verify_cell.py` and run `python verify_cell.py`. From a checkout, run `python examples/verify_cell.py`.

The example creates a temporary PDF, makes two claims about the yield at Site 2 and checks the same quotation for both. Expected output:

```text
20 approved
82 withheld
```

For your own document, register the file with `CitationEngine.register_pdf`, pass the authorized passage as a `Source` with its **one-based** page number, and call `verify_answer` with the statement and quotation. Read `result.citations` for the verified location and `result.claims` for support. The local table mode is intended for born-digital PDFs with extractable word positions.

<details>
<summary>Install this exact release from its GitHub wheel</summary>

```sh
python -m pip install "evidence-citations[pdf] @ https://github.com/kayaturkay1-ctrl/evidence-citations/releases/download/v0.9.0.post3/evidence_citations-0.9.0.post3-py3-none-any.whl"
```

The experiments used Python 3.12.10 and PyMuPDF 1.26.6. [Software release][release]

</details>

## Reproduce the comparison

```sh
python -B evaluation/tools/table1.py
```

Run this from the repository root. It reads the [paired outcomes by cluster][clusters], recomputes Table 1 and its cluster-bootstrap intervals, and checks them against the archived scores. It runs offline with the Python standard library. The [open Zenodo deposit][public] contains the statistical inputs, scorer and timing results. Repeating the word-level audit requires the [restricted manifests and per-job records][full]; rerunning extraction also requires the upstream PDFs.

<details>
<summary>Existing tests and what each checks</summary>

- The [source fixtures][fixture] build PDFs with a wrong-column value, a quote on another page, truncated evidence and identical row text in two different tables.
- The [comparator oracle][oracle] checks cases such as `1 mg` versus `1 Mg` and `12` versus `1²`. The study wheel passed strict verdict checking on 867 must-support, 954 must-not-support and 14 either-verdict pairs.
- The [scorer self-test][scorer] checks job completeness, control denominators and whether selected headings belong to the designated table.

To invoke the original checks, download the wheel from the [release][release] into the checkout and install the PDF extra:

```sh
python -B tests/test_parent_fixtures.py evidence_citations-0.9.0.post3-py3-none-any.whl
python -B evaluation/tools/test_comparison_oracle.py --strict-verdicts --source evidence_citations-0.9.0.post3-py3-none-any.whl
python -B evaluation/tools/score_v090.py selftest
```

</details>

## Citation and licensing

This repository accompanies *Physical Cell Attribution for Numerical Claim Verification in PDF Tables*. For the library, cite [Evidence Citations 0.9.0.post3][release] ([citation metadata][cite]). For the scoring tools and study results, cite [Zenodo · 10.5281/zenodo.24731971][public].

The 52 Python implementation modules in the public wheel are byte-identical to those in the study engine `0.9.0`. The packaging differs. The SHA-256 digest of the study wheel is `7d02bbe6ac83f2b07458b2d5b3f994089c41c6317a1f9d6b3ce393125d5b64f7`.

The engine is licensed under **AGPL-3.0-only**, the evaluation tools under **Apache-2.0**, and the author’s shareable study data under **CDLA-Permissive-2.0**. Upstream material retains its own terms. [Component notice][components] · [Evaluation licences][licenses]

[public]: https://doi.org/10.5281/zenodo.24731971
[full]: https://doi.org/10.5281/zenodo.24726819
[release]: https://github.com/kayaturkay1-ctrl/evidence-citations/releases/tag/v0.9.0.post3
[cite]: https://github.com/kayaturkay1-ctrl/evidence-citations/blob/v0.9.0.post3/CITATION.cff
[evaluation]: https://github.com/kayaturkay1-ctrl/evidence-citations/blob/v0.9.0.post3/evaluation/README.md
[clusters]: https://github.com/kayaturkay1-ctrl/evidence-citations/blob/v0.9.0.post3/evaluation/results/cluster_counts.csv
[fixture]: https://github.com/kayaturkay1-ctrl/evidence-citations/blob/v0.9.0.post3/tests/test_parent_fixtures.py
[oracle]: https://github.com/kayaturkay1-ctrl/evidence-citations/blob/v0.9.0.post3/evaluation/tools/test_comparison_oracle.py
[scorer]: https://github.com/kayaturkay1-ctrl/evidence-citations/blob/v0.9.0.post3/evaluation/tools/score_v090.py
[p1]: https://github.com/kayaturkay1-ctrl/evidence-citations/blob/v0.9.0.post3/evaluation/results/P1.json
[p2]: https://github.com/kayaturkay1-ctrl/evidence-citations/blob/v0.9.0.post3/evaluation/results/P2.json
[p3]: https://github.com/kayaturkay1-ctrl/evidence-citations/blob/v0.9.0.post3/evaluation/results/P3.json
[timings]: https://github.com/kayaturkay1-ctrl/evidence-citations/blob/v0.9.0.post3/evaluation/results/timing.json
[model]: https://github.com/kayaturkay1-ctrl/evidence-citations/blob/v0.9.0.post3/source/evidence_citations/_column_model.py
[selector]: https://github.com/kayaturkay1-ctrl/evidence-citations/blob/v0.9.0.post3/source/evidence_citations/_row_projection.py
[components]: https://github.com/kayaturkay1-ctrl/evidence-citations/blob/v0.9.0.post3/COMPONENTS.txt
[licenses]: https://github.com/kayaturkay1-ctrl/evidence-citations/blob/v0.9.0.post3/evaluation/LICENSE.md
