---
name: kubernetes-production-readiness
description: Audit and harden Kubernetes Deployment, StatefulSet, Pod, HPA, and PDB manifests for zero-downtime rollouts, accurate probes, resource sizing, and runtime resilience. Use whenever creating or reviewing Kubernetes YAML manifests or Helm output, debugging CrashLoopBackOff or 502 errors during deployments, configuring liveness/readiness/startup probes, setting CPU/memory requests and limits, tuning PodDisruptionBudgets, or preventing pod eviction and scheduling single points of failure.
---

# Kubernetes Production Readiness

Design and audit Kubernetes workloads so pods survive node drains, scale without CFS throttling or OOMKills, and deploy with zero dropped requests.

## Core Principles

1. **Separate readiness from liveness**: `readinessProbe` controls whether a pod receives Service traffic; `livenessProbe` kills and restarts the container. Never put external dependency checks (PostgreSQL, Redis, upstream APIs) inside `livenessProbe`—a brief database blip will trigger a cluster-wide `CrashLoopBackOff` storm instead of gracefully pausing traffic.
2. **Drain endpoints before killing the process**: Kubernetes removes a pod from `EndpointSlice`/load balancers asynchronously in parallel with sending `SIGTERM`. Without a `preStop` sleep, the application closes its socket while kube-proxy or an Ingress controller is still routing live requests to it, causing `502 Bad Gateway` spikes on every deploy.
3. **Right-size QoS instead of guessing limits**: Under-allocated `memory` requests get pods evicted first during node pressure; missing `memory` limits let one leaky pod OOM the node; overly tight `cpu` limits cause severe tail-latency spikes via Linux CFS quota throttling even when the node has idle CPU.

## Workflow

### Step 1: Run the Manifest Audit Script

Before reviewing manifests line by line, run the bundled auditor against a file or directory of rendered YAML (e.g., Kustomize or `helm template` output):

```bash
python3 scripts/audit_k8s_manifests.py path/to/manifests/
```

Add `--json` for machine-readable output or `--strict` to fail on `MEDIUM` findings as well as `HIGH`.

### Step 2: Configure Probes Without Cascading Restarts

Use each probe strictly for its intended failure mode:

- **`startupProbe`**: Protects slow-booting apps (JVM, ML models, large caches) while starting. `livenessProbe` and `readinessProbe` stay disabled until `startupProbe` succeeds, avoiding premature kills without setting huge `initialDelaySeconds`.
- **`readinessProbe`**: Checks `/readyz` (fast check of app warmup + critical local dependencies or pool readiness). Failing it removes the pod from load balancing without restarting it.
- **`livenessProbe`**: Checks `/livez` (process event loop / deadlock check only—never query external DBs or downstream services).

```yaml
startupProbe:
  httpGet:
    path: /livez
    port: http
  periodSeconds: 5
  failureThreshold: 24 # up to 120s startup window
readinessProbe:
  httpGet:
    path: /readyz
    port: http
  periodSeconds: 5
  failureThreshold: 3
livenessProbe:
  httpGet:
    path: /livez
    port: http
  periodSeconds: 10
  failureThreshold: 3
```

### Step 3: Set Requests, Memory Limits, and Avoid CPU Throttling Traps

- **Always set `requests.cpu` and `requests.memory`**: Set them to realistic steady-state P50–P90 usage so the scheduler places pods accurately and avoids node overcommit.
- **Always set `limits.memory`**: Keep `limits.memory` equal to or slightly above `requests.memory` (`Guaranteed` or high-priority `Burstable` QoS) so a single memory leak hits `OOMKilled` predictably instead of destabilizing co-located pods.
- **Be deliberate with `limits.cpu`**: For latency-sensitive HTTP/gRPC services, either omit `limits.cpu` (relying on `requests.cpu` shares for fair contention) or set generous burst headroom. Hard `cpu` limits enforce 100ms CFS periods—a bursty 150ms request can get frozen for 80ms even on an almost idle node.

### Step 4: Guarantee Zero-Downtime Rollouts and Node Drains

Pair rolling update settings, `preStop` hooks, `PodDisruptionBudget`, and zone spreading:

```yaml
spec:
  replicas: 3
  strategy:
    type: RollingUpdate
    rollingUpdate:
      maxUnavailable: 0
      maxSurge: 1
  template:
    spec:
      terminationGracePeriodSeconds: 45
      topologySpreadConstraints:
        - maxSkew: 1
          topologyKey: topology.kubernetes.io/zone
          whenUnsatisfiable: ScheduleAnyway
          labelSelector:
            matchLabels:
              app: payments-api
      containers:
        - name: api
          image: ghcr.io/acme/payments-api:v1.8.2@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef
          lifecycle:
            preStop:
              exec:
                command: ["/bin/sh", "-c", "sleep 5"]
```

And pair every multi-replica Deployment/StatefulSet with a `PodDisruptionBudget` so cluster autoscaling, node upgrades, and spot interruptions cannot evict all replicas simultaneously:

```yaml
apiVersion: policy/v1
kind: PodDisruptionBudget
metadata:
  name: payments-api-pdb
spec:
  minAvailable: 2 # or maxUnavailable: 1 (never minAvailable: 100% or equal to replicas!)
  selector:
    matchLabels:
      app: payments-api
```

Note: Setting `minAvailable == replicas` (or `maxUnavailable: 0`) permanently blocks `kubectl drain` and cluster node upgrades—always leave at least 1 replica allowed down.

### Step 5: Harden Container Runtime and Supply Chain

- **Pin immutable images**: Never deploy `:latest` or bare image names; pin a semantic version tag and ideally `@sha256:...` digest.
- **Drop privileges**: Set `runAsNonRoot: true`, `allowPrivilegeEscalation: false`, `readOnlyRootFilesystem: true` (with an `emptyDir` at `/tmp` if needed), and `capabilities.drop: ["ALL"]`.
- **Keep HPA stable**: Configure `behavior.scaleDown.stabilizationWindowSeconds` (e.g., `300`) so transient traffic dips do not thrash pods and warm caches.

## Verification Checklist

- [ ] **Manifest audit clean**: `python3 scripts/audit_k8s_manifests.py` reports zero `HIGH` findings and all `MEDIUM` findings are resolved or explicitly justified.
- [ ] **Liveness isolated from dependencies**: `/livez` succeeds even if downstream DB/cache is temporarily unreachable.
- [ ] **Zero-502 rolling restart**: Run `kubectl rollout restart deployment/<name>` while sending steady traffic; verify zero HTTP 5xx/connection-reset errors.
- [ ] **PDB allows node drain**: Confirm `minAvailable < replicas` (or `maxUnavailable >= 1`) so voluntary node drains succeed.
- [ ] **Zone resilience**: Confirm `replicas >= 2` and `topologySpreadConstraints` or `podAntiAffinity` prevents all pods from landing on one node/AZ.
