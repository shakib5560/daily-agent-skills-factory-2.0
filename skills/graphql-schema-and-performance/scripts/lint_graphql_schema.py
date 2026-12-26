#!/usr/bin/env python3
"""Static SDL linter for GraphQL schema evolution, pagination, and nullability hygiene."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

BLOCK_STRING_RE = re.compile(r'""".*?"""', re.DOTALL)
STRING_RE = re.compile(r'"(?:\\.|[^"\\])*"')
TYPE_HEADER_RE = re.compile(
    r"^(?:extend\s+)?(type|interface|input)\s+([A-Za-z_][A-Za-z0-9_]*)\b"
)
FIELD_RE = re.compile(
    r"^([A-Za-z_][A-Za-z0-9_]*)\s*(?:\(([^)]*)\))?\s*:\s*([^\s@#]+)(.*)$"
)
DEPRECATED_RE = re.compile(r"@deprecated(?:\s*\(([^)]*)\))?")
PAGINATION_ARG_RE = re.compile(r"\b(first|last|limit|after|before|offset|page|cursor)\b")


def strip_comments_and_descriptions(text: str) -> list[tuple[int, str]]:
    """Mask GraphQL block/inline descriptions and strip # comments, keeping line numbers."""
    def mask_newlines(match: re.Match[str]) -> str:
        return "\n" * match.group(0).count("\n")

    cleaned = BLOCK_STRING_RE.sub(mask_newlines, text)
    lines: list[tuple[int, str]] = []
    for idx, raw in enumerate(cleaned.splitlines(), start=1):
        # Replace quoted strings outside descriptions before stripping # comments
        no_strings = STRING_RE.sub('""', raw)
        code = no_strings.split("#", 1)[0].strip()
        if code:
            lines.append((idx, code))
    return lines


def join_multilines(lines: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """Join field argument lists spanning multiple lines inside parentheses."""
    merged: list[tuple[int, str]] = []
    buf: list[str] = []
    start_line = 0
    paren_depth = 0

    for line_no, text in lines:
        if not buf:
            start_line = line_no
        buf.append(text)
        paren_depth += text.count("(") - text.count(")")
        if paren_depth <= 0:
            merged.append((start_line, " ".join(buf)))
            buf = []
            paren_depth = 0

    if buf:
        merged.append((start_line, " ".join(buf)))
    return merged


def lint_graphql_sdl(schema_path: Path) -> list[dict[str, object]]:
    raw = schema_path.read_text(encoding="utf-8")
    logical = join_multilines(strip_comments_and_descriptions(raw))
    findings: list[dict[str, object]] = []

    def add(severity: str, line: int, rule: str, message: str) -> None:
        findings.append(
            {"severity": severity, "line": line, "rule": rule, "message": message}
        )

    current_kind: str | None = None
    current_name: str | None = None
    brace_depth = 0

    for line_no, stmt in logical:
        if brace_depth == 0:
            header = TYPE_HEADER_RE.match(stmt)
            if header and "{" in stmt:
                current_kind = header.group(1)
                current_name = header.group(2)
                brace_depth = stmt.count("{") - stmt.count("}")
                if brace_depth <= 0:
                    current_kind = None
                    current_name = None
                    brace_depth = 0
            continue

        brace_depth += stmt.count("{") - stmt.count("}")
        if brace_depth <= 0 and stmt == "}":
            current_kind = None
            current_name = None
            brace_depth = 0
            continue

        if current_kind not in {"type", "interface"} or current_name is None:
            if brace_depth <= 0:
                current_kind = None
                current_name = None
                brace_depth = 0
            continue

        field_match = FIELD_RE.match(stmt.rstrip("}").strip())
        if not field_match:
            if brace_depth <= 0:
                current_kind = None
                current_name = None
                brace_depth = 0
            continue

        field_name, args_str, return_type, trailing = field_match.groups()
        args_str = args_str or ""

        # 1. Check @deprecated without reason
        dep_match = DEPRECATED_RE.search(trailing)
        if dep_match:
            dep_args = dep_match.group(1) or ""
            if "reason" not in dep_args:
                add(
                    "MEDIUM",
                    line_no,
                    "deprecated-missing-reason",
                    f"{current_name}.{field_name} uses @deprecated without an explicit reason.",
                )

        # 2. Check nullable list items like [Item] or [Item]!
        if "[" in return_type and "]" in return_type:
            inner = return_type[return_type.find("[") + 1 : return_type.rfind("]")]
            if not inner.endswith("!"):
                add(
                    "MEDIUM",
                    line_no,
                    "nullable-list-item",
                    f"{current_name}.{field_name} returns '{return_type}' with nullable list items; prefer non-null elements like '[{inner}!]!'.",
                )

        # 3. Check unbounded list fields on Query/Object/Interface (skip *Payload userErrors)
        is_list_return = return_type.startswith("[")
        is_payload_errors = current_name.endswith("Payload") and field_name in {
            "errors",
            "userErrors",
        }
        if (
            is_list_return
            and not is_payload_errors
            and current_name != "Mutation"
            and not PAGINATION_ARG_RE.search(args_str)
        ):
            severity = "HIGH" if current_name == "Query" else "MEDIUM"
            add(
                severity,
                line_no,
                "unbounded-list-field",
                f"{current_name}.{field_name} returns list '{return_type}' without pagination arguments (first/limit/after); prefer Connection pagination or bounded arguments.",
            )

        # 4. Mutation conventions: single input object + *Payload return type
        if current_name == "Mutation":
            bare_return = return_type.rstrip("!")
            if bare_return in {"Boolean", "String", "Int", "Float", "ID"} or not bare_return.endswith(
                "Payload"
            ):
                add(
                    "MEDIUM",
                    line_no,
                    "mutation-missing-payload",
                    f"Mutation.{field_name} returns '{return_type}'; return a dedicated '*Payload' object so fields and userErrors can be added without breaking clients.",
                )

            arg_parts = [a.strip() for a in args_str.split(",") if a.strip()]
            if len(arg_parts) > 1 or (
                len(arg_parts) == 1 and not arg_parts[0].startswith("input:")
            ):
                add(
                    "LOW",
                    line_no,
                    "mutation-missing-input-object",
                    f"Mutation.{field_name} should accept a single 'input: <Name>Input!' argument for forward compatibility.",
                )

        if brace_depth <= 0:
            current_kind = None
            current_name = None
            brace_depth = 0

    return findings


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Lint GraphQL SDL schema files for pagination and evolution hazards."
    )
    parser.add_argument("schema", help="Path to .graphql or .gql file")
    parser.add_argument("--json", action="store_true", help="Output findings as JSON")
    args = parser.parse_args()

    path = Path(args.schema)
    if not path.is_file():
        print(f"File not found: {path}", file=sys.stderr)
        return 2

    findings = lint_graphql_sdl(path)
    if args.json:
        print(json.dumps({"file": str(path), "findings": findings}, indent=2))
    else:
        if not findings:
            print(f"OK: No schema hygiene issues detected in {path}")
        else:
            for item in findings:
                print(
                    f"[{item['severity']}] line {item['line']} ({item['rule']}): {item['message']}"
                )

    has_high = any(f["severity"] == "HIGH" for f in findings)
    return 1 if has_high else 0


if __name__ == "__main__":
    raise SystemExit(main())
