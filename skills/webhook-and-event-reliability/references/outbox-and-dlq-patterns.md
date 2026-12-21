# Transactional Outbox, Inbox Deduplication, and DLQ Patterns

Reference SQL schemas and worker patterns for PostgreSQL-backed reliable event delivery.

## 1. Idempotent Inbox Table (Consumer)

Record processed external event IDs atomically before or alongside work enqueueing:

```sql
CREATE TABLE webhook_inbox (
    provider        TEXT NOT NULL,
    event_id        TEXT NOT NULL,
    received_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    payload_hash    TEXT NOT NULL,
    PRIMARY KEY (provider, event_id)
);
```

Transaction pattern in application code:

```sql
BEGIN;
INSERT INTO webhook_inbox (provider, event_id, payload_hash)
VALUES ($1, $2, $3)
ON CONFLICT (provider, event_id) DO NOTHING
RETURNING event_id;
-- If 0 rows returned -> COMMIT and return 200 OK immediately (duplicate delivery).
-- Otherwise enqueue internal job in the same DB transaction and COMMIT.
COMMIT;
```

Periodically prune rows older than your webhook provider's maximum retry window + safety margin (e.g., 14–30 days) using batched deletes.

## 2. Transactional Outbox Schema & Relay Worker (Producer)

```sql
CREATE TABLE outbox_events (
    id              BIGSERIAL PRIMARY KEY,
    aggregate_type  TEXT NOT NULL,
    aggregate_id    TEXT NOT NULL,
    event_type      TEXT NOT NULL,
    payload         JSONB NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    attempt_count   INT NOT NULL DEFAULT 0,
    status          TEXT NOT NULL DEFAULT 'pending' -- pending | delivered | dead_letter
);

CREATE INDEX idx_outbox_pending
    ON outbox_events (next_attempt_at, id)
    WHERE status = 'pending';
```

### Safe Concurrent Polling with `SKIP LOCKED`

Multiple relay workers can poll safely without double-delivering by claiming batches inside short transactions:

```sql
WITH claimed AS (
    SELECT id
    FROM outbox_events
    WHERE status = 'pending'
      AND next_attempt_at <= now()
    ORDER BY next_attempt_at, id
    LIMIT 50
    FOR UPDATE SKIP LOCKED
)
SELECT o.*
FROM outbox_events o
JOIN claimed c ON c.id = o.id;
```

- **Keep transactions short or use a lease column**: If HTTP delivery takes up to 10 seconds, holding a DB row lock across the HTTP call ties up a DB connection. Instead, mark `status = 'in_flight'` with a `lease_expires_at = now() + interval '60 seconds'` and commit immediately; perform the HTTP call without holding a DB connection; then update `status = 'delivered'` (or increment `attempt_count` and set `next_attempt_at`) in a second short transaction. A reaper resets expired `in_flight` rows back to `pending`.

## 3. DLQ Triage & Safe Replay Checklist

1. **Group failures before replaying**: Query `SELECT event_type, last_status_code, count(*) FROM dead_letter_events GROUP BY 1, 2;` to avoid blindly replaying broken payloads.
2. **Fix the root cause first**: Ensure the consumer bug, schema change, or expired endpoint credential is fixed before requeuing.
3. **Throttle the replay**: Requeue in batches (e.g., 100 events/minute) with `next_attempt_at` staggered (`now() + random() * interval '5 minutes'`) so you do not DDoS your own downstream or a customer's webhook server.
4. **Verify idempotency on the target**: Confirm replayed events still carry their original `event_id` so consumers that already processed part of a batch safely deduplicate.
