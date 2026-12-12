# ADR-0005: Alerting

Status: Accepted (2026-12-12)

## Decision
Three layers, the first always on:
1. **Non-zero exit fails the workflow run.** GitHub emails the user who last
   changed the schedule. The maintainer confirmed email is sufficient.
2. Optional `ALERT_WEBHOOK_URL`: JSON POST `{"text": ...}` on failure.
3. Optional `HEALTHCHECK_URL`: healthchecks.io ping on success, `/fail` on
   failure. This is the only layer that catches "the workflow never ran"
   (schedule disabled, Actions outage). Recommended in the README.

Alert content is limited to outcome, fixed error category, counts, and run
URL (SPEC section 7).
