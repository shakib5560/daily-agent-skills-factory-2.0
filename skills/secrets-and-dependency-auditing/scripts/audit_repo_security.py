#!/usr/bin/env python3
"""Static scanner for leaked credentials, exposed .env files, and unpinned CI/dependencies."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

SKIP_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "dist",
    "build",
    ".terraform",
    ".next",
    ".cache",
}

SKIP_EXTENSIONS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".ico",
    ".pdf",
    ".zip",
    ".tar",
    ".gz",
    ".woff",
    ".woff2",
    ".pyc",
    ".so",
    ".bin",
}

SAFE_ENV_FILES = {".env.example", ".env.sample", ".env.template", ".env.dist"}

PLACEHOLDER_WORDS = (
    "example",
    "placeholder",
    "changeme",
    "your_",
    "your-",
    "dummy",
    "fake",
    "sample",
    "test_only",
    "replace_me",
    "xxxx",
)

SECRET_PATTERNS: list[tuple[str, str, re.Pattern[str]]] = [
    (
        "aws-access-key",
        "AWS access key ID detected",
        re.compile(r"\b(AKIA[0-9A-Z]{16})\b"),
    ),
    (
        "private-key-header",
        "PEM private key block detected",
        re.compile(r"(-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----)"),
    ),
    (
        "github-token",
        "GitHub personal/OAuth token detected",
        re.compile(r"\b((?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,}))\b"),
    ),
    (
        "slack-token",
        "Slack API token detected",
        re.compile(r"\b(xox[baprs]-[A-Za-z0-9-]{10,})\b"),
    ),
    (
        "stripe-live-key",
        "Stripe live secret/restricted key detected",
        re.compile(r"\b((?:sk|rk)_live_[A-Za-z0-9]{16,})\b"),
    ),
    (
        "db-url-credentials",
        "Database or broker URL contains embedded password",
        re.compile(
            r"\b((?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|rediss?|amqps?)://[^:\s/]+:[^@\s${}<>]+@[^\s'\"]+)"
        ),
    ),
    (
        "hardcoded-secret-assignment",
        "Potential hardcoded secret assignment",
        re.compile(
            r"(?i)\b(?:api_key|secret_key|private_key|client_secret|auth_token|access_token|db_password)\b\s*[:=]\s*['\"]([A-Za-z0-9_\-+/=]{16,})['\"]"
        ),
    ),
]

ACTION_USES_RE = re.compile(r"^\s*(?:-\s*)?uses:\s*([^\s#]+)")
SHA_REF_RE = re.compile(r"^[0-9a-f]{40}$")


def mask_secret(value: str) -> str:
    if len(value) <= 8:
        return "****"
    return f"{value[:4]}****{value[-4:]}"


def looks_like_placeholder(line: str, match_val: str) -> bool:
    combined = f"{line} {match_val}".lower()
    return any(word in combined for word in PLACEHOLDER_WORDS)


def iter_repo_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for path in root.rglob("*"):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.is_file():
            files.append(path)
    return sorted(files)


def scan_repo(root: Path) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []

    def add(severity: str, path: Path, line: int | None, rule: str, message: str) -> None:
        rel = str(path.relative_to(root)) if path != root else "."
        findings.append(
            {
                "severity": severity,
                "file": rel,
                "line": line,
                "rule": rule,
                "message": message,
            }
        )

    files = iter_repo_files(root)
    rel_names = {f.relative_to(root).as_posix() for f in files}

    for path in files:
        name = path.name
        rel = path.relative_to(root).as_posix()

        # 1. Exposed .env files
        if (name == ".env" or name.startswith(".env.")) and name not in SAFE_ENV_FILES:
            add(
                "HIGH",
                path,
                None,
                "exposed-env-file",
                f"Environment file '{rel}' present in workspace; ensure it is gitignored and never committed.",
            )

        if path.suffix.lower() in SKIP_EXTENSIONS:
            continue

        # Skip huge files (>1 MB)
        try:
            if path.stat().st_size > 1_000_000:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue

        lines = text.splitlines()

        # 2. Secret patterns
        for line_no, line in enumerate(lines, start=1):
            for rule, desc, pattern in SECRET_PATTERNS:
                for match in pattern.finditer(line):
                    secret_val = match.group(1)
                    if rule != "private-key-header" and looks_like_placeholder(line, secret_val):
                        continue
                    add(
                        "HIGH",
                        path,
                        line_no,
                        rule,
                        f"{desc} (redacted: {mask_secret(secret_val)}).",
                    )

        # 3. GitHub Actions SHA pinning
        if rel.startswith(".github/workflows/") and path.suffix.lower() in {".yml", ".yaml"}:
            for line_no, line in enumerate(lines, start=1):
                m = ACTION_USES_RE.match(line)
                if not m:
                    continue
                target = m.group(1).strip("'\"")
                if target.startswith("./"):
                    continue
                if target.startswith("docker://"):
                    if "@sha256:" not in target:
                        add(
                            "MEDIUM",
                            path,
                            line_no,
                            "unpinned-docker-action",
                            f"Docker action '{target}' is not pinned to a @sha256 digest.",
                        )
                    continue
                if "@" not in target:
                    add(
                        "MEDIUM",
                        path,
                        line_no,
                        "unpinned-github-action",
                        f"Action '{target}' has no version/SHA ref.",
                    )
                    continue
                _, ref = target.rsplit("@", 1)
                if not SHA_REF_RE.match(ref):
                    add(
                        "MEDIUM",
                        path,
                        line_no,
                        "mutable-github-action-ref",
                        f"Action '{target}' uses mutable ref '@{ref}'; pin to a 40-char commit SHA.",
                    )

        # 4. Floating package.json dependencies & missing lockfile
        if name == "package.json":
            try:
                pkg = json.loads(text)
            except json.JSONDecodeError:
                pkg = {}
            if isinstance(pkg, dict):
                for section in ("dependencies", "devDependencies", "optionalDependencies"):
                    deps = pkg.get(section)
                    if not isinstance(deps, dict):
                        continue
                    for dep_name, version in deps.items():
                        v = str(version).strip()
                        if v in {"*", "latest", ""} or v.startswith("http://"):
                            add(
                                "MEDIUM",
                                path,
                                None,
                                "floating-npm-dependency",
                                f"{section}.{dep_name} uses unsafe/floating spec '{v}'.",
                            )
            parent_rel = path.parent.relative_to(root).as_posix()
            prefix = "" if parent_rel == "." else f"{parent_rel}/"
            lock_candidates = {
                f"{prefix}package-lock.json",
                f"{prefix}pnpm-lock.yaml",
                f"{prefix}yarn.lock",
                f"{prefix}bun.lockb",
                f"{prefix}bun.lock",
            }
            if not (lock_candidates & rel_names):
                add(
                    "MEDIUM",
                    path,
                    None,
                    "missing-node-lockfile",
                    "No package-lock.json, pnpm-lock.yaml, or yarn.lock found alongside package.json.",
                )

    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit a repository for secrets and unpinned dependencies.")
    parser.add_argument("path", type=Path, help="Repository directory to scan")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit non-zero on MEDIUM findings as well as HIGH findings",
    )
    args = parser.parse_args()

    if not args.path.is_dir():
        print(f"Error: directory not found: {args.path}", file=sys.stderr)
        return 2

    findings = scan_repo(args.path.resolve())

    if args.json:
        print(json.dumps({"findings": findings}, indent=2))
    else:
        if not findings:
            print(f"PASS: no secret or dependency-pinning issues found under {args.path}.")
        else:
            for item in findings:
                loc = f"{item['file']}:{item['line']}" if item["line"] else item["file"]
                print(f"[{item['severity']}] {loc} ({item['rule']}): {item['message']}")
            print(f"\nTotal findings: {len(findings)}")

    fail_severities = {"HIGH", "MEDIUM"} if args.strict else {"HIGH"}
    return 1 if any(f["severity"] in fail_severities for f in findings) else 0


if __name__ == "__main__":
    sys.exit(main())
