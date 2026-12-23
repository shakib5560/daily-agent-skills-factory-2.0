---
name: concurrency-and-async-debugging
description: Diagnose and fix race conditions, deadlocks, async event-loop blocking, goroutine/task leaks, cancellation bugs, and ungraceful shutdowns across Python asyncio, Node.js/TypeScript, and Go services. Use whenever debugging intermittent race conditions, hung requests, event-loop lag, memory/goroutine growth over time, missing AbortController or context cancellation, lock-ordering deadlocks, or unhandled background task failures.
---

# Concurrency and Async Debugging

Eliminate intermittent races, hung workers, and resource leaks by enforcing structured concurrency, explicit cancellation propagation, and bounded parallelism.

## Core Principles

1. **Every spawned task needs an owner and a bound**: Fire-and-forget background tasks (`asyncio.create_task` without tracking, unawaited Promises, `go func()` without a stop signal) silently drop exceptions and leak memory or connections during shutdown.
2. **Never block the event loop**: Synchronous CPU work, blocking disk/DNS/HTTP calls, or synchronous locks inside an `asyncio` or Node.js event loop stall *every* concurrent request on that worker process.
3. **Propagate cancellation and deadlines end-to-end**: If an HTTP caller disconnects or times out, keeping the downstream DB query or LLM call running wastes pool connections and turns minor slowness into cascading saturation.

## Workflow

### Step 1: Reproduce and Classify the Failure Mode

Identify which failure pattern matches the observed symptoms:

| Symptom | Likely Root Cause | First Diagnostic |
| :--- | :--- | :--- |
| Requests hang forever under load, CPU near 0% | **Deadlock** (inconsistent lock order) or **connection-pool exhaustion** (leaked connections) | Dump stack traces (`SIGUSR1`, `pprof /debug/pprof/goroutine`, `faulthandler`) |
| All requests spike in latency together on one worker | **Event-loop starvation** (sync I/O, huge `JSON.parse`, regex backtracking, sync crypto) | Profile event-loop lag / CPU flamegraph |
| RSS memory or task count climbs steadily until OOM | **Task/goroutine/listener leak** or unbounded in-memory queue | Track active task/goroutine count and `EventEmitter` listener counts |
| Rare data corruption or duplicate charges under concurrency | **TOCTOU race** (check-then-act across `await` or threads without atomic guard) | Inspect shared state mutated across suspension points |

### Step 2: Fix Event-Loop Blocking and Shared-State Races

- **Offload blocking work**: In Python `asyncio`, move sync libraries/CPU work to `asyncio.to_thread(...)` or a bounded process pool (`ProcessPoolExecutor`). In Node.js, avoid `*Sync` filesystem/crypto calls on request paths and offload heavy CPU tasks to `worker_threads`.
- **Eliminate check-then-act races across `await`**: Any code that reads state, `await`s an I/O call, and then writes based on the old read can interleave with another request. Use atomic DB updates (`UPDATE ... WHERE version = ?`, `INSERT ... ON CONFLICT`), Redis Lua/locks, or per-key async locks—never a bare `if not exists: await create()`.
- **Enforce strict lock ordering**: When multiple mutexes/locks must be held simultaneously, acquire them in one global canonical order everywhere (or prefer message passing / single-writer ownership to avoid multi-lock designs).

### Step 3: Enforce Structured Concurrency and Bounded Fan-Out

Never fire unbounded `Promise.all(items.map(...))` or `asyncio.gather(*many_tasks)` over untrusted or large batches—10,000 items will exhaust sockets, file descriptors, and downstream rate limits immediately:

- **Bound concurrency with a semaphore or worker pool**: Cap in-flight fan-out (e.g., `asyncio.Semaphore(10)` or `p-limit(10)`).
- **Use structured task groups**: Prefer `asyncio.TaskGroup` (Python 3.11+) or `errgroup.WithContext` (Go) so exceptions cancel sibling tasks immediately instead of leaking orphaned work.
- **Retain references to background tasks**: In Python `asyncio`, store tasks in a `set` with `task.add_done_callback(tasks.discard)` and log exceptions in a done callback; otherwise garbage collection can destroy an unreferenced task mid-flight and swallow errors.

### Step 4: Propagate Deadlines, Cancellation, and Graceful Shutdown

See [async-patterns-by-runtime.md](references/async-patterns-by-runtime.md) for concrete `asyncio`, Node.js (`AbortController`), and Go (`context.Context`) implementations.

1. **Attach timeouts at every I/O boundary**: Never use default infinite HTTP/DB client timeouts. Pass `context.Context` (Go) or `AbortSignal.timeout(...)` / `asyncio.timeout(...)` down through HTTP clients, DB drivers, and subprocesses.
2. **Do not swallow cancellation**: Catch `asyncio.CancelledError` (Python) or check `ctx.Err()` (Go) only to clean up resources, then re-raise/return so upstream callers know cancellation occurred.
3. **Drain cleanly on `SIGTERM`**: Stop accepting new connections, cancel/wait for in-flight work up to a grace period (less than Kubernetes `terminationGracePeriodSeconds`), then close DB/Redis pools cleanly.

## Verification Checklist

- [ ] **No unawaited or untracked tasks**: Background tasks are tracked, exceptions are logged/surfaced, and no unawaited promises or orphaned goroutines exist.
- [ ] **Concurrency bounded**: Batch/fan-out operations enforce an explicit concurrency limit (semaphore/pool) and per-call timeout.
- [ ] **Event loop stays responsive**: Zero blocking `*Sync` calls, sync HTTP clients (`requests` inside `async def`), or unbounded CPU loops on request threads.
- [ ] **Race detector / stress test passes**: Run `go test -race ./...`, concurrent pytest stress tests, or load tests verifying zero deadlocks, races, or leaked tasks.
- [ ] **Graceful shutdown tested**: Sending `SIGTERM` under active traffic drains in-flight requests cleanly without dropping mid-flight work or leaking pool connections.
