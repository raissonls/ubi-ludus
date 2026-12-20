# Ubi Ludus

*Ubi ludus?* is Latin for "where is the game?". Ubi Ludus answers that question for Brazilian football fans: which TV channel or streaming service carries each match in Brazil, shown on a free static website and in a daily morning e-mail.

**Status:** Phase 1 is under way. Planning (milestone M0) is done and the data pipeline (M1) is being built. There is no website or daily e-mail yet. Progress is on the [project board](https://github.com/users/raissonls/projects/1), and the security checklist is in [docs/security-checklist.md](docs/security-checklist.md).

## Where things are

| What | Where |
|---|---|
| Product requirements (Phase 1) | [docs/PRD.md](docs/PRD.md) |
| Tasks, status and progress | [Issues](../../issues) and the [Ubi Ludus project board](https://github.com/users/raissonls/projects/1) |
| Milestones M0 to M5 and their due dates | [Milestones](../../milestones) |
| Ideas outside the current plan | Issues labeled [`backlog`](../../issues?q=label%3Abacklog) |
| How it fits together | [docs/architecture.md](docs/architecture.md) |
| Why we chose it (architecture decisions) | [docs/adr/](docs/adr/README.md) |
| Providers: coverage, limits, terms | [docs/research/provider-comparison.md](docs/research/provider-comparison.md) |
| Security and the go-public plan | [docs/security-checklist.md](docs/security-checklist.md) |
| Running it: weekly routine, alerts, rotating a secret, rolling back | [docs/runbook.md](docs/runbook.md) |

## Phase 1 at a glance

- **Goal:** answer "where can I watch my team's next matches?" in under 10 seconds, at R$ 0/month.
- **Timeline:** 7 weeks, milestones M0 to M5, target launch 2026-12-20.
- **Languages:** documentation in English, product UI in Brazilian Portuguese (pt-BR).

## How we plan work

Each kind of information has **one home**, so nothing has to be kept in sync by hand.

- **The PRD is the "what and why".** It lives in [docs/PRD.md](docs/PRD.md). Changes go through a pull request.
- **Tasks are GitHub issues.** Each issue holds the reason for the task, a "definition of done" checklist, the PRD requirement IDs it covers (for example `FR-01`) and what it depends on.
- **The project board shows status.** The columns are Todo, In Progress and Done.
- **Milestones group the work.** M0 to M5 follow the timeline in the PRD, and each one shows its own progress.

### Reading an issue

| Part | Meaning |
|---|---|
| **Title** `M2-02 · Rights resolution engine` | Milestone number, task number, short name |
| **Label** `must` / `should` / `could` | Priority (MoSCoW, as in the PRD) |
| **Milestone** | When the task is planned |
| **Estimate (h)** on the board | Planned hours |
| **Blocked by** | Tasks that must be done first |
| **Checklist** | The definition of done. Tick the boxes as the work gets done. |

### Working on a task

1. Open the board and pick a task from **Todo** that is not blocked by an open task. Work through the milestones in order.
2. Move the card to **In Progress** and assign yourself.
3. Do the work in a branch and open a pull request that mentions the issue (for example `Closes #12`).
4. Tick the checklist as you go. Record decisions and findings as comments on the issue.
5. When every box is ticked and the pull request is merged, the issue closes and the card moves to **Done**.

Add the `blocked` label and a comment saying why when a task is stuck waiting on something.

### Changing the plan

- **New idea that is not in the PRD:** open an issue and give it the `backlog` label. It stays out of the board until someone decides to pull it in. This keeps Phase 2 ideas from creeping into Phase 1.
- **Changing requirements:** update `docs/PRD.md` first, in a pull request, then update or create the affected issues.
- **Running out of time:** cut `should` tasks first, then `must` tasks only after talking about it. `could` items live in the backlog.
- **A task is too big:** split it into smaller issues. A good task takes one or two sittings (1 to 5 hours).
- **Task naming:** new tasks follow the pattern `M<milestone>-<nn> · Short name`, and set the milestone, the priority label and the estimate on the board.

### Principles

- If something is unclear, say so on the issue before building on it.
- Every **Must** requirement in the PRD must be covered by at least one issue. Search the issues for the requirement ID (for example `FR-12`) to see which.
- Documentation is written in English.

## Development

You need Python 3.12 and Git. Everything below runs from the repository root.

**First-time setup**

```bash
python -m venv .venv
.venv/Scripts/activate          # Windows (Git Bash: source .venv/Scripts/activate; macOS/Linux: source .venv/bin/activate)
pip install -e ".[dev]"
pre-commit install
```

CI does not use the ranges of `pyproject.toml` directly: it installs the exact versions and hashes in `uv.lock`. After changing a dependency, run `uv lock` ([uv](https://docs.astral.sh/uv/)) and commit the file; `uv lock --upgrade` takes the newest allowed versions. Updates normally arrive by themselves ([runbook](docs/runbook.md#dependency-updates)).

**Daily commands**

| What | Command |
|---|---|
| Lint | `ruff check .` |
| Format | `ruff format .` |
| Type-check | `mypy` |
| Fast tests while you work (about 8 seconds) | `pytest -m "not dbt" --no-cov` |
| All tests with coverage, in parallel (about 2 minutes; what CI runs) | `pytest -n auto --dist loadfile` |
| All tests, one process (about 3 to 4 minutes) | `pytest` |
| Write the data the site loads, from live providers (needs the keys in `.env`) | `python -m ubi_ludus.pipeline.publish --run --cache-dir .cache` fills `site/data/` (git-ignored) |
| Preview the site (after the line above) | `python -m http.server -d site 8000`, then open http://localhost:8000 |
| The site's JavaScript tests (Node, no install) | `cd site && npm test` |
| The site in a real browser (axe, security policy) | `pytest -m browser` (uses Chromium, Chrome or Edge) |
| Everything pre-commit runs, on all files | `pre-commit run --all-files` |

The tests marked `dbt` build the real dbt project on fixtures. Each build takes 10 to 15 seconds (dbt starting up, not the data), so tests share builds: a module-level fixture builds once and several tests read from it. Add a scenario to an existing fixture before adding a new build, and put a new check that does not need dbt in a plain unit test.

**Secrets:** copy `.env.example` to `.env` and fill in your own API keys. `.env` is ignored by git. Keys must never be committed; in CI they come from GitHub Secrets. A secret scan runs on every commit through pre-commit.

**Layout**

```text
src/ubi_ludus/pipeline/   data pipeline (providers, normalise, enrich, publish)
src/ubi_ludus/email/      daily e-mail
dbt/                      dbt project: models and data-quality tests on DuckDB
site/                     static website
config/  data/rights/     owner config and the rights table
schemas/                  JSON Schemas
tests/                    unit/, fixtures/, e2e/
docs/                     PRD, research, architecture decisions (adr/)
```

**CI:** every pull request runs the same checks on GitHub Actions (lint, format, type-check, tests, plus a secret scan). The two slow parts, the browser tests and the dbt tests, run only when the change touches what they check, and always on `main`: see [ADR-004](docs/adr/ADR-004-run-only-the-checks-a-change-needs.md). Dependabot opens weekly update pull requests for GitHub Actions and Python packages. Third-party actions are pinned to commit SHAs, and each workflow job requests only the permissions it needs.

See [CONTRIBUTING.md](CONTRIBUTING.md) for how to propose a change.

## License

Copyright 2026 Raisson Leal Silva. The code is licensed under the [Apache License 2.0](LICENSE). The licence covers our code only: data from third-party providers keeps its own terms (see [docs/research/provider-comparison.md](docs/research/provider-comparison.md)).
