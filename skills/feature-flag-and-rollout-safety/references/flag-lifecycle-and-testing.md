# Feature Flag Lifecycle, Deterministic Bucketing, and Testing

## Deterministic Percentage Bucketing

Use a stable cryptographic or non-cryptographic hash over `f"{flag_key}:{subject_id}"` mapped to `0..9999` (basis points, allowing 0.01% increments):

```python
import hashlib


def bucket_basis_points(flag_key: str, subject_id: str) -> int:
    digest = hashlib.sha256(f"{flag_key}:{subject_id}".encode("utf-8")).digest()
    # First 4 bytes as unsigned 32-bit int -> uniform bucket in [0, 10000)
    value = int.from_bytes(digest[:4], "big")
    return value % 10000


def is_in_rollout(flag_key: str, subject_id: str, percentage: float) -> bool:
    if percentage <= 0:
        return False
    if percentage >= 100:
        return True
    threshold = int(round(percentage * 100))
    return bucket_basis_points(flag_key, subject_id) < threshold
```

Why this matters:
- Increasing `percentage` from `5` to `25` keeps all existing `5%` users enabled (monotonic expansion) because `bucket_basis_points` stays constant.
- Including `flag_key` in the hash decorrelates rollouts across independent features.

## Safe Multi-Step Flag Retirement

Deleting a flag in a single careless commit can break in-flight mobile apps, older backend pods during a rolling deploy, or cached frontend assets. Retire flags in order:

1. **Bake at 100%**: Keep the flag at 100% (or 0% if abandoned) long enough to confirm zero regressions.
2. **Collapse code to the winning path**: Delete the dead branch and replace the flag check in application code, keeping any backward-compatible DB readers until old jobs finish.
3. **Deploy code changes everywhere**: Confirm old app versions no longer query the flag key.
4. **Archive and delete the flag in the control plane**: Check zero evaluation impressions over 24–72 hours before deleting the flag record.

## Flag Hygiene & Stale-Flag Prevention

- **Centralize flag keys in one typed registry** (e.g., `flags.ts` or `flags.py`) instead of scattering raw string literals across the codebase. Searching references to the enum/constant makes cleanup mechanical.
- **Keep conditional nesting shallow**: Wrap feature behavior behind an interface or strategy factory rather than nesting `if (flagA) { if (flagB) ... }`.
- **Run a periodic stale-flag check**: Fail or warn in CI when a temporary `release` flag exceeds its expiry date (e.g., >30 days after reaching 100%).
