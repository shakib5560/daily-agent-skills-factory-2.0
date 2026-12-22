---
name: secrets-and-dependency-auditing
description: Scan repositories for leaked credentials, exposed .env files, unpinned dependencies, floating GitHub Actions, and supply-chain vulnerabilities, and execute safe secret-rotation and CVE triage workflows. Use whenever auditing a repo before release or open-sourcing, investigating a suspected leaked API key or token, hardening package lockfiles and CI action pins, or triaging dependency CVEs and Dependabot/npm/pip audit alerts.
---

# Secrets and Dependency Auditing

Find and remediate leaked credentials, unpinned supply-chain dependencies, and risky CI references without exposing raw secrets in logs or breaking builds with blind upgrades.

## Core Principles

1. **Rotate first, rewrite history second**: Once a real secret touches a shared remote, CI log, or PR comment, assume it is compromised even if you delete it in the next commit. Revoke and rotate the credential at the provider *before* cleaning git history.
2. **Never echo raw secrets into terminal output or chat**: Redact detected tokens immediately (`AKIA****MPLE`) so audit reports, tickets, and agent transcripts do not become secondary credential leaks.
3. **Pin transitive and CI execution paths, not just direct libraries**: Unpinned GitHub Actions tags (`@v4`), floating `"*"` / `"latest"` dependency versions, and missing lockfiles allow upstream account compromises to inject malicious code silently during CI builds.

## Workflow

### Step 1: Run the Repository Security Audit Script

Run the bundled scanner across the target repository to catch high-confidence secrets, exposed `.env` files, unpinned GitHub Actions, and floating dependency specs:

```bash
python3 scripts/audit_repo_security.py /path/to/repo
```

Use `--json` for structured triage or `--strict` to fail on `MEDIUM` findings as well as `HIGH`. The scanner automatically masks matched credential substrings.

### Step 2: Respond to a Leaked Secret

If the scan (or `gitleaks` / `trufflehog`) finds a real credential in files or git history:

1. **Confirm whether it is real or a test fixture**: Check provider prefix/format and context (e.g., `example.com`, `MOCK_KEY`, unit test fixture vs production config).
2. **Revoke and rotate immediately**: Issue a new credential in the provider console/API, update deployment secret managers (AWS Secrets Manager, Vault, GitHub Actions Secrets), and revoke the exposed key.
3. **Remove from working tree and `.gitignore`**: Move the value to environment/secret-manager injection, add `.env*` (keeping `!.env.example`) to `.gitignore`, and verify `.env.example` holds only empty or dummy placeholders.
4. **Purge git history when required**: If the repository is being open-sourced or internal policy mandates history cleanup, rewrite history with `git filter-repo` (never legacy `filter-branch`), force-push coordinated with collaborators, and expire old forks/caches.

### Step 3: Lock Down Dependencies and Lockfiles

Ensure builds resolve identical, checksum-verified artifacts everywhere:

- **Require committed lockfiles**: Every application repo needs `package-lock.json` / `pnpm-lock.yaml` / `yarn.lock` (Node), `uv.lock` / `poetry.lock` / hash-pinned `requirements.txt` (Python), `Cargo.lock` (Rust apps), or `go.sum` (Go).
- **Install from lockfiles strictly in CI**:
  - Node: `npm ci --ignore-scripts` (add `--ignore-scripts` during untrusted PR checks or audit `postinstall` hooks explicitly)
  - Python: `uv sync --frozen` or `pip install --require-hashes -r requirements.txt`
- **Eliminate floating specs**: Replace `"*"`, `"latest"`, or unpinned `git+https://...` branches with explicit versions or exact commit hashes.

### Step 4: Pin Third-Party GitHub Actions to Full Commit SHAs

Tags like `actions/checkout@v4` are mutable git references—an attacker who compromises a third-party action repository can move `@v4` to malicious code. Pin every third-party `uses:` step to a 40-character commit SHA with the version tag as a trailing comment for readability:

```yaml
# Vulnerable: mutable tag
- uses: third-party/setup-tool@v2

# Hardened: immutable 40-char commit SHA with human-readable version comment
- uses: third-party/setup-tool@3a9d7f2c1e8b4a0d5c6f7e8a9b0c1d2e3f4a5b6c # v2.4.1
```

### Step 5: Triage Dependency CVEs by Reachability

Do not blindly run `npm audit fix --force` or major-bump every transitive dependency, which often introduces breaking changes for unexploitable advisories:

1. **Check environment scope**: Is the vulnerable package in `devDependencies` / test-only tooling or shipped in the production runtime?
2. **Check reachability**: Does your code actually call the vulnerable function/parser (e.g., ReDoS in a CLI-only dev tool vs an untrusted public API endpoint)?
3. **Apply minimal targeted upgrades**: Bump the affected lockfile entry or direct parent first, run the full test suite, and document any deferred dev-only advisories with an expiration date.

## Verification Checklist

- [ ] **Security audit clean**: `python3 scripts/audit_repo_security.py` reports zero `HIGH` findings and all `MEDIUM` findings are resolved.
- [ ] **Secret rotation completed**: Any confirmed real credential found in files or history has been revoked at the provider, not merely deleted from disk.
- [ ] **`.gitignore` covers `.env` files**: `.env` and `.env.*` (except `.env.example`/`.env.template`) are ignored and absent from tracked files.
- [ ] **CI uses strict lockfile installs**: Workflows run `npm ci` / `uv sync --frozen` / `--require-hashes` and pin third-party Actions to 40-char commit SHAs.
- [ ] **Tests pass after CVE patches**: All upgraded dependencies pass unit/integration tests without `--force` major regressions.
