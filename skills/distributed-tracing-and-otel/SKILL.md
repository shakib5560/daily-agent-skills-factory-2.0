---
name: distributed-tracing-and-otel
description: Instrument services with OpenTelemetry, configure distributed trace context propagation, control span cardinality, correlate logs with traces, and design head or tail sampling pipelines. Use whenever adding OpenTelemetry SDKs or Collector configs, debugging broken or disconnected traces across HTTP/gRPC/queues, fixing high-cardinality span or metric explosions, correlating structured logs with trace IDs, or tuning trace sampling and PII redaction.
---

# Distributed Tracing and OpenTelemetry

Produce connected, low-overhead distributed traces across services and async queues without blowing up telemetry bills or leaking sensitive data.

## Core Principles

1. **Preserve context across every boundary**: A distributed trace breaks the moment a service spawns a background thread, publishes to a queue, or makes an outbound HTTP call without injecting/extracting W3C `traceparent` headers.
2. **Keep span names and metric labels bounded in cardinality**: Tracing backends index span names and attribute keys. Putting user IDs, UUIDs, order IDs, or raw SQL literals inside a span name turns every request into a unique time series and degrades collector/backend storage.
3. **Never put secrets or PII in `baggage` or span attributes**: W3C `baggage` is forwarded downstream in cleartext HTTP headers to external services, and span attributes are persisted in observability backends. Treat both as public internal telemetry unless explicitly scrubbed.

## Workflow

### Step 1: Configure SDK Resource Identity and Safe Exporters

Every service must emit consistent OpenTelemetry `Resource` attributes so traces, metrics, and logs join cleanly in your observability backend:

- Set `service.name`, `service.version` (git SHA or release tag), and `deployment.environment.name` (e.g., `production`, `staging`).
- Export via **OTLP over gRPC or HTTP** (`OTEL_EXPORTER_OTLP_ENDPOINT`) to a local/sidecar or cluster **OpenTelemetry Collector** rather than directly from application pods to a SaaS vendor. Using a collector decouples app code from vendor credentials, centralizes batching/retries, and enables tail sampling and PII scrubbing.
- Flush spans on graceful shutdown (`tracer_provider.shutdown()` / `force_flush()`) so short-lived jobs, serverless functions, and terminating pods do not drop their final spans.

### Step 2: Name Spans and Attributes Correctly

Follow OpenTelemetry Semantic Conventions so dashboards and service maps work automatically across languages:

- **Span names must represent operations, not instances**:
  - Good: `GET /v1/orders/{order_id}`, `POST /v1/checkout`, `orders.process`
  - Bad: `GET /v1/orders/ord_98f2a1`, `query SELECT * FROM users WHERE id = 42`
- **Put dynamic identifiers in attributes, not span names**: Attach `order.id`, `tenant.id`, or `rpc.method` as span attributes (never as Prometheus metric labels).
- **Record errors with both status and exception events**: Simply logging an error does not mark a span as failed in service health graphs. Explicitly record the exception and set `StatusCode.ERROR`:

```python
from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode

tracer = trace.get_tracer(__name__)

def charge_payment(order_id: str, amount_cents: int) -> None:
    with tracer.start_as_current_span("payments.charge") as span:
        span.set_attribute("order.id", order_id)
        span.set_attribute("payment.amount_cents", amount_cents)
        try:
            gateway.charge(order_id, amount_cents)
        except Exception as exc:
            span.record_exception(exc)
            span.set_status(Status(StatusCode.ERROR, str(exc)))
            raise
```

### Step 3: Propagate Context Across Async Queues and Threads

Auto-instrumentation usually handles synchronous HTTP/gRPC client libraries, but **async queues, worker pools, and cron jobs** commonly lose parent context:

- **Producers (SQS, Kafka, RabbitMQ, Redis Streams, Outbox)**: Call `propagate.inject(carrier)` into message headers/attributes before publishing. If using a transactional outbox table, persist a `trace_context` JSON/text column with the injected `traceparent` so the relay worker restores the original parent span.
- **Consumers**: Call `ctx = propagate.extract(carrier)` and start the consumer span with `context=ctx` (or attach `trace.Link` for batch consumers that process 50 messages from different upstream producers in one batch—linking avoids falsely attributing a 50-message batch to a single upstream trace).
- **In-process thread pools / asyncio tasks**: Explicitly copy/attach the active `context` when spawning background threads (`concurrent.futures`), otherwise child work creates orphan root traces.

See [otel-sampling-and-propagation.md](references/otel-sampling-and-propagation.md) for concrete Python inject/extract examples, batch `Link` patterns, and an OTel Collector tail-sampling configuration.

### Step 4: Correlate Structured Logs with Active Traces

Logs without trace IDs force engineers to guess which log lines belong to a slow request. Inject `trace_id` and `span_id` (formatted as 32-char and 16-char lowercase hex strings) into every structured JSON log record whenever a span is active:

```python
import logging
from opentelemetry import trace

class TraceContextFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        span_ctx = trace.get_current_span().get_span_context()
        if span_ctx.is_valid:
            record.trace_id = format(span_ctx.trace_id, "032x")
            record.span_id = format(span_ctx.span_id, "016x")
        else:
            record.trace_id = None
            record.span_id = None
        return True
```

Use `trace_id` and `span_id` consistently across services so clicking a trace jumps straight to all related error logs (and vice versa).

### Step 5: Choose the Right Sampling Strategy

Capturing 100% of traces at high RPS is expensive and rarely necessary, while naive 1% head-based sampling drops 99% of your failures:

- **Low/moderate traffic (<100 RPS) or staging**: Keep `parentbased_always_on` (100%) so every edge case is inspectable.
- **High traffic production**: Use **Collector tail-based sampling** (`tail_sampling` processor) to keep:
  - **100%** of traces containing an `ERROR` status,
  - **100%** of traces exceeding a latency threshold (e.g., `> 1000ms`),
  - **1–5%** of healthy baseline traffic for normal latency distribution comparison.
- **Single-collector routing rule for tail sampling**: All spans sharing a `trace_id` must land on the *same* Collector instance to be evaluated together. Deploy a two-tier collector topology using the `loadbalancing` exporter hashed by `traceID` ahead of the tail-sampling tier.

## Verification Checklist

- [ ] **End-to-end trace continuity**: Trigger one request that hits API -> DB -> async queue -> worker and verify all spans share one `trace_id` without orphan root traces.
- [ ] **Bounded span names**: Inspect recent distinct span names; confirm zero raw IDs, timestamps, or query parameters appear in span names.
- [ ] **Errors surface as failed spans**: Trigger a controlled exception and confirm the span status is `ERROR` and includes `exception.stacktrace` without raw secrets or tokens in attributes.
- [ ] **Log-trace correlation verified**: Confirm JSON logs emitted inside a request handler include valid 32-hex `trace_id` and 16-hex `span_id` fields.
- [ ] **Clean shutdown flush**: Send `SIGTERM` to a running worker/API after emitting a test span and verify the span still reaches the Collector.
