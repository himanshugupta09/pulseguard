---
name: incident-triage
description: Triage a PulseGuard contract-drift incident by inspecting the check history, reproducing the drift in a failing test, and verifying the fix through a probe.
---

# Triage a PulseGuard contract-drift incident

1. Read the repository and backend `AGENTS.md` files and the contract comparison and incident lifecycle sections in `docs/ARCHITECTURE.md`. Fetch the incident and its opening and latest failing runs through the authenticated API or test database. Record the expected and observed HTTP statuses, the outcome, and the differences by JSON Pointer. HTTP 200 can still carry a failing body.
2. Compare the stored descriptor with a sanitized representative response. Check required keys, nullability, numeric types, array items, and strict mode. Keep raw credentials and private headers out of fixtures and reports.
3. Add and run a focused failing pytest regression first. Feed representative upstream responses through `httpx.MockTransport`, including the drift and a recovered response. Assert the specific differences and the expected incident lifecycle where it applies.
4. Fix the producer or handler if the contract still describes the intended API. Change the descriptor only when the API change is intentional. Preserve existing validation and add an Alembic migration only if persistence changes require one.
5. Re-run the regression and backend checks. Verify through a local probe using the API check route with a mocked upstream or the in-process Chaos Lab. Confirm the repeated drift leaves the same incident open and a passing probe auto-resolves it. Report the observed status, differences, and resolution evidence.
