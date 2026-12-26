# Structured Log Schema & PII Redaction Reference

## 1. Canonical JSON Log Envelope

Use consistent snake_case keys and stable JSON types across all services:

```json
{
  "timestamp": "2026-12-26T08:15:42.318Z",
  "level": "info",
  "service": "billing-api",
  "env": "production",
  "version": "2.18.4",
  "event": "http.request.completed",
  "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736",
  "span_id": "00f067aa0ba902b7",
  "request_id": "req_01JFV9Y8K3N2",
  "tenant_id": "ten_9912",
  "http": {
    "method": "POST",
    "route": "/v1/invoices/:id/pay",
    "status_code": 200,
    "duration_ms": 48.2
  }
}
```

For errors, include a bounded `error` object (`type`, `code`, `message`, `stack` truncated to top N frames) rather than raw string concatenation.

## 2. Sensitive Keys & Regex Scrubbers

### Keys to Redact Recursively (Case-Insensitive)

- **Auth & Credentials**: `authorization`, `proxy-authorization`, `cookie`, `set-cookie`, `x-api-key`, `api_key`, `apikey`, `access_token`, `refresh_token`, `id_token`, `client_secret`, `password`, `passwd`, `pin`, `private_key`, `secret`, `token`, `session_id`
- **Financial & Regulated PII**: `card_number`, `pan`, `cvv`, `cvc`, `iban`, `routing_number`, `ssn`, `tax_id`, `national_id`, `dob`, `date_of_birth`, `passport_number`

### Regex Patterns for Unstructured Strings (`error.message`, URLs)

```regex
# Bearer / Basic auth headers leaked into error strings
(?i)(authorization\s*[:=]\s*(?:bearer|basic)\s+)[^\s"',]+

# Database or Redis DSN credentials: postgres://user:pass@host
([a-zA-Z][a-zA-Z0-9+.-]*://[^:/\s]+:)[^@\s]+(@)

# Sensitive query parameters (AWS SigV4, OAuth codes, API keys)
([?&](?:X-Amz-Signature|X-Amz-Security-Token|token|access_token|api_key|key|sig|code)=)[^&\s"']+

# JWTs (three base64url segments)
\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b
```

Replace matched secret portions with `"[REDACTED]"` while preserving keys and prefixes (`postgres://app:[REDACTED]@db:5432`) so debugging remains possible.

## 3. Language-Specific Logger Configurations

### Node.js / TypeScript (`pino`)

```typescript
import pino from 'pino';

export const logger = pino({
  level: process.env.LOG_LEVEL ?? 'info',
  timestamp: pino.stdTimeFunctions.isoTime,
  base: {
    service: process.env.SERVICE_NAME,
    env: process.env.NODE_ENV,
  },
  redact: {
    paths: [
      'req.headers.authorization',
      'req.headers.cookie',
      'req.headers["x-api-key"]',
      '*.password',
      '*.token',
      '*.access_token',
      '*.refresh_token',
      '*.secret',
      '*.ssn',
      '*.card_number',
    ],
    censor: '[REDACTED]',
  },
});
```

### Python (`structlog`)

```python
import re
import structlog

SENSITIVE_KEYS = {
    "authorization", "cookie", "set-cookie", "x-api-key",
    "password", "token", "access_token", "refresh_token",
    "secret", "api_key", "ssn", "card_number", "cvv",
}
DSN_RE = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://[^:/\s]+:)[^@\s]+(@)")

def scrub_value(value):
    if isinstance(value, dict):
        return {
            k: "[REDACTED]" if k.lower() in SENSITIVE_KEYS else scrub_value(v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [scrub_value(item) for item in value]
    if isinstance(value, str):
        return DSN_RE.sub(r"\1[REDACTED]\2", value)
    return value

def redact_processor(_logger, _method_name, event_dict):
    return scrub_value(event_dict)

structlog.configure(
    processors=[
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        redact_processor,
        structlog.processors.JSONRenderer(),
    ]
)
```

### Go (`log/slog`)

```go
logger := slog.New(slog.NewJSONHandler(os.Stdout, &slog.HandlerOptions{
    Level: slog.LevelInfo,
    ReplaceAttr: func(groups []string, a slog.Attr) slog.Attr {
        key := strings.ToLower(a.Key)
        switch key {
        case "password", "token", "secret", "authorization", "cookie", "api_key":
            return slog.String(a.Key, "[REDACTED]")
        }
        return a
    },
}))
```
