# Security policy

## Scope and supported use

WealthLens is a personal research/development project and an invitation-only synthetic-data feedback application. The hosted FastAPI/PostgreSQL path and the separate Sites/D1 retirement prototype have different access boundaries. Neither is certified for production handling of actual personal financial records. The public repository is not a public registration service. The current development branch is supported on a best-effort basis; older demo builds are not promised security updates.

For the latest controls and outstanding gates see [hosted setup](docs/hosted.md), [staged RLS](docs/ledger-rls-pilot.md), [ledger encryption](docs/operations/ledger-encryption.md) and [production security gates](docs/production-security-gates.md).

## Reporting a vulnerability

Please avoid testing a hosted instance or real accounts without the operator's express authorization. Reproduce in a disposable local copy with synthetic records. Do not access, alter, download or share someone else's records; do not send credentials, tokens, invite/recovery codes, personal data, or unredacted logs. Do not test availability or send high-volume traffic.

Use GitHub's private vulnerability reporting option in the repository's Security tab **if it is available**. If it is not enabled, ask the repository owner through an existing private channel for an appropriate confidential reporting method before providing sensitive details. Do not open a public issue containing exploit details or secrets. No particular response time, bounty, or safe-harbor commitment is promised.

A helpful private report includes: affected commit and component, scope and prerequisites, synthetic reproducible steps, expected versus observed behavior, potential impact, and proposed remediation (if known). Redact all private information.

## Response workflow

1. Confirm scope and reproduce on an isolated synthetic environment; preserve minimal redacted evidence securely.
2. Prioritize cross-account access, authentication bypass, exposed secrets, data disclosure and integrity loss. If an actual incident is suspected, restrict affected access, preserve evidence, rotate exposed credentials through approved mechanisms and assess impact; do not delete evidence.
3. Fix in a separate branch with a regression test, review the patch, and validate the actual relevant staging configuration before deploying. Avoid copying real data into tests or public PRs.
4. Reassess dependencies and authorization, notify affected users and applicable authorities when required after appropriate incident/legal review, and coordinate responsible disclosure. Do not treat scanner output or passing tests as proof of security.

Operational on-call, disclosure contacts, backup retention and incident obligations must be settled before a real-data launch.
