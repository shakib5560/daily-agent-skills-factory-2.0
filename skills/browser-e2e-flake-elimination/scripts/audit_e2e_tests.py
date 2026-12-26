#!/usr/bin/env python3
"""Static auditor for flaky patterns in Playwright, Cypress, and browser E2E test files."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

TEST_FILE_RE = re.compile(r".*\.(?:spec|test|cy)\.(?:ts|tsx|js|jsx|mjs)$")

RULES: list[tuple[str, str, re.Pattern[str], str]] = [
    (
        "HIGH",
        "arbitrary-sleep",
        re.compile(
            r"(?:waitForTimeout\s*\(|cy\.wait\s*\(\s*\d+|\bpage\.waitFor\s*\(\s*\d+|\bsetTimeout\s*\()"
        ),
        "Fixed sleep causes CI timing flakes and slows suites; use web-first assertions or waitForResponse instead.",
    ),
    (
        "HIGH",
        "focused-test-only",
        re.compile(r"\b(?:test|it|describe|context)\.only\s*\("),
        "Focused '.only' call silently skips the rest of the test suite in CI.",
    ),
    (
        "MEDIUM",
        "networkidle-wait",
        re.compile(r"""(?:waitForLoadState\s*\(\s*['"]networkidle['"]|waitUntil\s*:\s*['"]networkidle['"])"""),
        "Waiting on 'networkidle' hangs on polling/analytics or resolves before hydration; wait on a specific response or UI state.",
    ),
    (
        "MEDIUM",
        "force-interaction",
        re.compile(r"\bforce\s*:\s*true\b"),
        "'force: true' bypasses visibility/actionability checks and masks real UI overlay or hydration bugs.",
    ),
    (
        "MEDIUM",
        "non-retrying-visibility-check",
        re.compile(r"expect\s*\(\s*await\s+.+?\.(?:isVisible|isEnabled|isChecked)\s*\("),
        "Reading '.isVisible()' once does not auto-retry; use 'await expect(locator).toBeVisible()' instead.",
    ),
    (
        "LOW",
        "brittle-selector",
        re.compile(r"""(?:\bxpath=|['"]//(?:div|span|button|input|a)\b|\.(?:nth|first|last)\s*\(|:nth-child\s*\()"""),
        "Positional or XPath selector breaks easily on layout changes; prefer getByRole, getByLabel, or getByTestId.",
    ),
    (
        "LOW",
        "hardcoded-localhost",
        re.compile(r"""https?://(?:localhost|127\.0\.0\.1):\d+"""),
        "Hardcoded localhost URL reduces portability across environments; configure baseURL and use relative paths.",
    ),
]


def iter_test_files(target: Path) -> list[Path]:
    if target.is_file():
        return [target]
    files = [
        p
        for p in sorted(target.rglob("*"))
        if p.is_file()
        and TEST_FILE_RE.match(p.name)
        and "node_modules" not in p.parts
    ]
    return files


def audit_file(path: Path) -> list[dict[str, object]]:
    findings: list[dict[str, object]] = []
    for line_no, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("//") or stripped.startswith("*"):
            continue
        for severity, rule, pattern, message in RULES:
            if pattern.search(raw):
                findings.append(
                    {
                        "file": str(path),
                        "line": line_no,
                        "severity": severity,
                        "rule": rule,
                        "message": message,
                    }
                )
    return findings


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Audit browser E2E tests for common flakiness anti-patterns."
    )
    parser.add_argument("target", help="Path to E2E test file or directory")
    parser.add_argument("--json", action="store_true", help="Output findings as JSON")
    args = parser.parse_args()

    target = Path(args.target)
    if not target.exists():
        print(f"Path not found: {target}", file=sys.stderr)
        return 2

    files = iter_test_files(target)
    if not files:
        print(f"No E2E test files (*.spec.* / *.test.* / *.cy.*) found under {target}", file=sys.stderr)
        return 2

    all_findings: list[dict[str, object]] = []
    for path in files:
        all_findings.extend(audit_file(path))

    if args.json:
        print(
            json.dumps(
                {
                    "scanned_files": len(files),
                    "findings": all_findings,
                },
                indent=2,
            )
        )
    else:
        if not all_findings:
            print(f"OK: Audited {len(files)} E2E test file(s); no flake anti-patterns detected.")
        else:
            for item in all_findings:
                print(
                    f"[{item['severity']}] {item['file']}:{item['line']} ({item['rule']}): {item['message']}"
                )

    has_high = any(f["severity"] == "HIGH" for f in all_findings)
    return 1 if has_high else 0


if __name__ == "__main__":
    raise SystemExit(main())
