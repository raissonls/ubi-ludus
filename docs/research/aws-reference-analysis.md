# AWS reference analysis: what to reuse, adapt, drop and create

- **Date:** 2026-12-20
- **Related:** #130 (AWS-02), [ADR-005](../adr/ADR-005-optional-back-end-on-aws.md), milestone M7

The reference is a private project with a serverless back end on AWS and a shop front end. This page records **ideas**, in our own words. It contains none of its code or text, and it does not name it. Nothing from it is copied: whatever we build is written from scratch.

**Read it with ADR-005 in mind.** The ADR recommends not adding a back end now. This analysis applies if the owner goes ahead.

**What was read** (read-only): the infrastructure documents; the Terraform modules for the HTTP API, functions and tables; the budget and firewall files; the plan workflow and the step names of the deploy workflow; the HTTP entry layer, one function with its factory and the base repository; and the file list. It was not a review of the whole project, and its front-end code and environment settings were not read. So "not there" below means "not seen".

## Our own limits

| Limit | What it rules out or requires |
|---|---|
| 100 KB gzip of script | No SDK in the browser; the API client is a few lines of `fetch` |
| Strict content security policy | No inline script or style; `connect-src` widens by one origin and no more |
| No binary assets in tests | Fixtures are text, written by hand |
| English only | Code, documents, commits and API messages; the site shows Portuguese, chosen from an error code |
| The repository and its Actions logs are public | No visitor data in a workflow, a log, a test or a fixture; no account identifier in a committed file |
| Python 3.12, vanilla ES modules | No new language for the back end; the framework question is AWS-09 |
| R$ 0 target ([ADR-005](../adr/ADR-005-optional-back-end-on-aws.md)) | Only the services listed there |

## 1. Reuse as an idea

Each of these is rewritten for Ubi Ludus in the issue named.

| Area | The idea | How it is rewritten here | Issue |
|---|---|---|---|
| Terraform layout | Small modules with one concern each (function, table, HTTP API); a separate one-time bootstrap for the state bucket; one backend and one variables file per environment | `infra/modules/`, `infra/envs/dev` and `prod`, pinned versions, lock file | #132 |
| Terraform layout | The plan fails early when it would run against the wrong AWS account, or when a function package is missing | Preconditions, with the account id coming from a GitHub environment variable | #132 |
| Function layout | Domain, application, infrastructure and entry points kept apart; each handler only wires a request to a use case | `backend/` with the four layers and a test that fails on a wrong import | #134 |
| Function layout | The use case is built once per warm function | A cached factory per use case | #134 |
| Data access | One repository per aggregate over a thin shared base; use cases see an interface | Repositories behind interfaces, with in-memory fakes | #135 |
| Error and response format | One envelope for success and failure, with a stable error code; one place turns domain errors into HTTP status | Our own, smaller envelope, and a table from error type to status | #134 |
| Logging | One JSON line per request with a request id and duration; log groups declared in Terraform with a short retention | Same fields, 14 days | #134 |
| Cost controls | Throttling on the API by default, with stricter limits per route | Low limits from the first deploy | #134 |
| Deploy | Short-lived credentials from GitHub to AWS; a plan on every pull request that touches infrastructure; the apply uses the saved plan and the same tool version | Workflows of our own, actions pinned to commit SHAs | #133 |
| Deploy | A script reads the plan and stops it when something important would be destroyed or replaced, unless approved on purpose | A short script over the plan's JSON, with tests | #133 |
| Deploy | Smoke checks after the deploy | `/health` and one real read | #139 |
| Cost controls | A monthly budget that warns on actual and on forecast spend, created by Terraform; an upper bound on the number of alarms | Ceiling and alerts of ADR-005; at most 10 alarms | #140 |
| Logging, cost | Alarms for errors, throttling and 5xx, sent by e-mail | Same, in Terraform | #140 |
| Data access, errors | A record of what was already sent, so a retry does not send it twice | Keyed by subscription, match and kind of notice, expiring by itself | #141 |

## 2. Adapt

| Area | The reference | Ubi Ludus instead | Why |
|---|---|---|---|
| Terraform layout | One root configuration with a catalog of many functions and per-function overrides | A short map of three or four functions; no catalog file | Size |
| Data access | On-demand tables | Provisioned capacity, small, inside the always-free allowance | On-demand has no free allowance |
| Data access | Critical resources cannot be destroyed, everywhere | Deletion protection on in `prod`, off in `dev` | `dev` must be destroyable (AWS-04) |
| Data access | Tests use fakes and an in-process mock of AWS | Fakes, plus the real adapter against a local DynamoDB container | AWS-07 asks for it |
| Error and response format | A large handler with one branch per error type | A lookup table; only our own validation messages reach the caller, never the text of an unexpected exception | Less to maintain, nothing leaks |
| Logging | Successful requests are logged only when switched on; a correlation id may come from the caller | Keep the switch; accept a caller's id only if it is short and well formed; the privacy rules of ADR-005 apply to every line | Privacy rules |
| CORS | Configured for its own clients | The site's origin only, `localhost` in `dev`, configured in one place (the API), not also in the functions | AWS-06 and AWS-08 |
| Deploy | One large production workflow that also prepares data | Two small workflows (plan, apply); `dev` automatic, `prod` after approval; the plan on a pull request gets a read-only role that cannot apply | AWS-05 |
| Deploy | The pipeline creates the state bucket if it is missing | Bootstrap run once by hand, documented | A pipeline that creates its own state can hide a mistake |
| Rollback | A frontend release archive and plan guards | Functions: move a version alias back. Infrastructure: revert and apply. Frontend: Pages as today | AWS-11 |
| Cost controls | A concurrency cap on chosen functions | Use it only if the account allows it; new accounts may not | ADR-005 |
| Tests | Many tests that enforce project policies | The few that guard our promises: layer imports, CSP, "works without the API", no personal data in logs | Effort |

Repository practices (issue and pull request templates, code owners, automatic dependency updates) were covered by the M6 review (#123 to #128).

## 3. Drop

| What | Reason |
|---|---|
| Orders, checkout, payments, stock, products, customers, loyalty, reservations, the game, the admin area | Another domain |
| Accounts, passwords, password recovery, sessions, admin users (the whole of authentication) | Ubi Ludus has no accounts (ground rule 4) |
| The React/Next front end and its tooling | The site works; the question is AWS-09 |
| S3 and CloudFront hosting, custom domain, certificates, DNS | GitHub Pages stays unless AWS-10 says otherwise; Route 53 has a monthly fee |
| Notification fan-out through a topic with dead-letter queues | One sender and a few notices a day do not need it |
| E-mail sent from functions | The owner's e-mail already works through Brevo from GitHub Actions |
| Image storage and image processing | No crests or photos (PRD) |
| Web application firewall | It costs money and AWS WAF does not attach to HTTP APIs; throttling is the brake |
| Seed, reset, migration and data repair scripts | No data to migrate |
| Client-side tracking and error telemetry | No analytics, no third-party trackers |

## 4. Create

What Ubi Ludus needs and the reference does not give.

| Area | What | Issue |
|---|---|---|
| Link to the pipeline | The back end learns about matches by reading the published `matches.json` and `status.json` over HTTPS. It does not replace the pipeline and writes nothing back | #134, #141 |
| Sender | A scheduled function compares the matches with what each subscription follows and sends web push. It runs **inside AWS**, not in GitHub Actions, so subscription data never reaches a public log | #141 |
| Web push | A signing key pair (private half in Parameter Store), a service worker on the site, permission screens in Portuguese. Whether iPhones need the site installed first, and what the CSP needs for the worker, are to be checked in the spike | #136, #141, #137 |
| Authentication | None. A subscription's address is known only to the browser that created it, and that is what allows changing or deleting it. The API never lists subscriptions | #134, #135 |
| Privacy | Expiry of unused subscriptions, deletion on "reset my data", updated notice | #135, #141 |
| Site without the API | A timeout, one retry for reads, a switch in a configuration file, and the browser tests run with the API unreachable | #136 |
| Rollback | Version aliases for functions, automatic return in `prod` when the smoke check fails, a rehearsal | #139 |
| Security | A threat note for an API with no accounts: flooding, junk input, guessed identifiers, and a subscription address that points somewhere else (accept only the known push services) | #140 |

### What this changes in later issues

- **AWS-04 (#132):** protect tables with deletion protection per environment rather than a rule that also blocks destroying `dev`.
- **AWS-06 (#134):** reserved concurrency may not be available on a new account; API throttling is the brake that can be relied on.
- **AWS-07 (#135):** start provisioned, not on-demand.
- **AWS-12 (#140):** AWS budgets warn but do not stop spending, so "switch the API off" needs a written, rehearsed step.

## To ask the owner of the reference before using

**Nothing.** Every item above is a common pattern, rewritten from scratch. No licence file was seen in that repository, so treat its contents as all rights reserved: if a file or a passage ever seems worth taking word for word, list it here and ask first.

## Decisions the owner still has to make

1. Go ahead at all? See ADR-005; this page is only needed for option B.
2. Should the owner of the reference be told that a public repository describes, without naming it, the patterns learned from it? Recommendation: yes, and ask them to glance at this page before it is merged.
3. If going ahead: are two environments (`dev` and `prod`) worth it for one person? Recommendation: yes, `dev` is destroyed when idle.
4. If going ahead: one AWS account for Ubi Ludus inside a new organisation, or a standalone account (AWS-03)? Recommendation: standalone, so nothing links it to the reference.
