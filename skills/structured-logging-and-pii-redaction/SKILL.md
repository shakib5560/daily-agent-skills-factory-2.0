---
name: structured-logging-and-pii-redaction
description: Design production structured JSON logging schemas, request correlation, wide-event logging, PII and credential redaction pipelines, and log-cardinality cost controls. Use whenever setting up application loggers (Pino, structlog, slog, Zap), scrubbing secrets or personal data from logs, preventing GDPR/PCI log leaks, or reducing noisy high-volume log bills.
---

# Structured Logging & PII Redaction

Emit machine-parseable, correlated logs that speed up debugging while preventing credential leaks, regulatory violations, and log-ingestion bill spikes.

## Core Principles

1. **Log structured events, not prose**: Unstructured `console.log("User " + id + " failed")` breaks aggregation and resists automated redaction. Always emit single-line JSON with consistent field names and types.
2. **Redact at the emitter before logs leave the process**: Relying solely on downstream log-shipper regexes leaves raw tokens and PII in container stdout buffers and crash dumps. Treat the application serializer as the primary trust boundary.
3. **Prefer one wide canonical log line per request**: Emitting 12 fragmented `INFO` lines per HTTP call floods ingestion quotas and scatters context. Accumulate fields across the request lifecycle and emit one summary event at completion (plus targeted `WARN`/`ERROR` on anomalies).

## Workflow

### Step 1: Standardize the JSON Log Envelope

Adopt a uniform schema across services so log queries and alerting rules work identically everywhere. Keep top-level field types stable across events—never log `user: "123"` in one place and `user: { id: "123" }` in another, which breaks schema-indexed stores like Elasticsearch/OpenSearch.

Always attach correlation context from middleware (`request_id`, `trace_id`, `span_id`, `service`, `env`, `version`) so logs pivot straight into distributed traces. See [redaction-and-schema-spec.md](references/redaction-and-schema-spec.md) for the canonical JSON envelope and reserved field definitions.

### Step 2: Apply Defense-in-Depth Redaction

Never log raw request bodies, full HTTP headers, environment dumps, or exception locals by default. Combine three layers of protection:

1. **Allowlist DTOs / explicit fields**: Pick the exact safe attributes to log (`user_id`, `org_id`, `plan_tier`, `http_status`) instead of serializing entire `req` or `user` objects.
2. **Recursive key-path redaction in the logger**: Configure the logger's redact/processor pipeline to mask sensitive keys (`authorization`, `cookie`, `set-cookie`, `x-api-key`, `password`, `token`, `secret`, `ssn`, `credit_card`, `cvv`) at any nesting depth before serialization.
3. **Pattern scrubbing on unstructured strings & errors**: Third-party SDK exceptions frequently embed bearer tokens, signed URLs (`?X-Amz-Signature=...`), or database DSNs (`postgres://user:pass@host`) inside error messages. Run regex scrubbers over `error.message`, `error.stack`, and outbound URL query strings before logging.

Consult [redaction-and-schema-spec.md](references/redaction-and-schema-spec.md) for ready-to-use redaction configs in Node (`pino`), Python (`structlog`), and Go (`log/slog`).

### Step 3: Enforce Log-Level Discipline

| Level | When to Emit | Example |
| :--- | :--- | :--- |
| `ERROR` | Actionable failure affecting a user/job that requires investigation or alert correlation | Unhandled 500, DB pool exhaustion, payment webhook signature verification outage |
| `WARN` | Degraded behavior or client/upstream anomaly handled gracefully | Retry succeeded on attempt 2, cache unreachable (fell back to DB), approaching quota |
| `INFO` | Canonical request/job completion summary and lifecycle transitions | HTTP request completed (`method`, `route`, `status`, `duration_ms`), worker booted |
| `DEBUG` | High-volume diagnostic detail disabled by default in prod | SQL parameter shapes, cache hit/miss per key, feature-flag rule evaluation |

**Avoid `ERROR` on expected 4xx client mistakes**: Invalid passwords, expired JWTs, and validation 400/422 responses belong at `INFO` or `WARN`—logging them as `ERROR` triggers alert fatigue and hides real outages.

### Step 4: Control Volume and Label Cardinality

- **Separate indexed labels from JSON body fields**: In label-indexed backends (Grafana Loki, Datadog facets, CloudWatch), putting unbounded values like `user_id`, `request_id`, `ip`, or raw `url` (`/orders/8f92a...`) into *indexed stream labels* causes index explosion and query timeouts. Keep labels low-cardinality (`service`, `env`, `level`) and normalize URLs to route templates (`/orders/:id`).
- **Suppress or sample high-frequency noise**: Drop or sample `200 OK` `/healthz`, `/readyz`, and `/metrics` probe logs at 1–5%, while keeping 100% of non-2xx responses and slow requests (`duration_ms > slo_threshold`).
- **Truncate oversized payloads and stacks**: Cap logged string fields (e.g., 2–4 KB) and stack traces so a single malformed payload cannot exceed log-agent line limits (often 64–256 KB) and split a JSON line into unparseable fragments.

## Verification Checklist

- [ ] **Valid single-line NDJSON**: Every log line emitted to stdout parses cleanly as one JSON object with UTC ISO-8601 `timestamp`, `level`, `service`, and `trace_id`/`request_id`.
- [ ] **Redaction tested with adversarial fixtures**: Automated unit tests log synthetic payloads containing `Authorization: Bearer ...`, `Cookie`, `password`, signed S3 URLs, PostgreSQL DSNs, and card numbers, asserting none appear unmasked in captured stdout.
- [ ] **Error objects sanitized**: Simulated downstream HTTP/DB client failures do not leak credentials or raw PII inside `error.message` or serialized `error.config`.
- [ ] **No unbounded label cardinality**: Route paths are templated (`/users/:id`), and health checks do not flood production `INFO` volume.
