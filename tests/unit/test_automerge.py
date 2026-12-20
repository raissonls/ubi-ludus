"""Only a plain Dependabot update of the Python dependencies merges without the owner."""

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
import yaml

from ubi_ludus.quality import automerge

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"
REPOSITORY = "raissonls/ubi-ludus"
TESTED = "a" * 40

PR: dict[str, Any] = {
    "user": {"login": "dependabot[bot]"},
    "draft": False,
    "base": {"ref": "main", "repo": {"full_name": REPOSITORY}},
    "head": {"sha": TESTED, "repo": {"full_name": REPOSITORY}},
    "commits": 1,
    "changed_files": 2,
}
COMMIT: dict[str, Any] = {
    "sha": TESTED,
    "author": {"login": "dependabot[bot]"},
    "commit": {"verification": {"verified": True}},
}
FILES: list[dict[str, Any]] = [{"filename": "uv.lock"}, {"filename": "pyproject.toml"}]


def refusal(
    pr: dict[str, Any] | None = None,
    commits: list[dict[str, Any]] | None = None,
    files: list[dict[str, Any]] | None = None,
) -> str | None:
    return automerge.refusal(
        {**PR, **(pr or {})},
        [COMMIT] if commits is None else commits,
        FILES if files is None else files,
        TESTED,
    )


def test_a_dependency_update_from_dependabot_may_merge() -> None:
    assert refusal() is None


@pytest.mark.parametrize(
    "change",
    [
        {"user": {"login": "raissonls"}},
        {"user": None},
        {"draft": True},
        {"base": {"ref": "release", "repo": {"full_name": REPOSITORY}}},
        {"head": {"sha": TESTED, "repo": {"full_name": "someone/ubi-ludus"}}},
        {"head": {"sha": TESTED, "repo": None}},  # the fork was deleted
        {"head": {"sha": "b" * 40, "repo": {"full_name": REPOSITORY}}},  # pushed after the tests
        {"commits": 2},  # GitHub did not list them all
        {"changed_files": 3},
    ],
)
def test_anything_unusual_about_the_pull_request_waits_for_the_owner(
    change: dict[str, Any],
) -> None:
    assert refusal(pr=change)


@pytest.mark.parametrize(
    "extra",
    [
        {**COMMIT, "author": {"login": "raissonls"}},
        {**COMMIT, "author": None},
        {**COMMIT, "commit": {"verification": {"verified": False}}},  # an author name is not proof
    ],
)
def test_a_commit_that_is_not_dependabots_own_stops_the_merge(extra: dict[str, Any]) -> None:
    assert refusal(pr={"commits": 2}, commits=[COMMIT, extra])


@pytest.mark.parametrize(
    "file",
    [
        {"filename": ".github/workflows/ci.yml"},  # an Actions update
        {"filename": "src/ubi_ludus/quality/automerge.py"},
        {"filename": "uv.lock", "previous_filename": "data/teams.yml"},  # a rename
    ],
)
def test_a_change_outside_the_dependency_files_stops_the_merge(file: dict[str, Any]) -> None:
    assert "more than the dependency files" in str(
        refusal(pr={"changed_files": 2}, files=[FILES[1], file])
    )


@pytest.mark.parametrize(("author", "merge"), [("dependabot[bot]", "true"), ("x", "false")])
def test_the_command_reads_what_gh_wrote_and_prints_the_answer(
    author: str, merge: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pr = deepcopy(PR)
    pr["user"]["login"] = author
    for name, content in (("pr", pr), ("commits", [[COMMIT]]), ("files", [FILES[:1], FILES[1:]])):
        (tmp_path / name).write_text(json.dumps(content), encoding="utf-8")
    arguments = ["--head", TESTED]
    for name in ("pr", "commits", "files"):
        arguments += [f"--{name}", str(tmp_path / name)]
    assert automerge.main(arguments) == 0
    assert capsys.readouterr().out == f"merge={merge}\n"


def load(name: str) -> dict[Any, Any]:
    document = yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return document


def test_it_runs_only_after_ci_passed_on_a_dependabot_branch_of_this_repository() -> None:
    workflow = load("auto-merge.yml")
    trigger = workflow[True]["workflow_run"]
    assert trigger == {"workflows": [load("ci.yml")["name"]], "types": ["completed"]}
    condition = " ".join(workflow["jobs"]["merge"]["if"].split())
    for part in (
        "vars.DEPENDABOT_AUTOMERGE != 'false'",  # the owner's off switch
        "workflow_run.event == 'pull_request'",
        "workflow_run.conclusion == 'success'",
        "workflow_run.head_repository.full_name == github.repository",
        "startsWith(github.event.workflow_run.head_branch, 'dependabot/')",
    ):
        assert part in condition
    assert "||" not in condition


def test_a_run_for_one_branch_never_drops_the_run_for_another() -> None:
    """GitHub keeps one run waiting in a concurrency group and cancels the one that was waiting.
    With one group for every branch, the next CI run to finish would cancel a waiting merge."""
    group = load("auto-merge.yml")["concurrency"]["group"]
    assert "github.event.workflow_run.head_branch" in group


def test_both_required_checks_are_jobs_of_the_workflow_it_waits_for() -> None:
    names = {job["name"] for job in load("ci.yml")["jobs"].values()}
    assert names >= {"Lint, types and tests", "Secret scan"}


def test_the_merge_runs_main_and_only_the_commit_that_was_tested() -> None:
    [job] = load("auto-merge.yml")["jobs"].values()
    checkout, merge = job["steps"]
    assert "ref" not in checkout["with"]  # the default branch, never the pull request
    assert 'gh pr merge "$number" --squash --match-head-commit "$TESTED"' in merge["run"]
    assert "--admin" not in merge["run"]  # branch protection still applies
    assert "secrets." not in str(job)
