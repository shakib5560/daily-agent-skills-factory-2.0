#!/usr/bin/env python3
"""Static linter for common Dockerfile security, caching, and runtime anti-patterns."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

SECRET_NAME_RE = re.compile(
    r"(?:PASSWORD|PASSWD|SECRET|TOKEN|API_KEY|PRIVATE_KEY|ACCESS_KEY|CREDENTIALS)",
    re.IGNORECASE,
)


def parse_logical_lines(text: str) -> list[tuple[int, str]]:
    """Collapse backslash line continuations while preserving starting 1-based line numbers."""
    logical: list[tuple[int, str]] = []
    buf: list[str] = []
    start_line = 0

    for idx, raw_line in enumerate(text.splitlines(), start=1):
        stripped = raw_line.strip()
        if not buf:
            if not stripped or stripped.startswith("#"):
                continue
            start_line = idx

        if stripped.endswith("\\"):
            buf.append(stripped[:-1].rstrip())
        else:
            buf.append(stripped)
            logical.append((start_line, " ".join(part for part in buf if part)))
            buf = []

    if buf:
        logical.append((start_line, " ".join(part for part in buf if part)))
    return logical


def lint_dockerfile(dockerfile_path: Path) -> list[dict[str, object]]:
    content = dockerfile_path.read_text(encoding="utf-8")
    instructions = parse_logical_lines(content)
    findings: list[dict[str, object]] = []

    def add(severity: str, line: int, rule: str, message: str) -> None:
        findings.append(
            {"severity": severity, "line": line, "rule": rule, "message": message}
        )

    # Track per-stage state; final stage matters most for USER/CMD/ENTRYPOINT
    stages: list[dict[str, object]] = []
    current_stage: dict[str, object] | None = None

    for line_no, stmt in instructions:
        parts = stmt.split(None, 1)
        cmd = parts[0].upper()
        arg = parts[1].strip() if len(parts) > 1 else ""

        if cmd == "FROM":
            current_stage = {"line": line_no, "image": arg, "has_non_root_user": False}
            stages.append(current_stage)
            # Extract image ref (strip --platform=... and AS alias)
            tokens = [t for t in arg.split() if not t.startswith("--")]
            image_ref = tokens[0] if tokens else ""
            if image_ref and image_ref.lower() != "scratch":
                if ":" not in image_ref and "@sha256:" not in image_ref:
                    add(
                        "MEDIUM",
                        line_no,
                        "unpinned-base-image",
                        f"Base image '{image_ref}' has no explicit tag or digest; pin a version or @sha256.",
                    )
                elif image_ref.endswith(":latest"):
                    add(
                        "MEDIUM",
                        line_no,
                        "latest-tag",
                        f"Base image '{image_ref}' uses ':latest'; pin a specific version tag or digest.",
                    )
            continue

        if cmd == "USER" and current_stage is not None:
            user_val = arg.split(":")[0].strip()
            if user_val in {"root", "0"}:
                current_stage["has_non_root_user"] = False
                add(
                    "HIGH",
                    line_no,
                    "explicit-root-user",
                    "Switching explicitly to root user weakens runtime isolation.",
                )
            else:
                current_stage["has_non_root_user"] = True

        if cmd in {"ENV", "ARG"}:
            # Check key names (KEY=VALUE or KEY VALUE)
            key = re.split(r"[=\s]", arg, maxsplit=1)[0]
            if SECRET_NAME_RE.search(key):
                add(
                    "HIGH",
                    line_no,
                    "secret-in-env-or-arg",
                    f"'{cmd} {key}' may bake a secret into image layer history; use BuildKit --mount=type=secret or runtime injection.",
                )

        if cmd == "ADD":
            if re.search(r"https?://", arg, re.IGNORECASE):
                add(
                    "HIGH",
                    line_no,
                    "add-remote-url",
                    "Avoid 'ADD http(s)://...'; fetch explicitly with curl/checksum verification or COPY local verified artifacts.",
                )

        if cmd == "COPY":
            if re.search(r"(^|\s)\.env(\S*)(\s|$)", arg):
                add(
                    "HIGH",
                    line_no,
                    "copy-dotenv",
                    "Copying '.env' into the image bakes secrets into layers; inject env vars at runtime instead.",
                )

        if cmd == "RUN":
            if re.search(r"(curl|wget)\b[^|]*\|\s*(sh|bash)\b", arg):
                add(
                    "HIGH",
                    line_no,
                    "curl-pipe-shell",
                    "Avoid piping remote downloads directly to shell; verify checksums or install via signed package repos.",
                )
            if "apt-get install" in arg:
                if "--no-install-recommends" not in arg:
                    add(
                        "LOW",
                        line_no,
                        "apt-no-install-recommends",
                        "Pass '--no-install-recommends' to apt-get install to avoid bloating the image.",
                    )
                if "/var/lib/apt/lists" not in arg:
                    add(
                        "LOW",
                        line_no,
                        "apt-cache-cleanup",
                        "Clean up '/var/lib/apt/lists/*' in the same RUN layer to shrink image size.",
                    )

        if cmd in {"CMD", "ENTRYPOINT"}:
            if not arg.startswith("["):
                add(
                    "MEDIUM",
                    line_no,
                    "shell-form-entrypoint",
                    f"'{cmd}' uses shell form; use JSON exec form ['bin', 'arg'] so PID 1 receives SIGTERM directly.",
                )

    if stages:
        final = stages[-1]
        final_img = str(final["image"]).lower()
        # Distroless :nonroot images already set a non-root user
        if not final["has_non_root_user"] and ":nonroot" not in final_img:
            add(
                "HIGH",
                int(final["line"]),
                "missing-non-root-user",
                "Final stage never sets a non-root USER; add a dedicated unprivileged USER before CMD/ENTRYPOINT.",
            )

    dockerignore = dockerfile_path.parent / ".dockerignore"
    if not dockerignore.exists():
        add(
            "MEDIUM",
            1,
            "missing-dockerignore",
            f"No .dockerignore found next to {dockerfile_path.name}; exclude .git, .env, and build caches.",
        )

    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description="Lint a Dockerfile for production hardening.")
    parser.add_argument("dockerfile", help="Path to Dockerfile")
    parser.add_argument("--json", action="store_true", help="Output findings as JSON")
    args = parser.parse_args()

    path = Path(args.dockerfile)
    if not path.is_file():
        print(f"File not found: {path}", file=sys.stderr)
        return 2

    findings = lint_dockerfile(path)
    if args.json:
        print(json.dumps({"file": str(path), "findings": findings}, indent=2))
    else:
        if not findings:
            print(f"OK: No hardening issues detected in {path}")
        else:
            for item in findings:
                print(
                    f"[{item['severity']}] line {item['line']} ({item['rule']}): {item['message']}"
                )

    has_high = any(f["severity"] == "HIGH" for f in findings)
    return 1 if has_high else 0


if __name__ == "__main__":
    raise SystemExit(main())
