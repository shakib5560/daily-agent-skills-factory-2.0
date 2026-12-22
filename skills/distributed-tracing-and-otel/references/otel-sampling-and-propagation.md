# OpenTelemetry Propagation and Tail Sampling Reference

Concrete patterns for async queue propagation, batch trace links, and OpenTelemetry Collector tail-based sampling.

## 1. Injecting and Extracting Context Across Async Queues

Always pass a flat `dict[str, str]` carrier into your queue message headers/metadata.

### Producer (Inject)

```python
from opentelemetry import propagate, trace

tracer = trace.get_tracer(__name__)

def publish_event(queue_client, topic: str, payload: dict) -> None:
    with tracer.start_as_current_span(f"{topic} publish", kind=trace.SpanKind.PRODUCER) as span:
        span.set_attribute("messaging.system", "kafka")
        span.set_attribute("messaging.destination.name", topic)

        headers: dict[str, str] = {}
        propagate.inject(headers)  # Writes 'traceparent' (and 'tracestate' if present)
        queue_client.publish(topic=topic, payload=payload, headers=headers)
```

### Single-Message Consumer (Extract as Parent)

```python
from opentelemetry import propagate, trace

tracer = trace.get_tracer(__name__)

def handle_message(topic: str, payload: dict, headers: dict[str, str]) -> None:
    parent_ctx = propagate.extract(headers)
    with tracer.start_as_current_span(
        f"{topic} process",
        context=parent_ctx,
        kind=trace.SpanKind.CONSUMER,
    ) as span:
        span.set_attribute("messaging.system", "kafka")
        span.set_attribute("messaging.destination.name", topic)
        process_payload(payload)
```

### Batch Consumer (Use Span Links Instead of Single Parent)

When a consumer pulls N messages from different producers in a single batch, setting `context=parent_ctx` from message #1 misattributes all N items to trace #1. Instead, start a new root span for the batch and attach `trace.Link` for each message:

```python
from opentelemetry import propagate, trace

tracer = trace.get_tracer(__name__)

def handle_batch(topic: str, messages: list[dict]) -> None:
    links = []
    for msg in messages:
        extracted = propagate.extract(msg.get("headers", {}))
        span_ctx = trace.get_current_span(extracted).get_span_context()
        if span_ctx.is_valid:
            links.append(trace.Link(span_ctx))

    with tracer.start_as_current_span(
        f"{topic} process_batch",
        kind=trace.SpanKind.CONSUMER,
        links=links,
    ) as span:
        span.set_attribute("messaging.batch.message_count", len(messages))
        process_batch(messages)
```

## 2. OpenTelemetry Collector Tail-Based Sampling + PII Redaction

Use the `attributes` / `redaction` processors before export, and `tail_sampling` in a traceID-sharded collector tier:

```yaml
receivers:
  otlp:
    protocols:
      grpc:
        endpoint: 0.0.0.0:4317
      http:
        endpoint: 0.0.0.0:4318

processors:
  memory_limiter:
    check_interval: 1s
    limit_mib: 1536
    spike_limit_mib: 384

  # Strip or mask accidental credentials/PII before traces leave the cluster
  attributes/scrub:
    actions:
      - key: http.request.header.authorization
        action: delete
      - key: http.request.header.cookie
        action: delete
      - key: db.statement
        pattern: "(?i)(password|token|secret)\\s*=\\s*'[^']*'"
        action: hash

  tail_sampling:
    decision_wait: 10s
    num_traces: 100000
    expected_new_traces_per_sec: 2000
    policies:
      - name: errors-always
        type: status_code
        status_code: { status_codes: [ERROR] }
      - name: slow-traces
        type: latency
        latency: { threshold_ms: 1000 }
      - name: baseline-sample
        type: probabilistic
        probabilistic: { sampling_percentage: 5 }

  batch:
    send_batch_size: 1024
    timeout: 2s

exporters:
  otlp:
    endpoint: tempo.monitoring.svc.cluster.local:4317
    tls:
      insecure: false

service:
  pipelines:
    traces:
      receivers: [otlp]
      processors: [memory_limiter, attributes/scrub, tail_sampling, batch]
      exporters: [otlp]
```

**Important**: Because `tail_sampling` buffers spans in memory for `decision_wait` (10s), size `memory_limiter` conservatively and run an upstream stateless collector tier using `loadbalancing` exporter (`routing_key: traceID`) if you scale beyond one collector replica.
