# ADR-005: Whether to add a back end, for what, and under which rules

- **Status:** Accepted on 2026-12-20, option A: stay static. The AWS work is postponed, not cancelled.
- **Date:** 2026-12-20
- **Related:** #129 (AWS-01), milestone M7, PRD goal G3, sections 3.2, 8, 13 and 17, [ADR-001](ADR-001-architecture.md), [reference analysis](../research/aws-reference-analysis.md), #46, #44, #47, #42, #137 (AWS-09, front-end framework, to be ADR-006)

## Context

The site is static: a daily job writes JSON, GitHub Pages serves it, the browser does the personalisation. The PRD asks for R$ 0/month (G3), no runtime back end (section 8) and no server-side user data (section 3.2). Milestone M7 proposes a small back end on AWS. A back end is worth its moving parts only if it gives something a static site cannot.

| Capability on the board | Needs a back end? | Without one |
|---|---|---|
| #46 Notifications chosen by the visitor | **Yes**, for web push or e-mail: something must keep each visitor's address and send to it | A **calendar subscription feed** (PRD section 17): the daily job publishes one `.ics` file per team, the visitor's calendar app reminds them and picks up changes. No server, no personal data. How often a calendar app refreshes is up to the app, not us |
| #44 Alert when a sent match changes (owner only) | No | The daily job compares with the last published data and writes the owner |
| #47 Community contributions to rights data | No | GitHub pull requests and the "report a wrong broadcast" link |
| #42 Lookups that propose overrides | No | A step of the scheduled job |

No new capability with a known need was found. The site has no analytics, so there is no evidence either way about what visitors want, and the Phase 1 measurement window has not ended (closure review 2027-01-04).

**The evidence argues against adding a back end now.** The one capability that needs it, #46, has a static alternative that has not been tried. A different reason can still justify one: the owner wants to learn and run this kind of infrastructure. That is a valid reason, and it is the owner's call, but it should be recorded as such rather than as a product need.

## Options

| Option | What it gives | What it costs |
|---|---|---|
| **A. Stay static**, add the calendar feed | Most of the value of #46; R$ 0 stays certain; no personal data | No push notification chosen inside the site; no AWS learning |
| **B. Small API on AWS** (HTTP API, functions, DynamoDB) | Web push; a path for later features; the learning goal | An AWS account to guard, a card on file, personal data to protect, R$ 0 monitored but not guaranteed |
| **C. Another host** with a hard free limit (an edge-functions platform) | The same as B, possibly without a bill: some stop serving at the limit instead of charging | None of M7's AWS goals; not priced or checked here |

## Decision

Accepted by the owner on 2026-12-20, who does not want to take the cost and security risks of an AWS account now:

1. **Stay static for now** (option A). M7 stops after AWS-02 (#130); AWS-03 to AWS-13 stay open but are not planned. The calendar feed as the answer to #46 is still a candidate, not yet decided.
2. **Reopen** when a real need appears: visitors ask for push notifications, or the feed proves too slow or too hard to set up; or the owner decides to go ahead for the learning value.
3. **If the owner goes ahead**, it is option B, the first capability is **web push for followed teams** (#46 without e-mail: kickoff reminder and change of time or broadcaster), and the rules below apply from the first resource.

The calendar feed is useful under either choice: it stays as the fallback for people who do not allow push.

### Cost rules (option B)

Target R$ 0 a month. Ceiling **US$ 2** (about R$ 11 at the central bank's rate of 2026-12-18, R$ 5.68). A zero-spend alert on the first cent, then budget alerts at 50, 80 and 100 % of the ceiling. Past the ceiling, the API is switched off until the cause is known.

Checked on 2026-12-20 on AWS's pricing pages and price list, region São Paulo (`sa-east-1`), in US$:

| Service | Free | Then |
|---|---|---|
| Lambda | Always: 1 M requests and 400,000 GB-s a month | $0.20 per M requests; about $0.0000133 per GB-s on arm64 |
| API Gateway HTTP API | 1 M calls a month for **12 months only**, on the terms for new customers; the same page also describes the newer credit programme | $1.59 per M (US East: $1.00) |
| DynamoDB | Always: 25 read and 25 write units of **provisioned** capacity and 25 GB. On-demand requests are not free | On-demand $0.19 per M reads, $0.94 per M writes |
| CloudWatch | 5 GB of logs, 10 alarms | per use |
| SNS e-mail | 1,000 a month | per use |

**The free tier for new accounts changed.** Accounts opened since 2025-07-15 get up to US$ 200 in credits. The "Free plan" closes the account after 6 months or when the credits run out, so a service meant to stay up needs the **paid plan**, which charges the card beyond the always-free allowances. AWS's pages disagree on whether credits last 6 or 12 months; plan on 6. No end date can be written yet: record it in `docs/aws-account.md` when the account is created (AWS-03). An owner who already has an account may get no credits at all.

**R$ 0 cannot be guaranteed.** A budget only warns; it does not stop anything. If someone calls the API without pause and every call up to the throttle is billed, a 30-day month costs about US$ 4 at 1 request per second and US$ 23 at 5. So the throttle starts low (1 to 2 per second, small burst). A per-function concurrency limit may not be available: AWS gives new accounts a reduced concurrency quota and requires 100 units to stay unreserved (affects AWS-06). Taxes on Brazilian billing are not included above and were not checked.

- **Use:** Lambda (arm64), API Gateway HTTP API, DynamoDB (provisioned, standard class, small), CloudWatch logs kept 14 days and at most 10 alarms, SNS for alarm e-mails only, AWS Budgets, IAM, one S3 bucket for Terraform state (cents at most), Parameter Store (standard, for the push signing key), EventBridge Scheduler as the sender's timer (14 million invocations a month free).
- **Do not use:** EC2, NAT gateway, functions inside a VPC, RDS or any always-on database, load balancers, OpenSearch, ElastiCache, WAF, Secrets Manager, Route 53, customer-managed KMS keys, provisioned concurrency, point-in-time recovery. Any other service needs a new ADR.

### Privacy rules (option B)

- **Stored:** the browser's push subscription (its address and keys), the followed team ids, what to be told about, and the dates of creation and last successful delivery. Treat it as personal data under the LGPD. **Never:** name, e-mail, phone, IP address, user agent, account, cookie.
- **Consent:** nothing is sent until the visitor turns notifications on; the screen says what is stored.
- **Deletion:** a "stop notifications" control deletes the record at once, and "reset my data" does too. It is also deleted when the push service says the subscription is gone, and after 180 days without a successful delivery.
- **Logs:** no subscription data and no IP addresses; API access logs stay off unless they can leave the IP out.
- **Notice:** `PRIVACY.md` and the site's notice say what is stored, where (AWS, São Paulo), for how long, how to delete it, and that messages travel through the browser vendor's push service. Updated before the feature is turned on.

### Region and hosting (option B)

`sa-east-1`: data stays in Brazil and close to visitors. It costs more per call than US East ($1.59 against $1.00 per million), which at this size is cents; latency was not measured. The site stays on GitHub Pages unless AWS-10 decides otherwise. The front-end framework is decided in AWS-09 (#137, ADR-006), not here.

### Change to the PRD

None while this stays "Proposed" or if option A is accepted, apart from moving the calendar feed out of the "not committed" list. If option B is accepted, add a new section, **"19. Phase 2: optional back end"**, that states the new cost and data rules and says which statements of G3, section 3.2, section 8 and section 13 it extends for Phase 2. The Phase 1 text stays as written.

## Consequences

- **A:** nothing new to run or pay; #131 to #141 are closed or parked; the reference analysis stays for later.
- **B:** learning and room to grow, in exchange for a paid AWS account to watch, personal data to protect, a second deploy path, and about 46 hours estimated across AWS-03 to AWS-13 (the sum of the issues' estimates).
- In both, the daily pipeline, the e-mail and GitHub Pages are unchanged and remain the fallback.

## Decisions the owner still has to make

1. **A or B?** Recommendation: A, unless learning AWS is a goal of its own.
2. If B: is **web push** the first capability, or something else?
3. If B: accept a **paid plan with a card on file** and the **US$ 2** ceiling, knowing the bill is monitored but not capped?
4. If B: region **São Paulo**?
5. Is there already an AWS account in the owner's name (it affects the credits)?
6. Should the **calendar feed** get its own issue? Recommendation: yes, in both cases.
