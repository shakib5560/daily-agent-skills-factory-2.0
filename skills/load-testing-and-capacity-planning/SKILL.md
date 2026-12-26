---
name: load-testing-and-capacity-planning
description: Design realistic open-workload load, stress, spike, and soak tests (k6, Locust), avoid coordinated omission, identify system saturation bottlenecks, and calculate service capacity and autoscaling targets using Little's Law. Use whenever benchmarking API throughput, validating p95/p99 latency SLOs before launch, sizing DB pools or worker pods, or diagnosing performance cliffs under load.
---

# Load Testing & Capacity Planning

Measure real production capacity accurately by modeling independent request arrival rates, testing realistic data distributions, and translating saturation curves into concrete resource budgets.

## Core Principles

1. **Use open-workload arrival models to avoid coordinated omission**: A closed loop ("50 virtual users each sleep 1s after receiving a response") slows down automatically when the server stalls, hiding queuing explosions and wildly underreporting p99 latency. Drive target requests-per-second (`constant-arrival-rate` / `ramping-arrival-rate`) independently of server response time.
2. **Every system has a saturation knee**: Past the knee, adding concurrency increases queue depth and tail latency (`p99`) while throughput flattens or collapses due to lock contention, GC pauses, or thread-pool exhaustion. Find the knee deliberately rather than stopping at a low happy-path target.
3. **Never benchmark cold or uniform toy data**: Hitting the same 10 cached IDs on an empty database measures Redis or L1 cache speed, not production PostgreSQL I/O or lock contention.

## Workflow

### Step 1: Select the Test Type and SLO Gates

Match the test profile to the engineering question before writing scripts:

| Test Type | Goal | Typical Shape |
| :--- | :--- | :--- |
| **Smoke** | Verify test script, auth tokens, and telemetry work without errors | 1–5 RPS for 1–2 min |
| **Load** | Validate p95/p99 SLOs and error rate at expected peak traffic (e.g., 1x–1.5x peak) | Ramp to peak RPS, hold 15–30 min |
| **Stress / Breakpoint** | Find the exact throughput knee and failure mode (CPU, DB pool, OOM, 503s) | Step-ramp RPS upward until SLOs break |
| **Spike** | Test autoscaler lag, connection pools, and rate limiters under sudden bursts | Sudden jump 1x -> 5x -> 1x |
| **Soak (Endurance)** | Catch memory leaks, connection leaks, disk fill, and pool fragmentation | 70–80% peak RPS for 2–8 hours |

Define explicit pass/fail thresholds before running:
- Error rate (`5xx` + timeouts) `< 0.1%` (or domain SLO)
- `p95` and `p99` latency under SLO targets
- Zero OOMKilled pods, zero unrecovered circuit breakers, bounded queue lag

### Step 2: Build Realistic Open-Model Traffic

1. **Drive arrival rate, not fixed VUs**: Use k6 `ramping-arrival-rate` or `constant-arrival-rate` executors with sufficient `maxVUs` headroom so the generator never becomes the bottleneck.
2. **Mirror production endpoint mix and key skew**: Weight read/write ratios (`80% GET /feed`, `15% GET /items/:id`, `5% POST /orders`) and sample IDs with Zipfian/Pareto hot-key skew rather than uniformly hitting one ID or sequential new IDs only.
3. **Separate load generator resources from the target**: Watch load-generator CPU, ephemeral port exhaustion (`TIME_WAIT`), and file-descriptor limits (`ulimit -n`); if generator CPU hits >75%, client scheduling jitter corrupts server latency measurements.

See [workload-models-and-littles-law.md](references/workload-models-and-littles-law.md) for copy-paste k6 open-model templates and generator sanity checks.

### Step 3: Warm Up and Correlate Infrastructure Telemetry

- **Exclude warmup from pass/fail metrics**: JIT compilation, TLS session caches, DB connection pools, and autoscalers need 2–5 minutes of ramp-up before steady-state measurement begins.
- **Correlate client percentiles with server USE metrics**: When `p99` diverges from `p50`, check where queues formed:
  - **App CPU < 60% while latency climbs**: Usually DB connection pool saturation, lock contention, or blocking downstream HTTP calls.
  - **Throughput drops as concurrency rises**: Thrashing (DB deadlocks, GC stop-the-world pauses, thread context switching).
  - **Step-function latency spikes at fixed intervals**: GC cycles, cron jobs, log-flush pauses, or checkpointing.

### Step 4: Size Capacity & Pools Using Little's Law

Apply **Little's Law** (`L = λ × W`) to convert target throughput (`λ`, req/s) and mean response time (`W`, seconds) into required concurrent slots (`L`):

- Example: Peak `λ = 400 req/s`, mean service time `W = 0.08 s` -> mean in-flight concurrency `L = 32` requests.
- Add burstiness & failover headroom (typically `2x` peak factor or `30–50%` N+1 AZ loss buffer) before choosing pod counts, worker threads, and DB pool sizes.
- **Keep DB connection pools smaller than you think**: A 16-vCPU PostgreSQL primary saturates context switches around 30–60 active connections; queue excess requests in PgBouncer/app semaphores rather than opening 500 direct DB connections across 50 pods.

Consult [workload-models-and-littles-law.md](references/workload-models-and-littles-law.md) for the complete Little's Law sizing worksheet and pool-calculation formulas.

## Verification Checklist

- [ ] **Open-model executor used**: Traffic driven by arrival rate (`RPS`) with `dropped_iterations == 0` on the load generator.
- [ ] **Realistic data & cache state**: Database seeded to production-scale row counts with realistic hot/cold key distribution.
- [ ] **Warmup isolated**: Steady-state SLO evaluation excludes cold-start ramp periods.
- [ ] **Bottleneck identified**: Load test report documents the saturation knee, limiting resource (CPU, DB pool, lock, downstream), and Little's Law headroom calculation.
