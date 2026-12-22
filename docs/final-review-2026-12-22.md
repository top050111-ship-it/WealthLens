# Invite-only feedback review · 2026-12-22 (KST)

This record covers the hosted FastAPI/PostgreSQL application and its independent disposable Render/Neon preview. The original owner-only Sites/D1 retirement app is a separate deployment; this review does not certify that gateway. The intended audience is family and close acquaintances testing with fictional data, not public signup or a financial-data production service.

## Verified changes

- Account credentials: password rotation/recovery invalidates old pending invitation/recovery and email-change proofs; account deletion clears them and the browser session cookie. Authenticated writes have a bounded receive deadline, in addition to body size and owner quotas.
- Share privacy: new grants record the recipient's address generation, not another email copy. Database migration 0015 advances the generation on email updates, including ordinary SQL updates; older/changed-address grants hide the email on management and export while retaining the UUID-bound access and revocation. Existing recipient data remains separate.
- Forecast arithmetic: account and pension-stream contribution apportionment uses integer largest remainders so cell amounts are nonnegative and sum exactly to the stated won amount.
- Tax review: clear temporary entries/results without saving or changing a ledger. This also removes the temporary-input guard that prevented account-email changes. Verified tax rules remain opt-in, standalone, and limited to the documented dates and cases.
- Input clarity: page-specific succinct Korean/English guides give prerequisites, synthetic examples, units, and save/preview steps. A persistent hosted preview notice warns against entering real financial or personal records. Monetary display grouping remains separate from stored numbers.
- Preview deployment: the common access form has a 3-second receive timeout and bounded body/header, signed cookie and downstream authorization remain independent. It adds privacy headers; WebSockets and API docs are disabled in this preview. See the preview-specific runbook.

## Validation and limits

The pre-review baseline passed 291 backend tests with disposable PostgreSQL (no skips), 179 frontend tests, TypeScript/build and real Chromium hosted and retirement checks. New regression cases exercise stale credentials, account deletion, sharing privacy after email change, the exact contribution split, and tax draft clearing. The merged revision must pass all CI jobs (backend, frontend, hosted browser and secret checks); the final deployment should be checked against the intended commit with synthetic values only.

Registry-backed dependency checks on the review baseline found no known vulnerabilities in the complete npm dependency graph or 24 locked Python runtime packages at review time. Bandit scanned 14,330 Python lines and reported 15 medium candidates: 14 fixed/allowlisted SQL string fragments with bound parameters, and the expected container listening address. These were manually inspected; no SQL injection was confirmed from those candidates. This is not proof that all possible vulnerabilities are absent.

The preview database uses a dedicated schema with no PUBLIC usage/create grants; isolation of users' rows is enforced by the application, not PostgreSQL row-level security. Financial ledger, forecasts and other records are plaintext JSONB at the database layer (the retirement-plan vault has separate browser encryption). A database/app credential compromise could therefore expose records. The shared gate is not per-recipient revocable; change it if exposed. Do not pass administrator credentials to testers. Providers' backup, uptime, rate limits and incident response are not a production assurance. The app does not detect all real personal data: use fictitious records and do not upload actual personal or financial files.

Before any actual-data or public launch, decide and validate layered data encryption, a separate least-privilege migration/runtime database role and row-level controls, verified identity/email delivery, operational backups/restores and monitoring, privacy terms and independent deployment review. Do not confuse a passing local or preview test with production authorization.
