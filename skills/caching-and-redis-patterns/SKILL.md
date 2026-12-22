---
name: caching-and-redis-patterns
description: Design and debug production caching layers with Redis, Valkey, or hybrid L1/L2 caches, preventing cache stampedes, cache penetration, hot-key overload, and stale-data bugs. Use whenever implementing Redis caching, fixing thundering-herd DB spikes on cache expiry, choosing eviction policies or TTL jitter, migrating cached schemas safely, replacing KEYS * or slow DEL commands, or deciding between cache-aside, write-through, and negative caching.
---

# Caching and Redis Patterns

Build caching layers that absorb traffic spikes safely without turning cache misses or invalidations into database outages.

## Core Principles

1. **Expect the cache to fail or evict at any moment**: A cache is an optimization, not a source of truth (unless explicitly provisioned as a durable store with AOF/replication). Every read path should handle Redis timeouts gracefully without crashing or stalling worker pools indefinitely.
2. **Prevent coordinated misses and non-existent-key floods**: Simultaneous expiry of hot keys (**cache avalanche**), concurrent rebuilds of a single expired key (**cache stampede**), and repeated queries for missing IDs (**cache penetration**) are the three main ways caches amplify database load instead of reducing it.
3. **Version keys instead of bulk-deleting**: Running `KEYS *` or `FLUSHDB` in production blocks Redis's single-threaded event loop or wipes unrelated workloads. Embed a schema/epoch version inside the key prefix (`v2:user:{id}`) so old entries expire naturally.

## Workflow

### Step 1: Pick the Right Caching Pattern and Key Design

- **Default to Cache-Aside (Lazy Loading)**: Read cache -> on miss, load from DB -> write to cache with TTL. Use **Write-Through** only when write amplification is acceptable and read-your-own-writes consistency is strictly required.
- **Namespace and version every key**: `<service>:v<schema_version>:<entity>:<id>` (e.g., `catalog:v3:sku:88412`). When the cached JSON/Protobuf payload changes, bump `v3` -> `v4` instead of writing fragile migration code or purging keys.
- **Add TTL jitter to prevent avalanches**: When warming or writing bulk keys, randomize TTLs (`base_ttl + random.uniform(0, base_ttl * 0.15)`) so thousands of items inserted together do not expire on the exact same second.

### Step 2: Defend Against Cache Stampede, Penetration, and Hot Keys

Choose the defense matching the failure mode:

| Failure Mode | Symptom | Defense |
| :--- | :--- | :--- |
| **Cache Stampede** (Thundering Herd) | One expensive key expires and 500 concurrent requests hit the DB at once | **In-process singleflight** per key + **distributed mutex (`SET lock_key token NX PX 5000`)** or **probabilistic early expiration (XFetch)** |
| **Cache Penetration** | Bots or bugs query nonexistent IDs (`id=-1`), bypassing cache straight to DB | **Negative caching** (store a sentinel like `"__NULL__"` with a short 30–60s TTL) or an upstream **Bloom filter** |
| **Hot Key Overload** | One celebrity/config key saturates a single Redis shard's CPU/NIC | Add a short-TTL **in-process L1 cache** (e.g., 1–5s in memory) or **read-replica / sharded key copies** (`key#0..#7`) |

See [redis-eviction-and-lua-patterns.md](references/redis-eviction-and-lua-patterns.md) for safe Lua lock-release scripts, probabilistic early expiration (XFetch), and Redis eviction policy guidance.

### Step 3: Implement Safe Cache-Aside with Mutex + Jitter

When rebuilding an expensive key, coalesce concurrent rebuilds and always release the lock via a token-checked Lua script so a slow worker never deletes a newer worker's lock:

```python
import json
import random
import time
import uuid

NULL_SENTINEL = "__NULL__"

def get_user_profile(redis_client, db, user_id: str) -> dict | None:
    key = f"auth:v2:user:{user_id}"
    cached = redis_client.get(key)
    if cached is not None:
        return None if cached == NULL_SENTINEL else json.loads(cached)

    lock_key = f"lock:{key}"
    token = uuid.uuid4().hex
    if redis_client.set(lock_key, token, nx=True, px=5000):
        try:
            row = db.fetch_user(user_id)
            if row is None:
                redis_client.set(key, NULL_SENTINEL, ex=45)
                return None
            ttl = 300 + random.randint(0, 45)
            redis_client.set(key, json.dumps(row), ex=ttl)
            return row
        finally:
            # Atomic compare-and-delete (see reference)
            release_lock(redis_client, lock_key, token)

    # Another worker is rebuilding: brief jittered retry, then DB fallback if needed
    time.sleep(random.uniform(0.03, 0.08))
    retry = redis_client.get(key)
    if retry is not None:
        return None if retry == NULL_SENTINEL else json.loads(retry)
    return db.fetch_user(user_id)
```

### Step 4: Eliminate Blocking and Memory Hazards in Redis

- **Never run `KEYS *` in application code**: `KEYS` scans the entire keyspace synchronously and stalls every other client. Use `SCAN` with `COUNT` or track key sets explicitly if enumeration is required.
- **Use `UNLINK` instead of `DEL` for large keys**: Deleting a huge hash/set/list with `DEL` frees memory synchronously on the main thread; `UNLINK` reclaims memory asynchronously.
- **Set strict client timeouts and pool limits**: Configure `socket_connect_timeout` (e.g., 1s), `socket_timeout` (e.g., 200–500ms), and fail open to the DB (or circuit-break) rather than hanging API threads for 30s if Redis stalls.
- **Set `maxmemory` and `maxmemory-policy` explicitly**: For pure caches, use `allkeys-lru` or `allkeys-lfu` (never `noeviction`, which turns a full cache into write errors across the entire app). Keep durable queues/sessions on a *separate* Redis instance with `noeviction`.

### Step 5: Handle Invalidation Without Race Conditions

Deleting a cache key *after* committing a DB write still leaves a tiny window where a concurrent reader fetches stale data before the commit and writes it back after the delete. Mitigate this by:
1. Keeping TTLs bounded (minutes, not days) so stale values self-heal quickly.
2. Invalidating **after** the DB transaction commits (never before commit, or an uncommitted read repopulates stale state).
3. Using **monotonic version checks** or Redis hashes/Lua when strict ordering is critical.

## Verification Checklist

- [ ] **Eviction policy matches workload**: Pure cache Redis uses `allkeys-lru` or `allkeys-lfu` with `maxmemory` capped below host RAM (~75–80% to leave room for fork/CoW).
- [ ] **No blocking commands**: Zero occurrences of `KEYS`, `FLUSHALL`, `FLUSHDB`, or unbounded `LRANGE 0 -1` in app code.
- [ ] **Stampede & penetration tested**: Concurrent cold-cache load test hits the DB once (or bounded times) and nonexistent IDs hit negative cache.
- [ ] **Graceful cache-down degradation**: Simulating Redis timeout/refused connection degrades latency gracefully without unhandled 500s.
- [ ] **Bounded timeouts configured**: Both connect and read timeouts are explicitly set on Redis client pools.
