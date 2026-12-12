# Security

## Reporting a vulnerability

Please use GitHub's private vulnerability reporting ("Report a vulnerability"
under the Security tab). Do not open a public issue for security problems.

## Design

The threat model is in [SPEC.md section 8](SPEC.md#8-threat-model). Summary:
account passwords are never stored; Wyze and Garmin tokens are encrypted with
AES-256-GCM before they reach the database; the database role can touch only
its own schema; workflow logs contain no secrets or health values; there are
no third-party GitHub Actions and all Python dependencies are hash-pinned.

## Audit log

Security audits are performed by Devin at two checkpoints (after the first
end-to-end sync, and before release). Each finding is either fixed or accepted
in writing by the maintainer and listed here.

| ID | Date | Finding | Resolution |
|----|------|---------|------------|
| AR-1 | 2026-12-12 | Depends on unofficial Wyze and Garmin APIs | Pending maintainer acceptance |
| AR-2 | 2026-12-12 | GitHub account compromise exposes key and DB credential | Pending maintainer acceptance |
| AR-3 | 2026-12-12 | GitHub cron timing is best effort | Pending maintainer acceptance |
