---
name: structured-incident-triage
description: Conduct systematic production incident triage, log/metric/trace correlation, blast-radius containment, hypothesis-driven root cause analysis, and blameless postmortems. Use when investigating outages, 5xx spikes, latency regressions, memory leaks, queue backlogs, or writing post-incident reviews.
---

# Structured Incident Triage

Resolve production incidents faster by separating **mitigation** (stopping user pain) from **root-cause investigation**, using verifiable hypotheses rather than guesswork.

## Core Rule: Mitigate First, Diagnose Second

Do not wait to understand every internal detail before stopping customer impact. If a recent deploy, feature flag, or traffic spike correlates with the failure, **roll back, disable the flag, or shed load first**, while preserving diagnostic evidence (heap dumps, container logs, thread dumps, trace IDs).

## The OODA-Based Triage Loop

### 1. Establish Scope & Blast Radius (First 5 Minutes)

Answer these four questions immediately using telemetry:
- **Who/What is affected?** (All users, one tenant, one region, one endpoint, or background workers only?)
- **What is the symptom?** (Elevated 5xx, p99 latency spike, connection pool exhaustion, OOMKilled pods, consumer lag?)
- **When did it start?** Pinpoint the exact minute in metrics to correlate with deploys, config changes, cron jobs, or upstream incidents.
- **What changed?** Check recent deployments, feature flag toggles, database migrations, certificate expirations, and dependency releases.

### 2. Preserve Evidence Before Destructive Mitigation

Before restarting crashed pods or rolling back instances, capture ephemeral state:
- Recent error logs and stack traces (around `T_start - 5m` to `T_start + 5m`).
- Current resource saturation (`CPU`, `RSS/heap`, open file descriptors, DB active connections / locks).
- Sample failing `trace_id` or `request_id` values.

### 3. Correlate Signals Across the Stack (USE + RED)

Avoid staring at isolated logs. Cross-check **RED** (request-level) and **USE** (resource-level) signals:

| Layer | Key Metrics (RED / USE) | Common Failure Signatures |
| :--- | :--- | :--- |
| **Edge / LB** | Request rate, 4xx/5xx ratio, TLS errors, upstream timeouts | Traffic surge, DDoS, bad WAF rule, expired cert |
| **App Service** | Latency (p50/p95/p99), error rate, goroutine/thread count, GC pause | Deadlock, retry storm, memory leak, unindexed query |
| **Database** | Active vs. max connections, lock waits, replication lag, IOPS | Connection pool exhaustion, long-running transaction blocking writes |
| **Queues / Async** | Queue depth, consumer lag, dead-letter rate, visibility timeouts | Poison-pill message causing crash loop, downstream rate limiting |

### 4. Form & Test Explicit Hypotheses

Write hypotheses explicitly in the incident log to avoid circular debugging:

> **Hypothesis**: `checkout-service` p99 jumped at 14:12 UTC because commit `abc1234` removed connection pooling on the Redis client, exhausting ephemeral ports under peak load.
> **Test**: Check `netstat`/socket count and Redis `connected_clients` metric at 14:12 UTC; compare against commit `abc1234` diff.
> **Outcome**: Confirmed / Refuted (record actual numbers).

If a test refutes the hypothesis, cross it off and test the next most likely explanation. Never apply blind "shotgun" config tweaks simultaneously.

### 5. Watch for Secondary Failure Modes (Cascades)

- **Retry Storms**: Failing downstream calls + aggressive client retries without exponential backoff and jitter multiply load by `N * retries`. Disable or cap retries while recovering.
- **Thundering Herd**: Restarting an entire cache or service tier cold sends all traffic straight to the database. Warm caches or ramp traffic gradually via canary/weight shifting.
- **Health Check Crash Loops**: Slow DB responses cause liveness probes to time out, triggering Kubernetes restarts that worsen capacity. Separate `/livez` (process alive) from `/readyz` (dependencies ready).

## Blameless Postmortem Template

Once service is restored and verified stable, produce a concise postmortem within 48 hours:

```markdown
# Incident Postmortem: <Short Title>
- **Severity**: SEV-1 / SEV-2 / SEV-3
- **Duration**: YYYY-MM-DD HH:MM UTC – HH:MM UTC (X hours Y mins)
- **Customer Impact**: <Quantified scope: % of requests failed, affected regions/features>

## Summary
<2-3 sentences explaining what failed, how it was mitigated, and the root cause.>

## Timeline (UTC)
- **HH:MM**: Trigger event occurred (e.g., deploy `v2.14.0`).
- **HH:MM**: Alert fired (`High5xxRate` on `orders-api`).
- **HH:MM**: On-call acknowledged; captured logs and identified connection spike.
- **HH:MM**: Rolled back to `v2.13.9`; error rate returned to baseline.

## Root Cause & Contributing Factors
- **Proximate cause**: <Immediate technical trigger>
- **Systemic factors**: <Missing timeout, missing canary check, unmonitored queue, etc.>

## Action Items
| Action | Type (Prevent / Detect / Mitigate) | Owner | Target Date |
| :--- | :--- | :--- | :--- |
| Add `lock_timeout` and pool saturation alert | Detect / Prevent | @team | YYYY-MM-DD |
```

## Guidelines

- **Never assign individual blame**: Focus on system gaps (missing guardrails, unclear runbooks, absent alerts, unsafe defaults).
- **Timestamp everything in UTC** to eliminate timezone conversion errors across distributed teams and logs.
- **Verify recovery with metrics**, not a single `curl`: confirm error rates, latency percentiles, and queue lag return to baseline for at least 15–30 minutes before closing the incident.
