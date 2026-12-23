#!/usr/bin/env python3
"""
Evaluate retrieval quality (Recall@K, MRR@K, NDCG@K) from a JSONL benchmark file.

Each JSONL line must contain:
  {"query": "...", "relevant_ids": ["d1", "d2"], "retrieved_ids": ["d3", "d1", ...]}
Optional: "relevance_grades": {"d1": 2, "d2": 1} for graded NDCG.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path


def recall_at_k(relevant: set[str], retrieved: list[str], k: int) -> float:
    if not relevant:
        return 0.0
    hits = sum(1 for doc_id in retrieved[:k] if doc_id in relevant)
    return hits / len(relevant)


def mrr_at_k(relevant: set[str], retrieved: list[str], k: int) -> float:
    for rank, doc_id in enumerate(retrieved[:k], start=1):
        if doc_id in relevant:
            return 1.0 / rank
    return 0.0


def ndcg_at_k(
    relevant: set[str],
    retrieved: list[str],
    k: int,
    grades: dict[str, float] | None = None,
) -> float:
    def rel_score(doc_id: str) -> float:
        if grades and doc_id in grades:
            return float(grades[doc_id])
        return 1.0 if doc_id in relevant else 0.0

    dcg = 0.0
    for rank, doc_id in enumerate(retrieved[:k], start=1):
        gain = rel_score(doc_id)
        if gain > 0:
            dcg += (2**gain - 1) / math.log2(rank + 1)

    ideal_gains = sorted(
        [rel_score(doc_id) for doc_id in (grades.keys() if grades else relevant)],
        reverse=True,
    )[:k]
    idcg = sum(
        (2**gain - 1) / math.log2(rank + 1)
        for rank, gain in enumerate(ideal_gains, start=1)
        if gain > 0
    )
    return dcg / idcg if idcg > 0 else 0.0


def evaluate_file(path: Path, ks: list[int]) -> dict[str, object]:
    rows = []
    for line_no, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        raw = raw.strip()
        if not raw:
            continue
        try:
            row = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Line {line_no}: invalid JSON ({exc})") from exc
        if "relevant_ids" not in row or "retrieved_ids" not in row:
            raise ValueError(f"Line {line_no}: missing 'relevant_ids' or 'retrieved_ids'")
        rows.append(row)

    if not rows:
        raise ValueError("Input file contains no evaluation rows.")

    metrics: dict[str, dict[str, float]] = {}
    for k in ks:
        recalls = []
        mrrs = []
        ndcgs = []
        for row in rows:
            relevant = set(row["relevant_ids"])
            retrieved = list(dict.fromkeys(row["retrieved_ids"]))
            grades = row.get("relevance_grades")
            recalls.append(recall_at_k(relevant, retrieved, k))
            mrrs.append(mrr_at_k(relevant, retrieved, k))
            ndcgs.append(ndcg_at_k(relevant, retrieved, k, grades))

        n = len(rows)
        metrics[f"@{k}"] = {
            "recall": round(sum(recalls) / n, 4),
            "mrr": round(sum(mrrs) / n, 4),
            "ndcg": round(sum(ndcgs) / n, 4),
        }

    return {"queries": len(rows), "metrics": metrics}


def main() -> int:
    parser = argparse.ArgumentParser(description="Compute Recall@K, MRR@K, and NDCG@K from JSONL.")
    parser.add_argument("jsonl_file", help="Path to retrieval evaluation JSONL file")
    parser.add_argument("--k", nargs="+", type=int, default=[5, 10], help="Cutoff values (default: 5 10)")
    parser.add_argument("--json", action="store_true", help="Print JSON output")
    args = parser.parse_args()

    path = Path(args.jsonl_file)
    if not path.exists():
        print(f"Error: file not found: {path}", file=sys.stderr)
        return 2

    try:
        report = evaluate_file(path, sorted(set(args.k)))
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"Evaluated {report['queries']} queries:")
        for cutoff, vals in report["metrics"].items():
            print(
                f"  {cutoff:<4}  Recall={vals['recall']:.4f}  MRR={vals['mrr']:.4f}  NDCG={vals['ndcg']:.4f}"
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
