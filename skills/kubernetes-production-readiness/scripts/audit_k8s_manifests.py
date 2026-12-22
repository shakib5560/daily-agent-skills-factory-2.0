#!/usr/bin/env python3
"""Static production-readiness auditor for Kubernetes YAML manifests."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import yaml

WORKLOAD_KINDS = {"Deployment", "StatefulSet", "DaemonSet", "Pod", "Job", "CronJob"}
LONG_RUNNING_KINDS = {"Deployment", "StatefulSet", "DaemonSet"}


def iter_yaml_files(target: Path) -> list[Path]:
    if target.is_file():
        return [target]
    files = sorted(
        p for p in target.rglob("*") if p.is_file() and p.suffix.lower() in {".yml", ".yaml"}
    )
    return files


def extract_pod_spec(doc: dict[str, Any]) -> tuple[dict[str, Any] | None, int | None]:
    kind = doc.get("kind")
    spec = doc.get("spec")
    if not isinstance(spec, dict):
        return None, None

    if kind == "Pod":
        return spec, None
    if kind in {"Deployment", "StatefulSet", "DaemonSet", "Job"}:
        replicas = spec.get("replicas") if kind in {"Deployment", "StatefulSet"} else None
        template = spec.get("template")
        if isinstance(template, dict) and isinstance(template.get("spec"), dict):
            return template["spec"], replicas if isinstance(replicas, int) else None
    if kind == "CronJob":
        job_tpl = spec.get("jobTemplate")
        if isinstance(job_tpl, dict):
            job_spec = job_tpl.get("spec", {})
            if isinstance(job_spec, dict):
                template = job_spec.get("template", {})
                if isinstance(template, dict) and isinstance(template.get("spec"), dict):
                    return template["spec"], None
    return None, None


def extract_pod_labels(doc: dict[str, Any]) -> dict[str, str]:
    kind = doc.get("kind")
    if kind == "Pod":
        labels = doc.get("metadata", {}).get("labels", {})
        return labels if isinstance(labels, dict) else {}
    spec = doc.get("spec", {})
    if isinstance(spec, dict):
        template = spec.get("template", {})
        if isinstance(template, dict):
            labels = template.get("metadata", {}).get("labels", {})
            return labels if isinstance(labels, dict) else {}
    return {}


def labels_match(selector: dict[str, Any], labels: dict[str, str]) -> bool:
    match_labels = selector.get("matchLabels")
    if not isinstance(match_labels, dict) or not match_labels:
        return False
    return all(labels.get(k) == v for k, v in match_labels.items())


def probe_signature(probe: Any) -> str | None:
    if not isinstance(probe, dict):
        return None
    normalized = {
        k: probe[k]
        for k in ("httpGet", "tcpSocket", "exec", "grpc")
        if k in probe
    }
    if not normalized:
        return None
    return json.dumps(normalized, sort_keys=True)


def audit_documents(paths: list[Path]) -> list[dict[str, Any]]:
    docs_with_source: list[tuple[Path, dict[str, Any]]] = []
    pdbs: list[dict[str, Any]] = []
    findings: list[dict[str, Any]] = []

    def add(severity: str, path: Path, resource: str, rule: str, message: str) -> None:
        findings.append(
            {
                "severity": severity,
                "file": str(path),
                "resource": resource,
                "rule": rule,
                "message": message,
            }
        )

    for path in paths:
        try:
            raw = path.read_text(encoding="utf-8")
            for doc in yaml.safe_load_all(raw):
                if not isinstance(doc, dict) or "kind" not in doc:
                    continue
                docs_with_source.append((path, doc))
                if doc.get("kind") == "PodDisruptionBudget":
                    pdbs.append(doc)
                    spec = doc.get("spec", {})
                    if isinstance(spec, dict) and spec.get("maxUnavailable") == 0:
                        name = doc.get("metadata", {}).get("name", "<unnamed>")
                        add(
                            "HIGH",
                            path,
                            f"PodDisruptionBudget/{name}",
                            "blocking-pdb",
                            "PDB sets maxUnavailable: 0, which blocks voluntary node drains and cluster upgrades.",
                        )
        except yaml.YAMLError as exc:
            add("HIGH", path, "<yaml>", "invalid-yaml", f"Failed to parse YAML: {exc}")

    for path, doc in docs_with_source:
        kind = doc.get("kind")
        if kind not in WORKLOAD_KINDS:
            continue
        name = doc.get("metadata", {}).get("name", "<unnamed>")
        resource = f"{kind}/{name}"
        pod_spec, replicas = extract_pod_spec(doc)
        if pod_spec is None:
            continue

        pod_sec = pod_spec.get("securityContext") or {}
        pod_non_root = isinstance(pod_sec, dict) and pod_sec.get("runAsNonRoot") is True

        containers = pod_spec.get("containers")
        if not isinstance(containers, list) or not containers:
            add("HIGH", path, resource, "no-containers", "Workload has no containers defined.")
            continue

        for container in containers:
            if not isinstance(container, dict):
                continue
            cname = container.get("name", "<container>")
            c_ref = f"{resource} ({cname})"

            # 1. Image pinning
            image = str(container.get("image", ""))
            if not image:
                add("HIGH", path, c_ref, "missing-image", "Container does not specify an image.")
            elif "@sha256:" not in image:
                tag_part = image.split("/")[-1]
                if ":" not in tag_part or image.endswith(":latest"):
                    add(
                        "MEDIUM",
                        path,
                        c_ref,
                        "unpinned-image-tag",
                        f"Image '{image}' uses ':latest' or omits a tag; pin a release tag or @sha256 digest.",
                    )

            # 2. Resource requests and memory limits
            resources = container.get("resources") or {}
            requests = resources.get("requests") or {}
            limits = resources.get("limits") or {}
            if not isinstance(requests, dict) or "cpu" not in requests or "memory" not in requests:
                add(
                    "MEDIUM",
                    path,
                    c_ref,
                    "missing-resource-requests",
                    "Set both resources.requests.cpu and resources.requests.memory for accurate scheduling and QoS.",
                )
            if not isinstance(limits, dict) or "memory" not in limits:
                add(
                    "MEDIUM",
                    path,
                    c_ref,
                    "missing-memory-limit",
                    "Set resources.limits.memory to contain memory leaks and avoid node-wide OOM instability.",
                )

            # 3. Security context
            c_sec = container.get("securityContext") or {}
            if isinstance(c_sec, dict):
                if c_sec.get("privileged") is True:
                    add(
                        "HIGH",
                        path,
                        c_ref,
                        "privileged-container",
                        "Container runs with privileged: true; remove unless strictly required for node-level agents.",
                    )
                if c_sec.get("allowPrivilegeEscalation") is not False:
                    add(
                        "MEDIUM",
                        path,
                        c_ref,
                        "privilege-escalation-allowed",
                        "Set securityContext.allowPrivilegeEscalation: false.",
                    )
                c_non_root = c_sec.get("runAsNonRoot")
                if c_non_root is False or (c_non_root is None and not pod_non_root):
                    add(
                        "MEDIUM",
                        path,
                        c_ref,
                        "missing-run-as-non-root",
                        "Set runAsNonRoot: true in pod or container securityContext.",
                    )
            elif not pod_non_root:
                add(
                    "MEDIUM",
                    path,
                    c_ref,
                    "missing-container-security-context",
                    "Add container securityContext with runAsNonRoot: true and allowPrivilegeEscalation: false.",
                )

            # 4. Probes and graceful shutdown for long-running services
            if kind in LONG_RUNNING_KINDS:
                readiness = container.get("readinessProbe")
                liveness = container.get("livenessProbe")
                if not readiness:
                    add(
                        "MEDIUM",
                        path,
                        c_ref,
                        "missing-readiness-probe",
                        "Add readinessProbe so traffic stops before unhealthy or warming pods receive requests.",
                    )
                if not liveness:
                    add(
                        "LOW",
                        path,
                        c_ref,
                        "missing-liveness-probe",
                        "Consider adding a lightweight livenessProbe (/livez) independent of external dependencies.",
                    )
                if readiness and liveness:
                    r_sig = probe_signature(readiness)
                    l_sig = probe_signature(liveness)
                    if r_sig and r_sig == l_sig:
                        add(
                            "MEDIUM",
                            path,
                            c_ref,
                            "identical-liveness-readiness",
                            "livenessProbe and readinessProbe hit the exact same endpoint/check; keep external dependency checks out of livenessProbe to prevent restart storms.",
                        )

                lifecycle = container.get("lifecycle") or {}
                if not isinstance(lifecycle, dict) or "preStop" not in lifecycle:
                    add(
                        "LOW",
                        path,
                        c_ref,
                        "missing-prestop-hook",
                        "No lifecycle.preStop hook found; add a brief preStop sleep (e.g., 5s) for HTTP/gRPC pods so load balancers drain before SIGTERM.",
                    )

        # 5. High-availability checks for Deployments / StatefulSets
        if kind in {"Deployment", "StatefulSet"}:
            effective_replicas = 1 if replicas is None else replicas
            if effective_replicas == 1:
                add(
                    "LOW",
                    path,
                    resource,
                    "single-replica",
                    "Workload defaults to or specifies 1 replica; use >=2 replicas for production high availability.",
                )
            elif effective_replicas >= 2:
                labels = extract_pod_labels(doc)
                has_pdb = any(
                    labels_match(pdb.get("spec", {}).get("selector", {}), labels)
                    for pdb in pdbs
                    if isinstance(pdb.get("spec"), dict)
                )
                if not has_pdb:
                    add(
                        "MEDIUM",
                        path,
                        resource,
                        "missing-pdb",
                        f"Workload has {effective_replicas} replicas but no matching PodDisruptionBudget was found in audited manifests.",
                    )
                if not pod_spec.get("topologySpreadConstraints") and not (
                    isinstance(pod_spec.get("affinity"), dict)
                    and "podAntiAffinity" in pod_spec.get("affinity", {})
                ):
                    add(
                        "LOW",
                        path,
                        resource,
                        "missing-spread-constraints",
                        "Add topologySpreadConstraints or podAntiAffinity so replicas distribute across nodes/zones.",
                    )

    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit Kubernetes manifests for production readiness.")
    parser.add_argument("path", type=Path, help="YAML file or directory containing Kubernetes manifests")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit non-zero on MEDIUM findings as well as HIGH findings",
    )
    args = parser.parse_args()

    if not args.path.exists():
        print(f"Error: path not found: {args.path}", file=sys.stderr)
        return 2

    files = iter_yaml_files(args.path)
    if not files:
        print(f"Error: no .yml/.yaml files found under {args.path}", file=sys.stderr)
        return 2

    findings = audit_documents(files)

    if args.json:
        print(json.dumps({"files_scanned": len(files), "findings": findings}, indent=2))
    else:
        if not findings:
            print(f"PASS: audited {len(files)} manifest file(s) with no issues found.")
        else:
            for item in findings:
                print(
                    f"[{item['severity']}] {item['file']} :: {item['resource']} "
                    f"({item['rule']}): {item['message']}"
                )
            print(f"\nTotal findings: {len(findings)} across {len(files)} file(s).")

    fail_severities = {"HIGH", "MEDIUM"} if args.strict else {"HIGH"}
    return 1 if any(f["severity"] in fail_severities for f in findings) else 0


if __name__ == "__main__":
    sys.exit(main())
