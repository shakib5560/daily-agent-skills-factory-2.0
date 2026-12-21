---
name: rate-limiting-and-backpressure
description: Design and implement API rate limiters, concurrency caps, load shedding, circuit breakers, and client-side adaptive retries. Use whenever protecting endpoints from traffic spikes or brute-force abuse, implementing Redis token-bucket or sliding-window limiters, fixing thundering-herd retries or cascading timeouts, setting 429/Retry-After headers, or adding bounded queues and backpressure to workers and services.
---

# Rate Limiting and Backpressure

Protect services from traffic spikes, noisy-neighbor tenants, brute-force abuse, and cascading retry storms using atomic rate limits, bounded concurrency, and graceful load shedding.

## Core Principles

1. **Rate limits bound *request rate*; concurrency limits bound *in-flight work***: A 100 req/s rate limit does not protect your database if a slow downstream turns each request into a 10-second query (accumulating 1,000 concurrent connections). Pair rate limits (requests/time) with concurrency limits (in-flight slots).
2. **Never do non-atomic `GET` + `SET` rate limiting**: Reading a counter from Redis and incrementing it in a second command loses counts under concurrency. Use an atomic Lua script or `MULTI` pipeline.
3. **Do not amplify overload with blind retries**: If every layer in a 3-hop call stack retries 3 times on timeout, 1 failing request becomes $3^3 = 27$ requests—turning a brief blip into a prolonged outage.

## Workflow

### Step 1: Choose the Right Limiting Algorithm

| Need | Recommended Algorithm | Why |
| :--- | :--- | :--- |
| Allow short legitimate bursts while capping sustained rate | **Token Bucket** | Refills at steady rate `r` up to burst capacity `b`; smooths traffic without punishing bursty clients |
| Strict abuse / login brute-force cap without boundary spikes | **Sliding Window Counter** | Prevents the 2x burst problem of fixed windows (e.g., 100 req at `:59` + 100 req at `:01`) with O(1) memory |
| Protect DB pools, GPUs, or slow third-party APIs | **Concurrency Limiter (Semaphore)** | Sheds load immediately when all worker slots are occupied, regardless of request rate |

See [redis-rate-limit-scripts.md](references/redis-rate-limit-scripts.md) for production-ready atomic Redis Lua scripts for Token Bucket and Sliding Window Counter.

### Step 2: Key Limits on Authenticated Identity + Endpoint Class

- **Never rely solely on IP address for authenticated traffic**: Corporate NATs, mobile carriers, and VPNs put thousands of legitimate users behind one IP. Key on `tenant_id` or `user_id` for authenticated routes, and IP (using the *trusted* proxy `X-Forwarded-For` hop, never raw spoofable headers) only for unauthenticated endpoints (`/login`, `/signup`, `/password-reset`).
- **Separate cheap reads from expensive writes/auth**: A user loading 30 dashboard assets should not share a bucket with `POST /v1/exports` or `POST /auth/login`.
- **Decide fail-open vs. fail-closed if Redis is unavailable**:
  - **General API endpoints**: Fail **open** (with local in-memory fallback cap) so a Redis hiccup doesn't cause a total site outage.
  - **Auth / OTP / password-reset / billing endpoints**: Fail **closed** (or enforce a tight per-instance fallback limit) to prevent credential stuffing during cache outages.

### Step 3: Return Standard `429` Headers and Machine-Readable Errors

Tell well-behaved clients *when* to come back so they pause instead of hammering the endpoint:

```http
HTTP/1.1 429 Too Many Requests
Retry-After: 12
RateLimit-Limit: 100
RateLimit-Remaining: 0
RateLimit-Reset: 12
Content-Type: application/problem+json

{
  "type": "https://api.example.com/errors/rate-limited",
  "title": "Too Many Requests",
  "status": 429,
  "detail": "Rate limit exceeded for tenant acme-corp. Retry after 12 seconds."
}
```

### Step 4: Add Backpressure, Bounded Queues, and Load Shedding

Unbounded queues hide overload until memory OOMs and latency balloons past client timeouts—causing clients to retry requests your server is *still working on*.

- **Bound every queue and worker pool**: Size internal queues explicitly (e.g., max 200 waiting tasks). When full, immediately reject new work with `503 Service Unavailable` + `Retry-After` rather than letting latency climb to 60 seconds.
- **Check request deadlines before starting expensive work**: Propagate the caller's deadline/timeout header (or `ctx.Done()` in Go / `AbortSignal` in Node). If a queued request has already exceeded its deadline or the client disconnected, drop it immediately.
- **Isolate dependencies with bulkheads**: Give each downstream integration (e.g., Stripe, Search, Email) its own bounded HTTP connection pool and concurrency cap so one slow vendor cannot starve threads needed by healthy endpoints.

### Step 5: Enforce Client-Side Retry Budgets and Circuit Breakers

- **Retry only idempotent operations and transient codes**: Retry `GET`/`PUT`/`DELETE` (or `POST` with an `Idempotency-Key`) on network errors, `408`, `429`, `502`, `503`, `504`. Never retry `400`, `401`, `403`, `404`, `422`.
- **Honor `Retry-After` and apply full jitter**: Spread retries uniformly over `[0, min(cap, base * 2^attempt)]`.
- **Use a retry budget**: Cap retries at <=10–20% of total outbound request volume (or max 2 retries at leaf callers, 0–1 at intermediate proxies) so a failing dependency doesn't trigger multiplicative load.
- **Open a circuit breaker on sustained failure**: After e.g. >50% failure rate across >=20 requests in a 10s window, open the circuit for 15–30 seconds and fail fast (or serve stale cached fallback), then allow 1–3 half-open probe requests before closing.

## Verification Checklist

- [ ] **Atomic enforcement under concurrency**: Firing 2x the limit simultaneously with parallel requests rejects the excess cleanly without race-condition over-admission.
- [ ] **Header accuracy**: `429` responses include `Retry-After` (in integer seconds) and `RateLimit-*` headers.
- [ ] **No unbounded buffers**: Every worker pool and async queue has an explicit max capacity and a tested `503` rejection path.
- [ ] **Spoofed header protection**: Sending fake `X-Forwarded-For: 1.2.3.4` directly to the app does not bypass IP-based rate limits.
- [ ] **Retry amplification bounded**: Downstream failure tests confirm total upstream retry traffic stays within the configured retry budget.
