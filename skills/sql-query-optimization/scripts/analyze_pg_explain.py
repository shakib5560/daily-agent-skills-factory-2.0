#!/usr/bin/env python3
"""Summarize PostgreSQL EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) plans and flag bottlenecks."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


def load_plan_root(raw_text: str) -> dict[str, Any]:
    data = json.loads(raw_text)
    if isinstance(data, list):
        if not data:
            raise ValueError("EXPLAIN JSON array is empty.")
        data = data[0]
    if not isinstance(data, dict) or "Plan" not in data:
        raise ValueError("Input JSON must contain a top-level 'Plan' key.")
    return data


def walk_nodes(
    node: dict[str, Any],
    parent_loops: int = 1,
    path: str = "root",
) -> list[dict[str, Any]]:
    loops = max(1, int(node.get("Actual Loops", 1) or 1))
    total_time = float(node.get("Actual Total Time", 0.0) or 0.0) * loops
    children = node.get("Plans", []) or []

    child_time = 0.0
    child_results: list[dict[str, Any]] = []
    for idx, child in enumerate(children):
        c_loops = max(1, int(child.get("Actual Loops", 1) or 1))
        c_total = float(child.get("Actual Total Time", 0.0) or 0.0) * c_loops
        # When a child runs inside a loop of its parent, PostgreSQL reports loops
        # cumulatively across parent iterations, so c_total is already total wall time.
        child_time += c_total
        child_results.extend(walk_nodes(child, loops, f"{path}.{idx}"))

    exclusive_time = max(0.0, total_time - child_time)
    planned_rows = float(node.get("Plan Rows", 0) or 0)
    actual_rows = float(node.get("Actual Rows", 0) or 0) * loops
    planned_total = planned_rows * max(1, parent_loops)

    findings: list[str] = []
    node_type = node.get("Node Type", "Unknown")
    relation = node.get("Relation Name") or node.get("Index Name") or ""
    rows_removed = int(node.get("Rows Removed by Filter", 0) or 0) * loops

    if node_type == "Seq Scan" and (actual_rows + rows_removed) >= 10_000:
        total_scanned = actual_rows + rows_removed
        discard_pct = (rows_removed / total_scanned * 100.0) if total_scanned else 0.0
        findings.append(
            f"Large Seq Scan on '{relation or '?'}' ({int(total_scanned)} rows scanned, "
            f"{discard_pct:.1f}% discarded by filter)"
        )

    if planned_total >= 10 and actual_rows >= 100:
        ratio = max(actual_rows / planned_total, planned_total / actual_rows)
        if ratio >= 10.0:
            findings.append(
                f"Row estimate skew ({ratio:.1f}x): planned ~{int(planned_total)} vs actual {int(actual_rows)}"
            )
    elif planned_total < 10 and actual_rows >= 1000:
        findings.append(
            f"Severe underestimate: planned ~{int(planned_total)} vs actual {int(actual_rows)}"
        )

    sort_space_type = node.get("Sort Space Type")
    if sort_space_type == "Disk":
        findings.append(
            f"Disk sort spill ({node.get('Sort Space Used', '?')} kB, method={node.get('Sort Method', '?')})"
        )

    temp_read = int(node.get("Temp Read Blocks", 0) or 0)
    temp_written = int(node.get("Temp Written Blocks", 0) or 0)
    if temp_read > 0 or temp_written > 0:
        findings.append(f"Temp disk I/O (read={temp_read} blocks, written={temp_written} blocks)")

    if node_type == "Nested Loop" and loops >= 1 and actual_rows >= 50_000:
        findings.append(f"High-volume Nested Loop ({int(actual_rows)} output rows)")

    shared_hit = int(node.get("Shared Hit Blocks", 0) or 0)
    shared_read = int(node.get("Shared Read Blocks", 0) or 0)

    entry = {
        "path": path,
        "node_type": node_type,
        "relation": relation,
        "loops": loops,
        "total_time_ms": round(total_time, 3),
        "exclusive_time_ms": round(exclusive_time, 3),
        "planned_rows": round(planned_total, 1),
        "actual_rows": round(actual_rows, 1),
        "shared_hit_blocks": shared_hit,
        "shared_read_blocks": shared_read,
        "findings": findings,
    }
    return [entry, *child_results]


def summarize(root: dict[str, Any]) -> dict[str, Any]:
    plan = root["Plan"]
    nodes = walk_nodes(plan)
    exec_time = root.get("Execution Time")
    planning_time = root.get("Planning Time")

    root_hit = int(plan.get("Shared Hit Blocks", 0) or 0)
    root_read = int(plan.get("Shared Read Blocks", 0) or 0)
    total_blocks = root_hit + root_read
    hit_ratio = round((root_hit / total_blocks) * 100.0, 2) if total_blocks > 0 else None

    slowest = sorted(nodes, key=lambda n: n["exclusive_time_ms"], reverse=True)[:5]
    flagged = [n for n in nodes if n["findings"]]

    return {
        "planning_time_ms": planning_time,
        "execution_time_ms": exec_time,
        "buffer_hit_ratio_pct": hit_ratio,
        "shared_hit_blocks": root_hit,
        "shared_read_blocks": root_read,
        "slowest_nodes": slowest,
        "flagged_nodes": flagged,
    }


def format_text(report: dict[str, Any]) -> str:
    lines = ["=== PostgreSQL EXPLAIN Summary ==="]
    lines.append(
        f"Planning: {report['planning_time_ms']} ms | Execution: {report['execution_time_ms']} ms"
    )
    if report["buffer_hit_ratio_pct"] is not None:
        lines.append(
            f"Buffers: {report['shared_hit_blocks']} hit, {report['shared_read_blocks']} read "
            f"({report['buffer_hit_ratio_pct']}% cache hit)"
        )

    lines.append("\nTop Nodes by Exclusive Time:")
    for n in report["slowest_nodes"]:
        target = f" ({n['relation']})" if n["relation"] else ""
        lines.append(
            f"  - {n['node_type']}{target}: {n['exclusive_time_ms']} ms excl "
            f"({n['total_time_ms']} ms total, rows={int(n['actual_rows'])}, loops={n['loops']})"
        )

    lines.append("\nDetected Bottlenecks:")
    if not report["flagged_nodes"]:
        lines.append("  None above heuristic thresholds.")
    else:
        for n in report["flagged_nodes"]:
            target = f" ({n['relation']})" if n["relation"] else ""
            for finding in n["findings"]:
                lines.append(f"  - [{n['node_type']}{target}] {finding}")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Analyze PostgreSQL EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) output."
    )
    parser.add_argument(
        "input_file",
        nargs="?",
        help="Path to JSON file from EXPLAIN FORMAT JSON (reads stdin if omitted).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit structured JSON instead of human-readable text.",
    )
    args = parser.parse_args()

    raw = Path(args.input_file).read_text(encoding="utf-8") if args.input_file else sys.stdin.read()
    try:
        root = load_plan_root(raw)
    except (json.JSONDecodeError, ValueError) as exc:
        print(f"Error parsing EXPLAIN JSON: {exc}", file=sys.stderr)
        return 1

    report = summarize(root)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(format_text(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
