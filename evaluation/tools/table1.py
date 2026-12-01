"""Reproduce the primary table from four paired outcome counts per cluster."""
import csv
import json
from pathlib import Path

from score_v090 import DESIGN, contrast


ROOT = Path(__file__).resolve().parents[1]


def main():
    with (ROOT / "results/cluster_counts.csv").open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    print("Panel | n | clusters | local | Docling | gains | losses | difference pp [95% interval]")
    for panel, audit in (("P1", "primary"), ("P2", "primary"), ("P2", "all_words"), ("P3", "primary")):
        data = [r for r in rows if (r["panel"], r["audit"]) == (panel, audit)]
        if [int(r["cluster"]) for r in data] != list(range(1, len(data) + 1)):
            raise ValueError(f"{panel}: cluster sequence differs")
        pairs = []
        for r in data:
            for key, local, docling in (("both", True, True), ("local_only", True, False),
                                        ("docling_only", False, True), ("neither", False, False)):
                count = int(r[key])
                if count < 0:
                    raise ValueError("Negative count")
                pairs.extend([(int(r["cluster"]), local, docling)] * count)
        out = contrast(pairs, DESIGN[panel][1], loo=panel == "P3")
        summary = json.loads((ROOT / "results" / f"{panel}.json").read_bytes())
        key = "primary_local_minus_docling" if audit == "primary" else "sensitivity_all_words_local_minus_docling"
        if out != summary[key]:
            raise ValueError(f"{panel} {audit}: contrast differs from the scored run")
        metric = "approved_strict" if audit == "primary" else "approved_strict_all_words"
        local = sum(x for _, x, _ in pairs)
        docling = sum(x for _, _, x in pairs)
        for arm, count in (("local", local), ("docling", docling)):
            if count != summary["arms"][arm]["simple_plain"][metric]:
                raise ValueError(f"{panel}: unexpected {arm} count")
        lo, hi = out["ci95_pp"]
        label = panel if audit == "primary" else panel + " all words"
        print(f"{label} | {out['n']} | {out['clusters']} | {local} | {docling} | "
              f"{out['gained']} | {out['lost']} | {out['pp']:+.1f} [{lo:+.1f}, {hi:+.1f}]")


if __name__ == "__main__":
    main()
