# Workload Models, k6 Templates & Little's Law Reference

## 1. Open vs. Closed Workload Models

- **Closed model (`vus: 100` looping `http.get` + `sleep(1)`)**: If the server slows down from 50 ms to 2,000 ms, each VU waits 2,050 ms per iteration instead of 1,050 ms—cutting the actual request rate in half automatically. Because fewer requests arrive, the server queue partially drains and your report hides the catastrophic latency spike (**coordinated omission**).
- **Open model (`ramping-arrival-rate` / `constant-arrival-rate`)**: Real internet users keep arriving independently at `λ` requests/second even if prior requests are slow. If the server cannot clear `λ` req/s, queues grow unboundedly and `p99` exposes the true failure mode.

## 2. k6 Open-Workload Stress & Load Template

```javascript
import http from 'k6/http';
import { check } from 'k6';

export const options = {
  scenarios: {
    steady_open_load: {
      executor: 'ramping-arrival-rate',
      startRate: 20,
      timeUnit: '1s',
      preAllocatedVUs: 100,
      maxVUs: 600, // High ceiling so VU starvation never throttles arrival rate
      stages: [
        { duration: '2m', target: 150 },  // Warmup ramp
        { duration: '10m', target: 150 }, // Steady-state SLO window
        { duration: '3m', target: 300 },  // Stress push to find knee
        { duration: '2m', target: 0 },    // Cool-down
      ],
    },
  },
  thresholds: {
    http_req_failed: ['rate<0.001'],          // < 0.1% errors
    http_req_duration: ['p(95)<250', 'p(99)<600'],
    dropped_iterations: ['count==0'],         // Ensures generator kept up with target RPS
  },
};

export default function () {
  // Sample skewed hot/cold IDs instead of a single constant ID
  const hot = Math.random() < 0.8;
  const id = hot
    ? Math.floor(Math.random() * 500) + 1
    : Math.floor(Math.random() * 100000) + 1;

  const res = http.get(`${__ENV.BASE_URL}/v1/items/${id}`, {
    tags: { name: 'GET /v1/items/:id' }, // Group metrics by route template, not raw ID
  });
  check(res, { 'status is 200': (r) => r.status === 200 });
}
```

Watch `dropped_iterations` in k6 output: if `dropped_iterations > 0`, `maxVUs` or load-generator CPU was exhausted and the target RPS was never actually applied.

## 3. Little's Law Capacity Worksheet

Formula:

```
L = λ × W
```

Where:
- `λ` = arrival rate (requests / second)
- `W` = mean residence / service time (seconds)
- `L` = average number of concurrent in-flight requests

### Step-by-Step Sizing Calculation

1. **Measure steady-state service time `W` under healthy load** (not saturated load): e.g., `W = 0.065 s` (65 ms).
2. **Determine peak RPS `λ_peak`** plus growth & failover margin:
   - Peak traffic: `600 req/s`
   - With 40% headroom (for 1-AZ loss + organic spikes): `λ_design = 600 × 1.4 = 840 req/s`
3. **Compute required concurrency `L_design`**:
   - `L_design = 840 × 0.065 = 54.6` concurrent in-flight requests across the fleet.
4. **Account for per-pod concurrency limit `C_pod`** (derived from your stress test knee—e.g., an event-loop or worker pod stays healthy up to `12` concurrent requests before GC/CPU degrades):
   - `Pods_needed = ceil(54.6 / 12) = 5` pods minimum (plus 1 pod for rolling deploys = `6` pods).
5. **Size downstream DB connections safely**:
   - If each request holds a DB connection for `20 ms` out of the `65 ms` total request time (`W_db = 0.020 s`), active DB concurrency is `840 × 0.020 = 16.8` connections.
   - Configure PgBouncer transaction pooling so total active PostgreSQL connections stay near `2 × CPU_cores + spindles` (typically 20–40), rather than `pods × large_pool_size`.
