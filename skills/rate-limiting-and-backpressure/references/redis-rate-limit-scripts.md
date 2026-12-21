# Atomic Redis Rate Limiting Lua Scripts

Use Redis Lua scripts (`EVAL` / `EVALSHA`) so read, refill/window calculation, limit check, and expiration happen atomically in a single Redis round trip.

## 1. Token Bucket (Allows Controlled Bursts)

- `KEYS[1]`: bucket key, e.g., `rl:tb:tenant_123:/v1/orders`
- `ARGV[1]`: capacity (max burst tokens, e.g., `20`)
- `ARGV[2]`: refill rate (tokens per second, e.g., `5`)
- `ARGV[3]`: requested tokens (usually `1`)

Returns `{allowed (1|0), remaining_tokens, retry_after_ms}`:

```lua
local key = KEYS[1]
local capacity = tonumber(ARGV[1])
local refill_per_ms = tonumber(ARGV[2]) / 1000.0
local requested = tonumber(ARGV[3])

local t = redis.call("TIME")
local now_ms = (tonumber(t[1]) * 1000) + math.floor(tonumber(t[2]) / 1000)

local data = redis.call("HMGET", key, "tokens", "last_ms")
local tokens = tonumber(data[1])
local last_ms = tonumber(data[2])

if tokens == nil then
  tokens = capacity
  last_ms = now_ms
else
  local elapsed = math.max(0, now_ms - last_ms)
  tokens = math.min(capacity, tokens + (elapsed * refill_per_ms))
  last_ms = now_ms
end

local allowed = 0
local retry_after_ms = 0

if tokens >= requested then
  tokens = tokens - requested
  allowed = 1
else
  local deficit = requested - tokens
  retry_after_ms = math.ceil(deficit / refill_per_ms)
end

local ttl_ms = math.ceil((capacity / refill_per_ms) * 2)
redis.call("HSET", key, "tokens", tokens, "last_ms", last_ms)
redis.call("PEXPIRE", key, math.max(1000, ttl_ms))

return {allowed, math.floor(tokens), retry_after_ms}
```

Note: Using Redis server `TIME` inside the script prevents clock skew across app servers from corrupting token refill calculations.

## 2. Sliding Window Counter (Memory-Efficient Strict Window)

Approximates a true sliding window using two adjacent fixed-window buckets (previous + current) weighted by elapsed overlap—using just two integer keys per identity instead of storing every request timestamp in a sorted set.

- `KEYS[1]`: current window key (`rl:sw:<id>:<current_window_epoch>`)
- `KEYS[2]`: previous window key (`rl:sw:<id>:<previous_window_epoch>`)
- `ARGV[1]`: max requests per window (e.g., `100`)
- `ARGV[2]`: window duration in seconds (e.g., `60`)
- `ARGV[3]`: fraction of current window elapsed in `[0, 1)` (e.g., `0.25`)

Returns `{allowed (1|0), remaining, reset_seconds}`:

```lua
local curr_key = KEYS[1]
local prev_key = KEYS[2]
local limit = tonumber(ARGV[1])
local window_sec = tonumber(ARGV[2])
local elapsed_ratio = tonumber(ARGV[3])

local curr_count = tonumber(redis.call("GET", curr_key) or "0")
local prev_count = tonumber(redis.call("GET", prev_key) or "0")

local weighted = (prev_count * (1.0 - elapsed_ratio)) + curr_count
local reset_sec = math.ceil(window_sec * (1.0 - elapsed_ratio))

if weighted + 1 > limit then
  return {0, 0, math.max(1, reset_sec)}
end

local new_curr = redis.call("INCR", curr_key)
if new_curr == 1 then
  redis.call("EXPIRE", curr_key, window_sec * 2)
end

local remaining = math.max(0, math.floor(limit - (weighted + 1)))
return {1, remaining, math.max(1, reset_sec)}
```

## 3. Mapping Lua Return Values to HTTP Headers

When `allowed == 0`:
- Return HTTP `429`.
- Set `Retry-After` to `math.ceil(retry_after_ms / 1000)` (at least `1`).
- Set `RateLimit-Remaining: 0` and `RateLimit-Limit: <limit>`.
