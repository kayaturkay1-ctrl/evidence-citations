# Physical Cell Attribution for Numerical Claim Verification in PDF Tables

**Public scoring and aggregate-results edition for engine 0.9.0**  
Türkay Kaya, INSA Lyon

The study tests whether a verifier can identify the printed cell that a numerical claim addresses before comparing the asserted value. This release lets readers recompute the primary local-versus-Docling result and its uncertainty without downloading any source document.

## Reproduce Table 1

Extract the ZIP. From the directory containing this README run these commands with Python 3.12. They use the standard library and work offline.

```sh
python -B tools/score_v090.py selftest
python -B tools/table1.py
```

The second command recomputes the numbers from counts of paired outcomes in each sampling cluster. It also checks the unrounded estimates and confidence limits against the recorded aggregates. It prints the P2 all-word sensitivity alongside the three primary estimates.

| Panel | Eligible positives | Local audited | Docling audited | Local minus Docling, percentage points [95% interval] |
|---|---:|---:|---:|---|
| P1 | 244 | 183 | 121 | +25.4 [+16.9, +34.2] |
| P2 | 114 | 80 | 24 | +49.1 [+36.0, +62.3] |
| P2, all-word sensitivity | 114 | 66 | 21 | +39.5 [+26.4, +53.1] |
| P3 | 245 | 167 | 149 | +7.3 [−2.5, +17.0] |

## What readers can check

* **Cluster counts.** Each row of `results/cluster_counts.csv` counts both methods succeeding, only local succeeding, only Docling succeeding, and neither succeeding. Success requires approval and a passing coordinate audit. The denominator includes every eligible annotation-simple plain positive. Within each panel, consecutive integers replace work, issuer-family or journal identifiers in the scorer's original sort order. The order matters for exact reproduction of the seeded bootstrap. A P2 cluster keeps the same integer in both analyses.
* **Uncertainty.** The scorer draws 10,000 cluster-bootstrap samples per panel using the original seeds and endpoint definitions. For P3 the script also checks the leave-one-journal-out range in the JSON file.
* **Other endpoints.** The three panel JSON files give the aggregate outcomes for all eight arms by stratum, including role-audit outcomes, control results by truth status, secondary comparisons and the all-word sensitivity. The controls counted as false approvals have the designated page-level truth label `definitely_false`.
* **Timing.** `results/timing.json` is the original aggregate timing file. It distinguishes verification from grid production. Docling CPU conversion is a timing comparison only.
* **Reusable tests.** `tools/score_v090.py` is the original study scorer with its synthetic self-test. `tools/test_comparison_oracle.py` is the original synthetic comparator test. Running the latter against an engine requires a separately supplied source directory containing `evidence_citations` (use `--source DIR --strict-verdicts`).

## Study scope and source credit

P1 samples articles from the PubTables-1M structure test split and P3 samples articles from its validation split; P3 reserved journals outside the resolved development-journal set. One development journal could not be resolved. P2 samples issuer families from the FinTabNet training split. The holdout is relative to verifier development. P1 resamples works, P2 issuer families and P3 journals. The verifier and seven comparison or hybrid configurations were scored on each panel. The protocol froze the evaluator and then the sampling order and evaluation inputs in stages. Four metadata or annotation inputs had been acquired into quarantine before the first seal.

* Brandon Smock, Rohith Pesala and Robin Abraham, *PubTables-1M: Towards Comprehensive Table Extraction From Unstructured Documents*. The blind study used revision `35b1c097807e0b07ec5313879b85956b7b3890db` of the annotation mirror, with article pages obtained through PMC. [Project](https://github.com/microsoft/table-transformer)
* IBM FinTabNet 1.0.0, introduced by Zheng and colleagues in *Global Table Extractor (GTE)*. The blind study used revision `e30b3df79e3c3d253af3fa5764e8ad7d702e5891` of the archive mirror. [Archive](https://huggingface.co/datasets/Leon1207/FinTabNet)

The public edition releases study statistics. Source documents, source annotations, printed quotations and headings, predictions with cell text, figures, the manuscript, and the complete verifier distribution are outside its scope. The original engine code has a separate AGPL-3.0-only grant. This ZIP is sufficient to check Table 1 from clustered counts. Independently re-selecting the cells, auditing the PDF words, rescoring the jobs from scratch, or remeasuring runtime requires additional inputs. `provenance.json` gives hashes for comparison by researchers who hold the full research archive.

See `LICENSE.md` for component-specific reuse terms and `CITATION.cff` for citation metadata. `SHA256SUMS` covers the other files in this ZIP.
