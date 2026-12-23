#!/usr/bin/env python3
"""
Static accessibility (WCAG 2.2 AA) auditor for HTML, JSX, TSX, and Vue templates.
Detects high-confidence markup issues without requiring a browser runtime.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

SUPPORTED_EXTENSIONS = {".html", ".htm", ".jsx", ".tsx", ".vue", ".svelte"}

SKIP_DIRS = {
    "node_modules",
    ".git",
    "dist",
    "build",
    ".next",
    "coverage",
    "__pycache__",
}


@dataclass
class Finding:
    file: str
    line: int
    severity: str
    rule: str
    message: str


TAG_RE = re.compile(r"<([a-zA-Z][a-zA-Z0-9:-]*)([^<>]*?)>", re.DOTALL)
ATTR_RE = re.compile(
    r"""([a-zA-Z_:][a-zA-Z0-9_.:-]*)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|\{([^}]*)\}))?"""
)
CSS_OUTLINE_NONE_RE = re.compile(r"outline\s*:\s*(none|0)\b", re.IGNORECASE)


def parse_attrs(attr_str: str) -> dict[str, str]:
    attrs: dict[str, str] = {}
    for match in ATTR_RE.finditer(attr_str):
        key = match.group(1)
        val = match.group(2) or match.group(3) or match.group(4) or ""
        attrs[key] = val.strip()
    return attrs


def line_number_at(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def audit_markup_file(path: Path) -> list[Finding]:
    findings: list[Finding] = []
    text = path.read_text(encoding="utf-8", errors="replace")
    rel = str(path)

    heading_levels: list[tuple[int, int]] = []
    has_label_for: set[str] = set()

    for match in TAG_RE.finditer(text):
        tag = match.group(1).lower()
        attrs = parse_attrs(match.group(2))
        if tag == "label":
            target = attrs.get("for") or attrs.get("htmlFor") or attrs.get("htmlfor")
            if target:
                has_label_for.add(target)

    for match in TAG_RE.finditer(text):
        tag = match.group(1).lower()
        attr_raw = match.group(2)
        attrs = parse_attrs(attr_raw)
        line = line_number_at(text, match.start())

        if tag == "img":
            has_alt = "alt" in attrs
            is_hidden = attrs.get("aria-hidden") == "true" or attrs.get("role") == "presentation"
            if not has_alt and not is_hidden:
                findings.append(
                    Finding(
                        file=rel,
                        line=line,
                        severity="HIGH",
                        rule="img-alt",
                        message="<img> is missing an alt attribute (use alt=\"\" if decorative).",
                    )
                )

        if tag in {"div", "span", "p", "li", "section"}:
            has_click = any(k in attrs for k in ("onclick", "onClick", "@click", "v-on:click"))
            has_key = any(
                k in attrs
                for k in ("onkeydown", "onKeyDown", "onkeyup", "onKeyUp", "@keydown", "@keyup")
            )
            if has_click and not has_key and "role" not in attrs:
                findings.append(
                    Finding(
                        file=rel,
                        line=line,
                        severity="HIGH",
                        rule="clickable-non-interactive",
                        message=f"<{tag}> has a click handler without keyboard handler or native <button>/<a>.",
                    )
                )

        if tag == "a":
            href = attrs.get("href")
            if href is None or href in {"", "#"}:
                if "role" not in attrs:
                    findings.append(
                        Finding(
                            file=rel,
                            line=line,
                            severity="MEDIUM",
                            rule="anchor-without-href",
                            message="<a> lacks a meaningful href; use <button type=\"button\"> for actions.",
                        )
                    )

        if tag in {"input", "select", "textarea"}:
            input_type = attrs.get("type", "").lower()
            if input_type not in {"hidden", "submit", "reset", "button"}:
                input_id = attrs.get("id", "")
                has_accessible_name = (
                    "aria-label" in attrs
                    or "aria-labelledby" in attrs
                    or (input_id and input_id in has_label_for)
                )
                if not has_accessible_name:
                    findings.append(
                        Finding(
                            file=rel,
                            line=line,
                            severity="MEDIUM",
                            rule="form-control-label",
                            message=f"<{tag}> has no associated <label for/htmlFor>, aria-label, or aria-labelledby.",
                        )
                    )

        tabindex = attrs.get("tabindex") or attrs.get("tabIndex")
        if tabindex is not None:
            try:
                if int(tabindex) > 0:
                    findings.append(
                        Finding(
                            file=rel,
                            line=line,
                            severity="HIGH",
                            rule="positive-tabindex",
                            message=f"Avoid positive tabIndex={tabindex}; it breaks natural DOM focus order.",
                        )
                    )
            except ValueError:
                pass

        if attrs.get("aria-hidden") == "true" and (
            tag in {"button", "a", "input", "select", "textarea"} or tabindex == "0"
        ):
            findings.append(
                Finding(
                    file=rel,
                    line=line,
                    severity="HIGH",
                    rule="aria-hidden-focusable",
                    message=f"Focusable <{tag}> has aria-hidden=\"true\", hiding an active control from screen readers.",
                )
            )

        if tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            heading_levels.append((int(tag[1]), line))

    for idx in range(1, len(heading_levels)):
        prev_level, _ = heading_levels[idx - 1]
        curr_level, curr_line = heading_levels[idx]
        if curr_level - prev_level > 1:
            findings.append(
                Finding(
                    file=rel,
                    line=curr_line,
                    severity="MEDIUM",
                    rule="heading-order",
                    message=f"Heading level jumps from <h{prev_level}> to <h{curr_level}>; avoid skipping heading levels.",
                )
            )

    return findings


def audit_css_file(path: Path) -> list[Finding]:
    findings: list[Finding] = []
    text = path.read_text(encoding="utf-8", errors="replace")
    for idx, line_text in enumerate(text.splitlines(), start=1):
        if CSS_OUTLINE_NONE_RE.search(line_text) and "focus-visible" not in text:
            findings.append(
                Finding(
                    file=str(path),
                    line=idx,
                    severity="HIGH",
                    rule="outline-none",
                    message="outline: none/0 found without :focus-visible replacement styles.",
                )
            )
    return findings


def collect_files(target: Path) -> list[Path]:
    if target.is_file():
        return [target]
    files: list[Path] = []
    for item in sorted(target.rglob("*")):
        if any(part in SKIP_DIRS for part in item.parts):
            continue
        if item.is_file() and item.suffix.lower() in SUPPORTED_EXTENSIONS | {".css", ".scss"}:
            files.append(item)
    return files


def main() -> int:
    parser = argparse.ArgumentParser(description="Static WCAG 2.2 AA markup & CSS auditor.")
    parser.add_argument("target", help="File or directory to scan")
    parser.add_argument("--json", action="store_true", help="Output JSON report")
    parser.add_argument("--strict", action="store_true", help="Fail on MEDIUM as well as HIGH findings")
    args = parser.parse_args()

    target = Path(args.target)
    if not target.exists():
        print(f"Error: path not found: {target}", file=sys.stderr)
        return 2

    findings: list[Finding] = []
    for file_path in collect_files(target):
        if file_path.suffix.lower() in {".css", ".scss"}:
            findings.extend(audit_css_file(file_path))
        else:
            findings.extend(audit_markup_file(file_path))

    if args.json:
        print(json.dumps([asdict(f) for f in findings], indent=2))
    else:
        if not findings:
            print("No accessibility issues detected.")
        for f in findings:
            print(f"[{f.severity}] {f.file}:{f.line} ({f.rule}) - {f.message}")
        print(f"\nTotal findings: {len(findings)}")

    has_high = any(f.severity == "HIGH" for f in findings)
    has_medium = any(f.severity == "MEDIUM" for f in findings)
    if has_high or (args.strict and has_medium):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
