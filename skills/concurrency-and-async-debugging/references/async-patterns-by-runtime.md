# Concurrency and Cancellation Patterns by Runtime

## Python (`asyncio`)

- **Structured fan-out with timeout and bounded concurrency**:

```python
import asyncio


async def fetch_all_bounded(items: list[str], fetch_one, limit: int = 10) -> list[dict]:
    sem = asyncio.Semaphore(limit)

    async def worker(item: str) -> dict:
        async with sem:
            return await fetch_one(item)

    async with asyncio.timeout(10.0):
        async with asyncio.TaskGroup() as tg:
            tasks = [tg.create_task(worker(item)) for item in items]
    return [t.result() for t in tasks]
```

- **Safe background task tracking**: Always keep a strong reference (`background_tasks.add(task); task.add_done_callback(background_tasks.discard)`) and handle exceptions explicitly. Never catch `CancelledError` and return normally without re-raising.

## Node.js / TypeScript

- **Propagate `AbortSignal` into `fetch` and timers**: Combine request disconnect signals with an explicit deadline using `AbortSignal.any([reqSignal, AbortSignal.timeout(5000)])`.
- **Clean up `EventEmitter` listeners and intervals**: Pair every `.on(...)` / `setInterval(...)` inside request or component lifecycles with `.off(...)` / `clearInterval(...)` to avoid `MaxListenersExceededWarning` memory leaks.
- **Avoid `Promise.all` on huge arrays**: Process in bounded worker queues (e.g., `p-limit` or fixed worker loops) and inspect `Promise.allSettled` when partial failures should not abort completed items, still logging every rejected reason.

## Go

- **Always pass `ctx context.Context` as the first parameter** and select on `<-ctx.Done()` in loops, retries, and channel sends/receives so goroutines exit immediately when callers cancel.
- **Prevent goroutine leaks on unbuffered channels**: If a receiver may exit early on timeout, either use a `select` with `<-ctx.Done()` on the sender or size a single-result channel to buffer `1` (`make(chan result, 1)`).
- **Use `errgroup.WithContext` for concurrent subtasks** and always run `go test -race ./...` in CI.
