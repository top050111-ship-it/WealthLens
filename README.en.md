# WealthLens

**Original project:** [@top050111-ship-it](https://github.com/top050111-ship-it) · [Attribution and license](NOTICE.md) · [Provenance record](PROVENANCE.md)

[Invite-only feedback review and remaining operational conditions](docs/final-review-2026-12-22.md)

[한국어](README.md) · English

WealthLens helps people inspect their asset records and retirement assumptions together: what is available to spend, which income starts later, and when expenses can create a bridge-period shortfall. It provides general information, not personal financial or tax advice, investment recommendations, or a guarantee of benefits or returns.

There are no live brokerage/bank connections, financial-account credentials, scraping, order execution, product comparisons, or recommendations to buy, subscribe, cancel or sell. Import files and enter verified values yourself. All demonstration data is synthetic.

## Choose the right environment

| Environment | What to expect |
| --- | --- |
| Existing ChatGPT Sites / D1 | Owner-only retirement calculator and encrypted plan storage. It keeps its own address and data, separate from preview accounts. |
| Separate free Render / Neon preview | Private, synthetic-only feedback with a shared access password and an individually invited account. The operator shares the address and access details privately. Do not enter real financial data or upload files with personal information. This is neither public signup nor production, and the first load may be slow after inactivity. |
| Local FastAPI / PostgreSQL | Run the full invited-account workspace and forecast worker at one origin. See [local setup](#run-locally) and the [hosted runbook](docs/hosted.md). |

## Getting started as an invited user

1. If you are using the free preview, enter the shared preview password first. Choose **Use invitation code**, enter the one-time code and set your own account password. Returning users sign in with their account email and password. The preview password, invitation code, account password and retirement-plan passphrase are separate.
2. In **Ledger**, make a fictional account before adding assets, debts, deposit contracts or purpose buckets. Select **Save ledger** to write your changes to the server. Money fields display `2500000` as `2,500,000`. Check the currency and monthly/annual units on each label, and leave grouping commas out of CSV values.
3. Use the menu below, and expand **Quick guide** on a tab for examples and the next step, or open the retirement calculator or synthetic demo to explore separately from the ledger. Refreshing the demo discards only demo edits.

| Menu | What to do there |
| --- | --- |
| Ledger; transactions and cost basis; budget and cash flow | Record valuations with dates and currencies, transactions, and monthly budgets/actuals. Review CSV previews before applying them. |
| Dashboard and review; monthly snapshots | Review evidence and compare your ledger across month-end snapshots. |
| Retirement income; retirement spending; integrated simulation | Enter when income starts and when expenses fall due, then compare bridge periods and shortfall risks. |
| Multi-asset forecast; retirement calculator | The server worker runs multi-asset distributions; the separate retirement calculator runs in the browser. |
| Tax review | Explore the narrowly scoped rules below without changing the ledger or integrated forecasts. |
| Sharing and security history; account settings | Share read-only with selected existing invitees or revoke access, and manage sessions, passwords and sign-in email. |

### Invitations and sign-in email changes

An administrator designated by the operator re-enters their password to issue a code from Account settings. The app never sends email. The administrator verifies the intended invitee and delivers the code privately.

To change a sign-in email, the administrator sends a 30-minute one-time code **only to the new address**. The account holder stays signed in with the old address, saves drafts and submits the code and current password under **Account settings → Change sign-in email**. All previous sessions end; sign in again using the new address and same password. The account and data are unchanged; prior share grantors cannot see the new sign-in email. See the [administrator runbook](docs/hosted-invite-admin.md).

### Standalone Korean tax review

The opt-in official-source catalog covers ordinary ISA and ordinary eligible personal pension savings/IRP contributions for Korean residents on **evaluation dates December 3–31, 2026 and January 1–December 31, 2027**. The 2027 amounts are unchanged from 2026; the new productive-finance ISA and youth special rules are not covered because subordinate rules remain unconfirmed. This is the supported review window, not the enactment date of the laws. ISA inputs use institution-confirmed statutory net gains, not principal; pension credits are estimates before final tax-liability limits, not refunds. Special regimes (including the productive-finance ISA and youth rules), early closure, withdrawals, transfers and dates outside the supported window are not covered. Unsupported inputs report that a rule or confirmation is needed. Clear temporary tax inputs and results when finished; this does not alter saved data.

Depending on configuration, the tab uses the fictional 2024 tax example or the verified 2026 rules with fictional inputs. The UI distinguishes them. Neither example is applied to integrated projections. Do not use actual financial information in the preview. The preview warning remains visible across signed-in pages. See [covered rules and official sources](docs/tax-engine-ops.md#검증된-한국-규칙-세제-검토-탭).

## What is implemented

- Asset classes, legal/tax account wrappers, purpose buckets, debts, deposit contracts and versioned hypothesis journals.
- Household and retirement income sources, account payout constraints, housing-pension borrowing, employment income and bridge timelines.
- Essential/discretionary retirement expenses, spending curves, medical/care assumptions, housing, child support, lump sums and debt schedules.
- Seeded multi-asset and integrated retirement simulations, explicit assumptions, sensitivity/stress comparisons, shortfall/funding reports and rule provenance.
- Month-end snapshots, review thresholds, evidence and reports.
- Transaction opening balances, average costs, backdating warnings, explicit ledger application, strict CSV preview/deduplication and atomic transaction/ledger restoration. XIRR/TWR remain unavailable until their definitions and valuation inputs are verified.
- Manual monthly budgets/actuals, recurring schedules, cash-flow summaries and an explicit completed-month source for current essential expenses. Missing income never produces an inferred savings rate.
- Invited-recipient read-only snapshot/live shares with scopes, hidden amounts, expiry/revocation, one-time fragment links, stored token hashes and minimal audit events. Public signup and collaborative editing remain unavailable.
- `/demo`: a fixed-banner, memory-only synthetic tour of dashboard, asset inputs, buckets, journals, review and income/expense/forecast bridges. Reset and refresh discard demo edits. It never reads/writes real account APIs, cookies, vaults or browser storage.
- Korean by default, with an English language selector across core screens. Language changes preserve component state and form drafts. User-entered names, journal text, memos, original JSON and CSV schemas are not translated. Amount labels retain explicit KRW/USD units and dates use locale-aware display; timestamps identify their display timezone.

## Design and boundaries

Asset exposure, account restrictions and money purpose are separate dimensions. Net worth is not the same as liquid or retirement-spendable capital. Homes, restricted pensions and protected reserves are not silently spent. Internal transfers do not create income or net worth. Pension withdrawals are constrained by capital and are not counted again as general income.

Unknown values remain unknown. Missing cost basis is not zero; unverified legislation, tax rates, eligibility and life-table/history inputs use `needs_rule` or an explicit unavailable reason. Rule registries carry versions, years, sources and verification dates. Hypothetical presets are calculation assumptions, not recommended portfolios.

The full invited-account application runs on FastAPI and PostgreSQL at one origin. Passwords use Argon2id and revocable sessions. The older owner-only Sites Worker/D1 retirement application is a separate runtime. Publishing a frontend to Sites does **not** deploy the Python service, PostgreSQL or forecast worker. Without that backend, Sites supports the retirement application and isolated demo; server-backed ledger, transaction, budget and sharing features require a separately deployed backend. A Cloud development preview is not a production database.

**Storage:** server ledgers, transactions, budgets, history, snapshots, review settings, shared projections/recipient references, minimal audit events and forecast inputs/results are stored in plaintext PostgreSQL JSONB. Only the retirement-plan vault is encrypted in the browser with a separate passphrase. Lost passphrases cannot be recovered. Ledger encryption and the Sites authentication-header trust boundary remain decisions required before public signup. This implementation does not resolve those gates or open signup.

Shares are available only to explicitly selected existing invited accounts. Hidden shares omit amount fields and free-form names/memos before serialization. Tokens are returned once, held in URL fragments then memory, and stored only as hashes on the server. Audit events omit amounts, asset names, tokens and new UA/IP collection. Account deletion removes owned financial data, shares/recipient links and owned audit records; only an identifier-free deletion event type/time remains. Terms are a draft placeholder with no claimed legal effect. See [sharing threat model](docs/p7-sharing-threat-model.md) and [demo isolation](docs/p7-demo-isolation.md).

## Calculation limitations

The browser retirement calculator uses monthly lognormal returns. Arithmetic expectation, geometric median and quantile paths differ. Quantiles at successive dates need not represent one actual path. Lognormal assumptions can understate crash tails and volatility clustering; past data does not establish future risk.

The demo is a deterministic pretax illustration starting next complete year, not the production Monte Carlo engine. It separates pension/home capital, caps private-pension payouts and applies the stated survivor spending assumption after either spouse's death. It does not calculate statutory tax, health premiums, life-table survival probabilities or historical sampling. Real/nominal displays do not change recorded inputs.

CSV imports use strict decoding, previews, duplicates/row errors and pre-change backups. Applying a preview requires matching sources/revisions. Exports are often plaintext: store them safely. Recurring schedules are informational and do not silently create actual expenses.

## Run locally

Use Node.js 24, Python 3.12 and [uv](https://docs.astral.sh/uv/). Docker with Compose v2 is needed for the provided local PostgreSQL service.

For the standalone browser calculator and demo:

```sh
cd frontend
npm ci
npm run dev
```

Open `http://localhost:5173/` or `/demo`. To run the full invited-account application, first create `.env` from `.env.example`, set a local development database password, and start PostgreSQL:

```sh
cp -n .env.example .env
# Edit .env: use a development-only database password.
docker compose -f compose.dev.yaml up -d --wait db
npm --prefix frontend ci
npm --prefix frontend run build
```

Configure a same-origin API and local database using your own local test credentials. The following values are placeholders:

```sh
export WEALTHLENS_HOSTED_ORIGIN=http://127.0.0.1:8010
export WEALTHLENS_HOSTED_DATABASE_URL='postgresql://wealthlens_dev:LOCAL_TEST_PASSWORD@127.0.0.1:54320/wealthlens_dev'
cd backend
uv run --locked python -m app.hosted_cli migrate
uv run --locked python -m app.hosted_cli invite example@example.org
uv run --locked uvicorn app.main:app --host 127.0.0.1 --port 8010 --no-proxy-headers --no-access-log --limit-concurrency 16
```

Open `http://127.0.0.1:8010/` and activate the synthetic invite. Treat invite/recovery output like a password. In another shell, with the same hosted settings, run the calculation worker:

```sh
cd backend
uv run --locked python -m app.forecast_jobs
```

`/api/health` checks the process; `/api/ready` checks local DB connectivity; `/api/v1/ready` also checks hosted configuration/migrations. See [hosted setup](docs/hosted.md) for rule catalogs, recovery, quotas and maintenance commands. No operational manifests or scheduled purges are provisioned by these patches.

## Verify

Use synthetic data and a disposable PostgreSQL administrator DSN with database-creation permission. Never point integration tests at production.

```sh
npm --prefix tests/browser ci --ignore-scripts
(cd frontend && npm ci && npm test && npm run typecheck && npm run build)
(cd frontend && node scripts/demo-route.check.mjs)
# Set WEALTHLENS_TEST_DATABASE_URL to your disposable local PostgreSQL DSN.
(cd backend && WEALTHLENS_REQUIRE_INTEGRATION=1 uv run --locked python -m pytest)
(cd backend && uv run --locked ruff check app tests ../tests/run_hosted_e2e.py)
# Set CHROME_BIN if Chromium is not at the default Chrome path.
(cd tests/browser && node --test retirement.test.mjs guards.test.mjs)
(cd backend && uv run --locked python ../tests/run_hosted_e2e.py)
```

[GitHub Actions CI](https://github.com/top050111-ship-it/WealthLens/actions/runs/51064872275) passed on feature baseline `beef4f4`. This used synthetic data; it was neither production certification nor a live-service check.

CI checks frontend, PostgreSQL integration, browser flows, dependency audits and secret scanning. Locale tests check catalog completeness/placeholders, every demo core tab, explicit currencies/dates, and preservation of user text/credentials during switching. Original machine values remain unchanged so authorization and response validation are independent of language.

A Sites deployment needs that Site's existing `frontend/.openai/hosting.json`, D1 `DB` binding and preserved audience. `WEALTHLENS_SITES_DEPLOY=1 npm run build` fails if the manifest is missing. Normal local/FastAPI builds do not require Sites configuration. Never copy a Site's identity, database bindings or credentials into another project.

## Staged operational security experiments (off by default)

The staged hosted path provides opt-in PostgreSQL row-level isolation for direct ledger/history routes and AES-256-GCM encryption of ledger/history documents, with a separate encryption scope for income/spending plans and review settings. None activates automatically in a deployed database. The free feedback preview remains synthetic-only; system-wide RLS and encryption of separately stored financial derivatives are incomplete. This is not production approval. See [RLS pilot](docs/ledger-rls-pilot.md), [encryption cutover/rotation](docs/operations/ledger-encryption.md), [plans encryption](docs/operations/plans-encryption.md), [ASVS readiness](docs/operations/asvs-level-2-readiness.md) and [production release gates](docs/production-security-gates.md).

[Security reporting and response policy](SECURITY.md).

[Opt-in administrator authenticator step-up](docs/hosted-admin-mfa.md) protects privileged invitation and email-change issuance, not the complete sign-in flow.

[Encrypted synthetic backup and disposable restore drill](docs/SYNTHETIC_BACKUP_DRILL.md): a separate local test tool, not configured production backups or retention.
