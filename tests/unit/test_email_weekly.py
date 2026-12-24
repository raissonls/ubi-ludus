"""The weekly e-mail about the project: what it says, how it is sent and what runs it."""

from __future__ import annotations

import json
import smtplib
from collections.abc import Sequence
from datetime import UTC, datetime
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import pytest
import yaml

from ubi_ludus.email import weekly
from ubi_ludus.email.send import EmailConfigError
from ubi_ludus.pipeline import review

AGENT_WORKFLOW = "diagnose-failure.yml"
ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 17, 13, 0, tzinfo=UTC)
SINCE = "2026-12-10T10:00:00-03:00"
REPO = "https://github.com/owner/repo"
ENV = {
    "SMTP_USER": "login",
    "SMTP_PASSWORD": "hidden",
    "EMAIL_FROM": "from@example.org",
    "EMAIL_TO": "to@example.org",
}


def pull(number: int, rollup: list[dict[str, Any]] | None = None, **changes: Any) -> Any:
    return {
        "number": number,
        "title": f"Change {number}",
        "url": f"{REPO}/pull/{number}",
        "isDraft": False,
        "createdAt": "2026-12-15T12:00:00Z",
        "statusCheckRollup": rollup or [],
        **changes,
    }


def check_run(name: str, conclusion: str = "SUCCESS", status: str = "COMPLETED") -> Any:
    return {"__typename": "CheckRun", "name": name, "status": status, "conclusion": conclusion}


def main_run(number: int, conclusion: str = "failure", status: str = "completed") -> Any:
    return {
        "databaseId": number,
        "status": status,
        "conclusion": conclusion,
        "createdAt": "2026-12-16T12:00:00Z",
        "url": f"{REPO}/actions/runs/{number}",
    }


def review_issue(body: str, number: int = 169) -> Any:
    return {
        "number": number,
        "title": "Weekly review: 24 Dec 2026",
        "url": f"{REPO}/issues/{number}",
        "createdAt": "2026-12-24T12:00:00Z",
        "body": body,
    }


def review_body(unknown: int = 0) -> str:
    """A weekly review as the pipeline writes it, with some matches of the owner's teams unknown."""
    matches = tuple(
        review.FollowedMatch(f"m{n}", NOW, "Serie A", "Home", "Away", "unknown")
        for n in range(unknown)
    )
    return review.render_markdown(review.ReviewReport(generated_at=NOW, followed=matches))


def receipt(**changes: Any) -> dict[str, Any]:
    return {
        "model": "claude-sonnet-5-5",
        "outcome": "success",
        "turns": 10,
        "api_price_usd": 0.25,
        "input_tokens": 100,
        "cache_write_tokens": 400,
        "cache_read_tokens": 1500,
        "output_tokens": 300,
        **changes,
    }


def artifact(number: int, run_id: int, name: str = "agent-receipt-1-m", **changes: Any) -> Any:
    return {
        "id": number,
        "name": name,
        "expired": False,
        "workflow_run": {"id": run_id},
        **changes,
    }


class Gh:
    """Answers ``gh`` as GitHub would, from what each test gives it."""

    def __init__(self, **data: Any) -> None:
        self.data = data
        self.commands: list[list[str]] = []

    def option(self, command: Sequence[str], name: str) -> str:
        return command[list(command).index(name) + 1] if name in command else ""

    def __call__(self, command: Sequence[str]) -> str:
        self.commands.append(list(command))
        assert command[0] == "gh"
        area, action = command[1], command[2]
        if (area, action) == ("pr", "list"):
            state = self.option(command, "--state")
            return json.dumps(self.data.get("open" if state == "open" else "merged", []))
        if (area, action) == ("issue", "list"):
            return json.dumps(self.data.get("issues", {}).get(self.option(command, "--label"), []))
        if (area, action) == ("workflow", "list"):
            names = {w for w in self.data.get("main_runs", {})}
            return json.dumps(
                [{"id": n, "name": n, "state": "active"} for n in sorted(names)]
                + self.data.get("extra_workflows", [])
            )
        if (area, action) == ("run", "list"):
            workflow = self.option(command, "--workflow")
            if workflow == AGENT_WORKFLOW:
                return json.dumps(self.data.get("agent_runs", []))
            return json.dumps(self.data.get("main_runs", {}).get(workflow, []))
        if (area, action) == ("run", "download"):
            content = self.data["receipts"].get((int(command[3]), self.option(command, "-n")))
            if content is None:
                raise SystemExit("gh run download failed: gone")
            folder = Path(self.option(command, "-D"))
            folder.mkdir(parents=True)
            text = content if isinstance(content, str) else json.dumps(content)
            (folder / "receipt.json").write_text(text, encoding="utf-8")
            return ""
        assert area == "api"
        return json.dumps([{"artifacts": self.data.get("artifacts", [])}])


def text_of(**data: Any) -> str:
    return weekly.render_digest(weekly.collect(NOW, Gh(**data))).text


# --- what it says -------------------------------------------------------------------------------


def test_a_quiet_week_says_so_in_every_section() -> None:
    email = weekly.render_digest(weekly.collect(NOW, Gh()))
    assert email.subject == "Ubi Ludus, semana de 10/12 a 17/12: nada espera você"
    for words in (
        "Nenhum pull request aberto.",
        "ISSUES ABERTAS\nNenhuma.",
        "FALHANDO AGORA NA MAIN\nNada está falhando na main.",
        "Nada foi mesclado sozinho.",
        "Nenhum recibo de agente na semana.",
    ):
        assert words in email.text


def test_it_asks_for_the_last_seven_days_and_for_main_only() -> None:
    gh = Gh(main_runs={"CI": [main_run(1, "success")]})
    weekly.collect(NOW, gh)
    runs = [c for c in gh.commands if c[1:3] == ["run", "list"] and "--branch" in c]
    assert [gh.option(c, "--workflow") for c in runs] == ["CI"]
    assert {gh.option(c, "--branch") for c in runs} == {"main"}
    assert any(f"merged:>={SINCE}" in c for c in gh.commands)


@pytest.mark.parametrize(
    ("rollup", "words"),
    [
        ([], "sem checks"),
        ([check_run("Tests"), check_run("Skipped", "SKIPPED")], "checks passando"),
        ([check_run("Tests", "", "IN_PROGRESS")], "checks em andamento"),
        (
            [check_run("Tests", "FAILURE"), check_run("Build", "", "QUEUED")],
            "checks com falha: Tests",
        ),
        ([check_run("Tests", "CANCELLED")], "checks com falha: Tests"),
        ([{"context": "deploy", "state": "SUCCESS"}], "checks passando"),
        ([{"context": "deploy", "state": "PENDING"}], "checks em andamento"),
        ([{"context": "deploy", "state": "ERROR"}], "checks com falha: deploy"),
    ],
)
def test_the_checks_of_a_pull_request_are_told_in_a_few_words(
    rollup: list[dict[str, Any]], words: str
) -> None:
    assert weekly.checks(rollup) == words


def test_open_pull_requests_and_alerts_are_what_waits_for_the_owner() -> None:
    issue = {
        "number": 9,
        "title": "Daily pipeline failed",
        "url": f"{REPO}/issues/9",
        "createdAt": "2026-12-14T12:00:00Z",
    }
    text = text_of(
        open=[pull(2, isDraft=True), pull(1, [check_run("Tests")])],
        issues={"pipeline-failure": [issue]},
    )
    assert "3 itens esperam você" in text
    assert "#1 Change 1 (aberto em 15/12; checks passando)" in text
    assert "#2 Change 2 (rascunho, aberto em 15/12; sem checks)" in text
    assert text.index("#1 Change") < text.index("#2 Change")
    assert "#9 Daily pipeline failed (a execução diária falhou; aberta em 14/12)" in text
    assert f"  {REPO}/issues/9" in text


def test_the_three_alert_labels_are_the_ones_looked_for() -> None:
    gh = Gh()
    weekly.collect(NOW, gh)
    asked = [gh.option(c, "--label") for c in gh.commands if c[1:3] == ["issue", "list"]]
    assert asked == ["pipeline-failure", "browser-matrix-failure", "review"]


def test_only_what_is_still_failing_on_main_is_listed() -> None:
    text = text_of(
        main_runs={
            "CI": [main_run(2, "success"), main_run(1)],  # fixed since: not listed
            "Browser matrix": [main_run(4, "skipped"), main_run(3)],  # the skipped says nothing
            "Daily pipeline": [main_run(6, "", "in_progress"), main_run(5)],  # one not finished
            "Never ran on main": [],
        },
        extra_workflows=[{"id": "off", "name": "Switched off", "state": "disabled_manually"}],
    )
    assert "2 workflows estão falhando na main" in text
    url = f"{REPO}/actions/runs/3"
    assert f"- Browser matrix: a última execução na main falhou em 16/12\n  {url}" in text
    assert "- Daily pipeline: a última execução na main falhou" in text
    assert "CI: a última" not in text and "Switched off" not in text
    assert "A consulta parou" not in text


# --- a weekly review that asks nothing ----------------------------------------------------------


def test_a_review_with_nothing_to_do_is_listed_but_does_not_wait_for_the_owner() -> None:
    email = weekly.render_digest(
        weekly.collect(NOW, Gh(issues={"review": [review_issue(review_body())]}))
    )
    assert email.subject.endswith(": nada espera você")
    assert "Nada espera você." in email.text
    assert f"(revisão semanal; nada a fazer: {weekly.NOTHING_TO_DO}; aberta em 24/12)" in email.text


def test_a_review_with_unknown_matches_asks_for_action_and_counts() -> None:
    email = weekly.render_digest(
        weekly.collect(NOW, Gh(issues={"review": [review_issue(review_body(unknown=2))]}))
    )
    assert email.subject.endswith(": 1 item espera você")
    assert "pede ação: 2 jogos sem canal e 0 regras vencidas sem substituta" in email.text


def test_a_review_with_rules_that_ended_for_good_asks_for_action() -> None:
    body = "- Upcoming matches of your teams: **3** (3 from rules, **0 unknown**)\n" + (
        "- Rights rules that ended with nothing to replace them: **3**\n"
    )
    text = text_of(issues={"review": [review_issue(body)]})
    assert "pede ação: 0 jogos sem canal e 3 regras vencidas sem substituta" in text


def test_a_review_that_cannot_be_read_waits_for_the_owner_to_be_safe() -> None:
    text = text_of(issues={"review": [review_issue("something else")]})
    assert "1 item espera você" in text and "não consegui ler o resumo" in text


def test_the_actions_come_before_the_things_to_read() -> None:
    issues = {"review": [review_issue(review_body(), 1)], "pipeline-failure": [review_issue("", 2)]}
    text = text_of(issues=issues)
    assert text.index("#2 ") < text.index("#1 ")


def test_only_what_the_workflow_token_merged_counts_as_merged_by_itself() -> None:
    def merged(number: int, login: str) -> Any:
        return {**pull(number), "mergedAt": "2026-12-16T12:00:00Z", "mergedBy": {"login": login}}

    text = text_of(merged=[merged(5, "app/github-actions"), merged(6, "owner")])
    assert "#5 Change 5 (16/12)" in text and "#6" not in text
    assert "1 pull request foi mesclado sem você." in text


def test_a_long_list_is_cut_and_a_full_query_is_said() -> None:
    text = text_of(open=[pull(number) for number in range(1, weekly.LIMIT + 1)])
    assert f"- e mais {weekly.LIMIT - weekly.MAX_ITEMS}" in text
    assert "#21 " not in text
    assert f"A consulta parou em {weekly.LIMIT} resultados" in text


# --- what the agents used -----------------------------------------------------------------------


def test_the_receipts_are_added_up_by_model() -> None:
    text = text_of(
        agent_runs=[{"databaseId": n, "event": "workflow_run"} for n in (11, 12, 13)],
        # The same name twice, in two runs: it happens when a run is diagnosed twice.
        artifacts=[artifact(1, 11), artifact(2, 12), artifact(3, 13, "agent-receipt-1-h")],
        receipts={
            (11, "agent-receipt-1-m"): receipt(),
            (12, "agent-receipt-1-m"): receipt(outcome="error", turns=2),
            (13, "agent-receipt-1-h"): receipt(model="claude-haiku-5-5", api_price_usd=0.01),
        },
    )
    assert (
        "- claude-sonnet-5-5: 2 execuções (1 sem sucesso), 12 turnos, 4.000 tokens de entrada "
        "(3.000 do cache), 600 de saída, US$ 0,50 a preço de API"
    ) in text
    assert "- claude-haiku-5-5: 1 execução, 10 turnos" in text
    assert "- Total: 3 execuções (1 sem sucesso), 22 turnos, 6.000 tokens" in text
    assert "não é cobrado" in text


def test_only_receipts_of_the_agent_workflow_are_believed() -> None:
    gh = Gh(
        agent_runs=[
            {"databaseId": 11, "event": "workflow_dispatch"},
            {"databaseId": 12, "event": "pull_request"},  # a workflow changed by a pull request
        ],
        artifacts=[
            artifact(1, 12),
            artifact(2, 99),  # another workflow
            artifact(3, 11, "site-data"),
            artifact(4, 11, expired=True),
        ],
    )
    text = weekly.render_digest(weekly.collect(NOW, gh)).text
    assert "Nenhum recibo de agente na semana." in text
    assert not [c for c in gh.commands if c[1:3] == ["run", "download"]]


@pytest.mark.parametrize("content", [None, "not json", "[]", '{"turns": "many"}'])
def test_a_receipt_that_cannot_be_read_is_counted_and_the_rest_is_sent(content: str | None) -> None:
    text = text_of(
        agent_runs=[{"databaseId": 11, "event": "workflow_run"}],
        artifacts=[artifact(1, 11), artifact(2, 11, "agent-receipt-2-m")],
        receipts={(11, "agent-receipt-1-m"): content, (11, "agent-receipt-2-m"): receipt()},
    )
    assert "Recibos que não puderam ser lidos: 1." in text
    assert "claude-sonnet-5-5: 1 execução" in text


# --- text from outside --------------------------------------------------------------------------


def test_a_hostile_title_is_text_and_only_github_is_linked() -> None:
    hostile = '<img src=x onerror=alert(1)>\n::add-mask::x\u2028Bcc: "them"'
    email = weekly.render_digest(
        weekly.collect(NOW, Gh(open=[pull(1, title=hostile, url="https://evil.example/")]))
    )
    assert "<img" not in email.html and "&lt;img" in email.html
    assert "evil.example" not in email.text + email.html
    # On a log, a line that starts with :: is a command to the runner.
    assert not [line for line in email.text.splitlines() if line.startswith("::")]
    assert len(weekly.clean("a" * 500)) == 160


def test_a_link_into_github_is_a_link() -> None:
    email = weekly.render_digest(weekly.collect(NOW, Gh(open=[pull(1)])))
    assert f'<a href="{REPO}/pull/1">#1 Change 1' in email.html


# --- sending ------------------------------------------------------------------------------------


class Smtp:
    sent: list[EmailMessage] = []

    def __init__(self, *args: object, **kwargs: object) -> None:
        pass

    def __enter__(self) -> Smtp:
        return self

    def __exit__(self, *args: object) -> None:
        pass

    def starttls(self, **kwargs: object) -> None:
        pass

    def login(self, user: str, password: str) -> None:
        pass

    def send_message(self, message: EmailMessage) -> None:
        Smtp.sent.append(message)


@pytest.fixture(autouse=True)
def no_real_mail(monkeypatch: pytest.MonkeyPatch) -> None:
    Smtp.sent = []
    monkeypatch.setattr(smtplib, "SMTP", Smtp)
    monkeypatch.setattr(smtplib, "SMTP_SSL", Smtp)


def test_it_is_sent_through_the_same_smtp_code_as_the_morning_e_mail() -> None:
    weekly.send_digest(now=NOW, dry_run=False, environ=ENV, run=Gh())
    [message] = Smtp.sent
    assert message["To"] == "to@example.org"
    assert message["Subject"].startswith("Ubi Ludus, semana de")


def test_a_dry_run_needs_no_secret_and_sends_nothing() -> None:
    weekly.send_digest(now=NOW, dry_run=True, environ={}, run=Gh())
    assert Smtp.sent == []


def test_a_missing_secret_is_said_before_github_is_asked() -> None:
    gh = Gh()
    with pytest.raises(EmailConfigError, match="EMAIL_TO"):
        weekly.send_digest(now=NOW, dry_run=False, environ={**ENV, "EMAIL_TO": ""}, run=gh)
    assert gh.commands == []


def test_the_command_prints_a_dry_run_and_reports_a_missing_secret(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    real = weekly.send_digest
    monkeypatch.setattr(weekly, "load_env_file", lambda: None)
    monkeypatch.setattr(weekly, "send_digest", lambda **kw: real(**{**kw, "run": Gh()}))
    for name in ENV:
        monkeypatch.delenv(name, raising=False)
    assert weekly.main(["--dry-run"]) == 0
    output = capsys.readouterr().out
    assert "Nenhum pull request aberto." in output and "nothing was sent" in output
    assert weekly.main([]) == 1
    assert "Missing secret(s)" in capsys.readouterr().err
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    assert weekly.main([]) == 0
    assert capsys.readouterr().out == "E-mail sent.\n" and len(Smtp.sent) == 1


# --- the workflow -------------------------------------------------------------------------------

WORKFLOW: dict[Any, Any] = yaml.safe_load(
    (ROOT / ".github" / "workflows" / "weekly-digest.yml").read_text(encoding="utf-8")
)


def test_it_runs_weekly_and_a_run_by_hand_only_prints_unless_asked() -> None:
    triggers = WORKFLOW[True]
    [schedule] = triggers["schedule"]
    assert schedule["cron"].split()[2:] == ["*", "*", "4"]  # Thursdays
    assert triggers["workflow_dispatch"]["inputs"]["dry_run"]["default"] is True


def test_the_e_mail_switch_stops_it_but_not_a_dry_run() -> None:
    assert WORKFLOW["jobs"]["digest"]["if"] == "inputs.dry_run || vars.EMAIL_ENABLED != 'false'"


def test_it_can_only_read_and_only_the_sending_step_gets_the_mail_secrets() -> None:
    job = WORKFLOW["jobs"]["digest"]
    assert set(job["permissions"].values()) == {"read"}
    assert "secrets." not in str(job.get("env", {}))
    [send] = [s for s in job["steps"] if "secrets." in str(s)]
    assert send["if"] == "${{ !inputs.dry_run }}"
    assert set(ENV) <= set(send["env"])
    assert send["run"] == "python -m ubi_ludus.email.weekly"
    [dry] = [s for s in job["steps"] if "--dry-run" in str(s.get("run", ""))]
    assert dry["if"] == "inputs.dry_run"
    assert "claude" not in str(job).lower()  # plain code, no AI call
