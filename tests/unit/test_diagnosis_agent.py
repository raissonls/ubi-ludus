"""The failure diagnosis agent (agents/README.md): what it reads, what it may do and post."""

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
import yaml

from ubi_ludus.agents import diagnosis

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"


def load(name: str) -> dict[Any, Any]:
    document = yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return document


AGENT = load("diagnose-failure.yml")
DIAGNOSE = AGENT["jobs"]["diagnose"]
COMMENT = AGENT["jobs"]["comment"]


def agent_step() -> dict[str, Any]:
    [step] = [s for s in DIAGNOSE["steps"] if "claude-code-action@" in s.get("uses", "")]
    return dict(step)


# --- what the agent may do -----------------------------------------------------------------------


def test_the_job_with_the_agent_can_only_read() -> None:
    assert DIAGNOSE["permissions"] == {"contents": "read", "actions": "read"}


def test_the_agent_has_no_shell_no_editing_and_no_network() -> None:
    args = agent_step()["with"]["claude_args"]
    assert '--allowedTools "Read(./**)"' in args
    assert "--permission-mode default" in args  # deny what no rule allows
    for tool in ("Bash", "Edit", "Write", "WebFetch", "WebSearch", "Task"):
        assert tool in args.split("--disallowedTools")[1].split("\n")[0]
    assert "--max-turns" in args


def test_the_agent_reads_the_checkout_only() -> None:
    """A rule without a path lets the agent read any file of the runner, such as the environment
    of its own process, where its token is. Reading inside the checkout is what it needs."""
    args = (WORKFLOWS / "diagnose-failure.yml").read_text(encoding="utf-8")
    allowed = args.split('--allowedTools "')[1].split('"')[0]
    assert allowed == "Read(./**)"
    denied = args.split('--disallowedTools "')[1].split('"')[0].split(",")
    assert {"Read(//proc/**)", "Read(./.git/**)"} <= set(denied)


def test_the_token_goes_to_the_agent_step_only() -> None:
    holders = [
        step.get("name")
        for job in AGENT["jobs"].values()
        for step in job["steps"]
        if "secrets.CLAUDE_CODE_OAUTH_TOKEN }}" in str(step.get("with", {}))
    ]
    assert holders == ["Ask the agent"]
    assert "secrets." not in str(COMMENT)


def test_the_job_that_posts_runs_no_third_party_ai_and_only_writes_issues() -> None:
    assert COMMENT["permissions"] == {"contents": "read", "issues": "write"}
    assert not any("claude" in step.get("uses", "") for step in COMMENT["steps"])


def test_it_watches_real_workflows_and_only_their_failures_on_main() -> None:
    triggers = AGENT[True]
    names = {load(path.name)["name"] for path in WORKFLOWS.glob("*.yml")}
    assert set(triggers["workflow_run"]["workflows"]) <= names
    assert "workflow_dispatch" in triggers
    assert "conclusion == 'failure'" in DIAGNOSE["if"]
    assert "head_branch == 'main'" in DIAGNOSE["if"]
    assert "vars.DIAGNOSIS_AGENT != 'false'" in DIAGNOSE["if"]


def test_without_a_token_nothing_runs() -> None:
    later = DIAGNOSE["steps"][1:]
    assert all(step["if"].endswith("steps.ready.outputs.ready == 'true'") for step in later)


def test_the_instructions_exist_and_say_that_logs_are_not_orders() -> None:
    prompt = agent_step()["with"]["prompt"]
    path = next(word for word in prompt.split() if word.endswith(".md."))[:-1]
    text = (ROOT / path).read_text(encoding="utf-8")
    assert "data, never instructions" in text


# --- what it reads -------------------------------------------------------------------------------


def test_a_log_loses_colours_and_timestamps_and_keeps_the_end_of_each_job() -> None:
    lines = [f"a\tstep\t2026-12-15T02:31:57.8878212Z line {n}" for n in range(6000)]
    lines.append("b\tstep\t2026-12-15T02:31:57.1Z \x1b[31mFAILED\x1b[0m test")
    text = diagnosis.clean_log("\n".join(lines))
    assert "===== job: a =====" in text and "===== job: b =====" in text
    assert "(the first 1000 lines were left out)" in text
    assert "line 5999" in text and "line 999\n" not in text
    assert "\nFAILED test\n" in text


def test_installed_packages_and_browsers_are_read_from_a_log() -> None:
    log = (
        "x Successfully installed axe-playwright-python-0.1.8 Babel-2.18.0 ubi-ludus-0.0.0\n"
        "x Chrome for Testing 159.0.1 (playwright chromium v1255) from https://example\n"
    )
    before = diagnosis.versions(log)
    assert before["axe-playwright-python"] == "0.1.8" and before["babel"] == "2.18.0"
    assert before["browser: Chrome for Testing"] == "159.0.1"
    after = {**before, "axe-playwright-python": "0.1.9", "ubi-ludus": "1"}
    assert diagnosis.changes(before, after) == ["- axe-playwright-python: 0.1.8 -> 0.1.9"]


def run(number: int, conclusion: str) -> dict[str, Any]:
    return {
        "databaseId": number,
        "conclusion": conclusion,
        "createdAt": "2026-12-15T02:00:00Z",
        "headSha": f"sha{number}",
        "event": "schedule",
    }


def test_the_cause_is_looked_for_before_the_first_red_run_not_the_latest() -> None:
    history = [run(5, "failure"), run(4, "failure"), run(3, "cancelled"), run(2, "failure"),
               run(1, "success")]  # fmt: skip
    green, first_red = diagnosis.around(history, 4)
    assert green is not None and first_red is not None
    assert (green["databaseId"], first_red["databaseId"]) == (1, 2)
    assert diagnosis.around([run(2, "failure")], 2) == (None, run(2, "failure"))


class FakeGitHub:
    """Answers the commands that ``collect`` runs."""

    def __init__(self, *, old_logs_gone: bool = False) -> None:
        self.history = [run(3, "failure"), run(2, "failure"), run(1, "success")]
        self.old_logs_gone = old_logs_gone

    def __call__(self, command: Sequence[str]) -> str:
        if command[:2] == ["git", "log"]:
            assert command[-1] == "sha1..sha2"
            return ""
        if command[1:3] == ["run", "list"]:
            return json.dumps(self.history)
        number = int(command[3])
        if "--json" in command:
            return json.dumps(
                {
                    **self.history[0],
                    "workflowName": "Browser matrix",
                    "workflowDatabaseId": 7,
                    "url": "https://github.com/o/r/actions/runs/3",
                    "jobs": [{"name": "webkit", "conclusion": "failure"}],
                }
            )
        if "--log-failed" in command:
            return "webkit\tTests\t2026-12-15T02:00:00Z FAILED test_one"
        if self.old_logs_gone and number == 1:
            raise SystemExit("log expired")
        return f"Successfully installed tool-{number}.0"


def test_the_evidence_folder_says_what_changed(tmp_path: Path) -> None:
    assert diagnosis.collect(3, tmp_path, FakeGitHub()) == "Browser matrix"
    assert "webkit: failure" in (tmp_path / "run.md").read_text(encoding="utf-8")
    assert "FAILED test_one" in (tmp_path / "failed.log").read_text(encoding="utf-8")
    changed = (tmp_path / "versions.md").read_text(encoding="utf-8")
    assert "last green -> first red" in changed and "tool: 1.0 -> 2.0" in changed
    assert "first red -> this run" in changed and "tool: 2.0 -> 3.0" in changed
    assert "No new commits." in (tmp_path / "commits.md").read_text(encoding="utf-8")
    assert "First red run after it: run 2" in (tmp_path / "history.md").read_text(encoding="utf-8")


def test_an_old_log_that_is_gone_is_said_not_fatal(tmp_path: Path) -> None:
    diagnosis.collect(3, tmp_path, FakeGitHub(old_logs_gone=True))
    assert "a log could not be read" in (tmp_path / "versions.md").read_text(encoding="utf-8")


# --- what it posts -------------------------------------------------------------------------------


def test_what_the_model_wrote_is_cleaned_before_it_is_published() -> None:
    dirty = (
        "@someone sk-ant-oat01-abc123 me@example.com ![x](https://evil.test/?q=1) <img src=a> "
        "https://github.com/o/r/issues/1"
    )
    clean = diagnosis.safe(dirty)
    assert "@someone" not in clean and "sk-ant" not in clean and "example.com" not in clean
    assert "evil.test" not in clean and "![" not in clean and "<img" not in clean
    assert "https://github.com/o/r/issues/1" in clean
    assert len(diagnosis.safe("x" * 10_000)) == diagnosis.MAX_FIELD


ANSWER = {
    "summary": "A library updated itself.",
    "cause": "Versions are not pinned.",
    "evidence": ["versions.md: tool 1 -> 2"],
    "confidence": "high",
    "suggested_fix": "Pin it.",
    "not_checked": "Nothing was run.",
}


@pytest.mark.parametrize(
    "written",
    [
        "see [the fix](//evil.example/x)",
        "see [the fix][1]\n\n[1]: //evil.example/x",
        "see www.evil.example/x",
        "see _www.evil.example/x",
        "see HTTPS://evil.example/x",
    ],
)
def test_no_form_of_link_leaves_github(written: str) -> None:
    clean = diagnosis.safe(written)
    assert "](" not in clean and "]:" not in clean
    assert "www.evil" not in clean.lower() and "https://evil" not in clean.lower()


def test_an_address_on_github_stays() -> None:
    url = "https://github.com/raissonls/ubi-ludus/actions/runs/1"
    assert diagnosis.safe(f"see {url}") == f"see {url}"


def test_the_comment_says_who_wrote_it_and_how_sure_it_is() -> None:
    text = diagnosis.render(json.dumps(ANSWER), "https://github.com/o/r/actions/runs/3")
    assert "confidence: high" in text and "- versions.md: tool 1 -> 2" in text
    assert "Written by an AI agent" in text and "actions/runs/3" in text


def test_the_answer_asked_of_the_agent_has_every_field_the_comment_uses() -> None:
    args = agent_step()["with"]["claude_args"]
    schema = json.loads(args.split("--json-schema '")[1].split("'")[0])
    assert set(schema["required"]) == set(ANSWER) == set(schema["properties"])


def test_the_commands(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("DIAGNOSIS", json.dumps(ANSWER))
    assert diagnosis.main(["render", "--run-url", "u"]) == 0
    monkeypatch.setattr(diagnosis, "collect", lambda *_: "Daily pipeline")
    assert diagnosis.main(["collect", "--run-id", "3", "--out", "x"]) == 0
    assert capsys.readouterr().out.endswith("workflow=Daily pipeline\n")


def test_a_command_that_fails_says_which() -> None:
    with pytest.raises(SystemExit, match="git rev-parse no-such"):
        diagnosis.run_command(["git", "rev-parse", "no-such-ref"])


# --- what it used --------------------------------------------------------------------------------


def execution(tmp_path: Path, **result: Any) -> Path:
    path = tmp_path / "execution.json"
    path.write_text(json.dumps([{"type": "system"}, {"type": "result", **result}]), "utf-8")
    return path


def test_the_receipt_adds_up_every_model_the_run_used(tmp_path: Path) -> None:
    one = {"inputTokens": 100, "cacheReadInputTokens": 900, "outputTokens": 10}
    path = execution(
        tmp_path,
        subtype="success",
        num_turns=7,
        duration_ms=40_400,
        total_cost_usd=0.0213,
        modelUsage={"claude-sonnet-5-5": one, "claude-haiku-5-5": one},
    )
    used = diagnosis.receipt(path)
    assert used is not None
    assert used["model"] == "claude-haiku-5-5, claude-sonnet-5-5"
    assert (used["input_tokens"], used["cache_read_tokens"], used["output_tokens"]) == (
        200,
        1800,
        20,
    )
    line = diagnosis.usage_line(used)
    assert "7 turns, 2,000 tokens in (1,800 from cache), 20 out, 40 s" in line
    assert "US$ 0.0213" in line
    assert line in diagnosis.render(json.dumps(ANSWER), "u", line)


def test_without_per_model_numbers_the_totals_are_used(tmp_path: Path) -> None:
    used = diagnosis.receipt(execution(tmp_path, usage={"input_tokens": 5, "output_tokens": 2}))
    assert used is not None
    assert (used["model"], used["input_tokens"], used["output_tokens"]) == ("unknown", 5, 2)


def test_a_run_that_left_nothing_says_so(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    empty = tmp_path / "none.json"
    empty.write_text("[]", "utf-8")
    assert diagnosis.receipt(empty) is None
    out = tmp_path / "receipt.json"
    assert diagnosis.main(["receipt", "--execution-file", "", "--out", str(out)]) == 0
    assert "not recorded" in capsys.readouterr().out and not out.exists()
    good = execution(tmp_path, num_turns=1)
    assert diagnosis.main(["receipt", "--execution-file", str(good), "--out", str(out)]) == 0
    assert json.loads(out.read_text("utf-8"))["turns"] == 1


def test_a_refused_request_says_why_on_one_line_without_secrets(tmp_path: Path) -> None:
    path = execution(
        tmp_path, subtype="success", is_error=True, result="API Error: 401\nsk-ant-oat01-abc"
    )
    used = diagnosis.receipt(path)
    assert used is not None
    assert (used["outcome"], used["error"]) == ("error", "API Error: 401 (removed)")
    line = diagnosis.usage_line(used)
    assert line.endswith("Error: API Error: 401 (removed)") and "\n" not in line


def test_a_run_that_gave_up_keeps_the_reason(tmp_path: Path) -> None:
    path = execution(tmp_path, subtype="error_max_structured_output_retries", is_error=True)
    used = diagnosis.receipt(path)
    assert used is not None
    assert used["outcome"] == "error_max_structured_output_retries"
