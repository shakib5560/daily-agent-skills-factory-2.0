# Redis Eviction Policies, Lua Scripts, and XFetch Reference

## 1. Choosing `maxmemory-policy`

| Policy | Best For | Pitfall |
| :--- | :--- | :--- |
| `allkeys-lru` | General-purpose cache where recent items stay hot | A large batch scan can evict hot items if `allkeys-lfu` wasn't used |
| `allkeys-lfu` | Skewed Zipfian workloads (few hot keys, long tail) | Newly inserted keys need time to build frequency (tune `lfu-decay-time`) |
| `volatile-ttl` / `volatile-lru` | Mixed cache with some permanent keys (no TTL) and some expiring keys | If all keys lack TTLs or non-TTL keys grow unbounded, Redis returns OOM errors |
| `noeviction` | Queues, locks, rate limiters, sessions (durable/stateful data) | **Never** share this instance with high-volume response caching |

## 2. Atomic Lock Release (Compare-and-Delete)

Never run plain `DEL lock_key` after acquiring a distributed mutex. If your worker pauses (GC, slow query) past the lock's `PX` TTL, another worker acquires the lock; blind `DEL` would delete the *new* worker's lock.

```lua
-- KEYS[1] = lock_key, ARGV[1] = unique owner token
if redis.call("GET", KEYS[1]) == ARGV[1] then
  return redis.call("DEL", KEYS[1])
else
  return 0
end
```

In Python (`redis-py`):

```python
RELEASE_LOCK_SCRIPT = """
if redis.call("GET", KEYS[1]) == ARGV[1] then
  return redis.call("DEL", KEYS[1])
else
  return 0
end
"""

def release_lock(redis_client, lock_key: str, token: str) -> None:
    redis_client.eval(RELEASE_LOCK_SCRIPT, 1, lock_key, token)
```

## 3. Probabilistic Early Expiration (XFetch)

When keys are expensive to recompute and you want to avoid lock contention entirely, store `(value, delta_seconds)` and probabilistically refresh *before* TTL expires as `expiry` approaches:

```python
import math
import random
import time

def should_refresh_early(ttl_remaining: float, compute_time_sec: float, beta: float = 1.0) -> bool:
    """Return True with increasing probability as ttl_remaining approaches 0."""
    if ttl_remaining <= 0:
        return True
    # XFetch condition: -delta * beta * ln(rand(0, 1]) >= ttl_remaining
    u = max(random.random(), 1e-12)
    return (-compute_time_sec * beta * math.log(u)) >= ttl_remaining
```

Store `payload = {"value": data, "delta": elapsed_sec}` and check `should_refresh_early(pipe_ttl, payload["delta"])`. One lucky reader refreshes the key in advance while all other readers continue receiving the still-valid cached value with zero blocking.

## 4. Safe Key Inspection in Production

Instead of `KEYS prefix:*`:

```bash
# Non-blocking cursor iteration (safe in production)
redis-cli --scan --pattern "auth:v2:user:*" --count 500
```

When measuring memory usage of suspiciously large keys without blocking the server:

```bash
redis-cli --bigkeys
# Or inspect a specific key's serialized size:
redis-cli MEMORY USAGE auth:v2:user:42 SAMPLES 5
```
