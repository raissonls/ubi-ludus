# Agents

An **automation** follows fixed steps. An **agent** gets a goal and some tools, and decides its
own steps until it has an answer. This project keeps its work in automations and uses an agent only
where the steps cannot be written in advance.

Every agent here is described by five things:

| Part | Question |
|---|---|
| Goal | What must it produce? |
| Tools | What can it do? |
| Limits | What can it never do? |
| Trigger | When does it run? |
| Check | How does a person know it got it right? |

## Rights table

| Part | This agent |
|---|---|
| Goal | Propose rules for the competitions whose rule is ending or missing, with sources ([update-rights.md](update-rights.md)) |
| Tools | `WebSearch` and `WebFetch`: it reads the web |
| Limits | No files, no shell, no write permission, at most 30 turns and 5 competitions a run |
| Trigger | Thursdays 14:00 UTC, or by hand |
| Check | Code reads every cited page again; then the owner reads the pull request and merges it, or not |

```mermaid
flowchart LR
    G[Code: find ending and missing rules] --> A[Agent: search and propose]
    A --> V[Code, no AI token: check schema, sources, dates]
    V --> P[Pull request, never merged by itself]
```

Code: [rights_update.py](../src/ubi_ludus/agents/rights_update.py) and
[update-rights.yml](../.github/workflows/update-rights.yml).

**Most weeks it should cost nothing.** The agent does not run when no rule is ending or missing
(a gap is looked at again only 14 days after its `checked_at`) or while an earlier proposal is still
open. A run that finds nothing opens no pull request: the reasons are on the run's summary page, and
the same gaps are asked again the next week. To stop that for one competition, set its `checked_at`
in `rights.yml` to today.

**What the checks prove.** Each quote is on its page, each channel is named on one of the pages and
the dates fit the season. They do not prove that the page is right, recent or about that season:
that is what your review is for. A page that refuses plain requests or needs scripts is left out.

### Setting it up

It uses the same token and allowed actions as the failure diagnosis (below). One more setting:
*Settings, Actions, General, Workflow permissions*, tick **Allow GitHub Actions to create and
approve pull requests**. Without it the last step fails; the proposal is still on the run's summary
page. GitHub starts no checks on a pull request a workflow opens: close and reopen it.

```bash
gh workflow run update-rights.yml
```

To turn it off: `gh variable set RIGHTS_AGENT --body false`.

### What can go wrong

| Risk | What limits it |
|---|---|
| A web page carries text that tries to give it orders | It can read no file and hold no secret; its answer passes code and then a person |
| It invents a source or a quote | Code fetches the page and looks for the quote |
| It cites a page that is wrong or old | Only your review catches this |
| It uses up the subscription | Weekly at most, 30 turns, 5 competitions, nothing while a proposal waits |

What it reads is sent to Anthropic. It reads public pages and this public repository's rights data.

## Failure diagnosis

| Part | This agent |
|---|---|
| Goal | Say why a run failed, with evidence ([diagnose-failure.md](diagnose-failure.md)) |
| Tools | `Read`, `Grep` and `Glob`: it reads files of the checkout, nothing else on the runner |
| Limits | No shell, no editing, no network, no write permission, at most 30 turns |
| Trigger | A failed `Browser matrix` or `Daily pipeline` run on `main`, or by hand |
| Check | A person reads the comment and compares it with the run |

```mermaid
flowchart LR
    F[A run fails] --> E[Code: gather logs, versions, history]
    E --> A[Agent: read and explain]
    A --> C[Code: clean the text]
    C --> I[Comment on the failure issue]
```

The agent is only the middle box. Gathering and posting are ordinary code
([diagnosis.py](../src/ubi_ludus/agents/diagnosis.py)) because they must do the same thing every
time, and the workflow is [diagnose-failure.yml](../.github/workflows/diagnose-failure.yml).

### Setting it up (once)

The agent uses a Claude Pro or Max subscription, not a paid API key. In a terminal with
[Claude Code](https://code.claude.com/docs/en/github-actions) installed:

```bash
claude setup-token
```

```bash
gh secret set CLAUDE_CODE_OAUTH_TOKEN
```

The repository only runs the actions it allows (*Settings, Actions, General*). This agent needs
`anthropics/claude-code-action` and `oven-sh/setup-bun`, which the first one calls, each at the
exact commit that the workflow and the action name. After moving to a newer version, allow the new
commits, or the run ends with `startup_failure`.

The first prints a token. The second asks for it: paste it there, never in a file, an issue or a
chat. Without the secret the workflow says so and stops.

### Running it by hand

Use the number at the end of a run's address:

```bash
gh workflow run diagnose-failure.yml -f run_id=123456789
```

To turn it off: `gh variable set DIAGNOSIS_AGENT --body false`.

### What it uses

Every run leaves a receipt: model, turns, tokens and time. It is on the run's summary page, at the
foot of the comment, and in an artifact kept for 90 days. It does not say what share of your plan
that was: the Claude app shows that. The [weekly summary e-mail](../docs/runbook.md#the-weekly-summary-e-mail)
adds up the week's receipts.

To compare a cheaper model on a failure whose cause you already know:

```bash
gh workflow run diagnose-failure.yml -f run_id=123456789 -f model=claude-haiku-5-5
```

Keep the cheaper one only if its diagnosis is as good.

### What can go wrong

| Risk | What limits it |
|---|---|
| A log carries text that tries to give it orders | It can only read and answer; its instructions say logs are data |
| It publishes something it should not | Secrets, addresses, mentions and outside links are removed before posting |
| It is confidently wrong | It states its confidence and evidence; nothing acts on the comment by itself |
| It uses up the subscription | It runs only on failures, with a limit of 30 turns |

What it reads (the public repository and the run's logs) is sent to Anthropic. It reads no visitor
data: the project has none.

### Judging it

After each diagnosis, ask: is the cause right? Is each piece of evidence really in the run? Did it
miss a second failure? When it is wrong, the fix is usually in
[diagnose-failure.md](diagnose-failure.md) (clearer instructions) or in what
[diagnosis.py](../src/ubi_ludus/agents/diagnosis.py) gathers (better evidence), not a bigger model.
