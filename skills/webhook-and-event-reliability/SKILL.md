---
name: webhook-and-event-reliability
description: Build and debug reliable webhook endpoints, event consumers, and outbound event delivery pipelines. Use whenever implementing webhook signature verification (HMAC-SHA256), designing idempotent event handlers, preventing dual-write bugs with the transactional outbox pattern, handling duplicate or out-of-order events, configuring exponential backoff retries, or managing Dead Letter Queues (DLQs).
---

# Webhook and Event Reliability

Design webhook producers and event consumers that survive duplicate deliveries, out-of-order events, transient downstream outages, and database-to-broker dual-write failures.

## Core Principles

1. **Assume at-least-once, out-of-order delivery**: Network timeouts and retries mean any event can arrive twice or out of sequence (`order.shipped` before `order.paid`). Every consumer must be idempotent and resilient to stale events.
2. **Decouple acknowledgement from heavy processing**: A webhook receiver that runs billing, PDF generation, or slow third-party API calls inline before returning `200 OK` will time out, triggering retry storms from the sender.
3. **Never dual-write DB and queue without an outbox**: Calling `db.commit()` followed by `queue.publish()` fails silently if the process crashes or the broker blips between the two calls, leaving state permanently out of sync.

## Receiver (Consumer) Workflow

### Step 1: Verify Signatures Over the Exact Raw Body

Always verify HMAC signatures against the **unparsed raw request bytes**, not a re-serialized JSON object (whitespace or key ordering differences break signatures), and check the timestamp header to stop replay attacks.

```python
import hmac
import hashlib
import time

MAX_AGE_SECONDS = 300

def verify_webhook(raw_body: bytes, timestamp_header: str, sig_header: str, secret: bytes) -> bool:
    try:
        ts = int(timestamp_header)
    except ValueError:
        return False

    # Reject stale payloads to prevent replay attacks
    if abs(time.time() - ts) > MAX_AGE_SECONDS:
        return False

    signed_payload = f"{ts}.".encode("utf-8") + raw_body
    expected = hmac.new(secret, signed_payload, hashlib.sha256).hexdigest()

    # Constant-time comparison prevents timing side-channel leaks
    return hmac.compare_digest(expected, sig_header)
```

In web frameworks (Express, FastAPI, Django), ensure the middleware preserves `req.rawBody` before any JSON body parser consumes the stream.

### Step 2: Persist-and-Ack Fast with an Idempotent Inbox

Inside a single database transaction:
1. Insert `(provider, event_id)` into a `processed_events` (inbox) table with a `UNIQUE` constraint (or `ON CONFLICT DO NOTHING RETURNING id`).
2. Enqueue an internal background job (or insert into an internal work queue table) in the **same transaction**.
3. Return `200 OK` (or `202 Accepted`) immediately after the transaction commits.

If `ON CONFLICT DO NOTHING` inserts zero rows, the event was already accepted—return `200 OK` immediately without re-enqueuing work so the sender stops retrying.

### Step 3: Guard Against Out-of-Order State Transitions

Idempotency keys stop *duplicate* events, not *stale* events. Protect domain entities with either:
- **Monotonic event version / timestamp check**: Only apply state changes when `incoming.sequence_number > entity.last_event_sequence`.
- **Compare-and-swap state machine**: `UPDATE orders SET status = 'paid' WHERE id = $1 AND status = 'pending'` so late-arriving older events cannot regress a `refunded` or `shipped` order back to `pending`.

## Producer (Sender) Workflow

### Step 1: Use the Transactional Outbox Pattern

Write domain state changes and the outbound event row to an `outbox_events` table in the **same ACID database transaction**, then let a separate relay worker publish pending rows and mark them dispatched. See [outbox-and-dlq-patterns.md](references/outbox-and-dlq-patterns.md) for the full schema, `FOR UPDATE SKIP LOCKED` relay query, and DLQ replay procedure.

### Step 2: Retry with Exponential Backoff, Full Jitter, and Classification

Never retry all failed deliveries on a fixed interval or indefinitely—synchronized retries create thundering herds against recovering endpoints.

- **Classify responses before retrying**:
  - `2xx`: Success.
  - `408`, `429`, `5xx`, or network timeout: **Retryable**. Honor the `Retry-After` header on `429`/`503` if present.
  - `400`, `401`, `403`, `404`, `410`, `422`: **Terminal** (usually a misconfigured endpoint or bad payload)—route directly to the DLQ or disable after threshold, rather than burning worker slots.
- **Full jitter backoff formula**:

```python
import random

def compute_retry_delay_seconds(attempt: int, base: float = 2.0, cap: float = 3600.0) -> float:
    exp = min(cap, base * (2 ** attempt))
    return random.uniform(0.0, exp)
```

- **Bound response reads and redirects**: Enforce strict connect + read timeouts (e.g., 3s connect, 10s total), cap response body reads (e.g., 64 KB) so a malicious endpoint cannot OOM your worker, and disable automatic HTTP redirects (`allow_redirects=False`) to avoid SSRF and stripping signature headers.

### Step 3: Isolate Poison Pills with a Dead Letter Queue (DLQ)

Once an event exceeds max delivery attempts (e.g., 10 attempts over ~24 hours), move it to a DLQ with structured failure metadata (`last_status_code`, `last_error`, `attempt_count`, `failed_at`). Before replaying DLQ items back into the live queue, always inspect and fix the root cause (schema mismatch, expired secret, endpoint down) and rate-limit the replay batch.

## Verification Checklist

- [ ] **Raw body preserved**: Signature test fails if a single space is added to JSON payload, proving raw bytes are verified.
- [ ] **Duplicate delivery tested**: Sending the same `event_id` twice executes side effects exactly once and returns `2xx` both times.
- [ ] **Replay window enforced**: Payloads with timestamps older than the tolerance window (e.g., >5 min) are rejected with `401`/`400`.
- [ ] **Outbox atomicity**: Rolling back the domain transaction also rolls back the outbox event row.
- [ ] **SSRF & resource guards on outbound delivery**: Outbound webhook client blocks private IP ranges (RFC 1918 / `169.254.169.254`), disables redirects, and enforces timeouts.
