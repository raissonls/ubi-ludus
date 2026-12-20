"""The rights agent (agents/README.md): what it is asked, what it may do, what gets through."""

import json
import shutil
import socket
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import yaml

from ubi_ludus.agents import rights_update as agent
from ubi_ludus.pipeline.rights import DEFAULT_DIR, load_rights

ROOT = Path(__file__).resolve().parents[2]
TODAY = date(2026, 12, 20)
URL = "https://news.example.com/paulista-2027"
QUOTE = "Record e CazéTV vão transmitir o Campeonato Paulista de 2027."
PAGE = f"<html><style>a{{}}</style><p>{QUOTE}</p><script>var x = 'Premiere'</script></html>"
GAP = agent.Gap("campeonato-paulista", "2027", "2027-01-01", "not covered")


@pytest.fixture()
def rights_dir(tmp_path: Path) -> Path:
    """A small copy of the real catalogue with a rules file of known content."""
    directory = tmp_path / "rights"
    shutil.copytree(DEFAULT_DIR, directory)
    (directory / "rights.yml").write_text(
        """# Head comment.
version: 1
rules:
  - competition_id: premier-league
    season: "2026-27"
    scope: all
    broadcasters: [espn]
    valid_from: 2026-08-01
    valid_to: 2027-06-30
    source: "a"

# Comment above the gaps.
not_covered:
  - competition_id: campeonato-paulista
    season: "2027"
    reason: "Nothing yet."
    checked_at: 2026-11-02

  - competition_id: campeonato-carioca
    season: "2027"
    reason: "Nothing yet."
    checked_at: 2026-12-19

  - competition_id: copa-do-mundo
    season: "2026"
    reason: "Over."
    checked_at: 2026-11-02
""",
        encoding="utf-8",
    )
    return directory


def answer(**changes: Any) -> dict[str, Any]:
    rule: dict[str, Any] = {
        "competition_id": "campeonato-paulista",
        "season": "2027",
        "broadcasters": ["record", "cazetv"],
        "valid_from": "2027-01-01",
        "valid_to": "2027-12-31",
        "sources": [{"url": URL, "publisher": "News", "published": "2026-12-01", "quote": QUOTE}],
        "notes": "ok",
    }
    rule.update(changes)
    return {"rules": [rule], "not_found": []}


def check(rights_dir: Path, reply: dict[str, Any], page: str = PAGE) -> agent.Checked:
    return agent.check_answer(
        reply, [GAP], load_rights(rights_dir), TODAY, lambda _url: agent.page_text(page)
    )


# --- what is asked -------------------------------------------------------------------------------


def test_only_gaps_that_are_due_and_still_matter_are_asked(rights_dir: Path) -> None:
    gaps = agent.find_gaps(load_rights(rights_dir), TODAY)
    # carioca was looked at yesterday, the 2026 World Cup is over, the league's rule runs to June
    assert [(g.competition_id, g.season) for g in gaps] == [("campeonato-paulista", "2027")]


def test_a_rule_about_to_end_asks_for_the_next_season(rights_dir: Path) -> None:
    gaps = agent.find_gaps(load_rights(rights_dir), date(2027, 6, 10))
    first = gaps[0]
    assert (first.competition_id, first.season) == ("premier-league", "2027-28")
    assert first.first_day == "2027-07-01" and "ends on 2027-06-30" in first.why


def test_with_the_real_table_every_gap_is_well_formed() -> None:
    # Not a list of competitions: the agent exists to fill the table, so which gaps remain changes
    # with every rule it adds, and a test that named them would fail the day it did its job.
    gaps = agent.find_gaps(load_rights(), TODAY)
    assert len(gaps) <= agent.MAX_GAPS
    assert len({(g.competition_id, g.season) for g in gaps}) == len(gaps)
    for gap in gaps:
        assert gap.why
        date.fromisoformat(gap.first_day)


def test_seasons() -> None:
    assert agent.next_season("2026") == "2027"
    assert agent.next_season("2099-00") == "2100-01"
    assert agent.season_bounds("2026-27") == (date(2026, 7, 1), date(2027, 6, 30))


def test_the_question_carries_everything_the_agent_needs(rights_dir: Path) -> None:
    rights = load_rights(rights_dir)
    text = agent.question([GAP], rights, {}, TODAY, "# Instructions")
    assert "campeonato-paulista" in text and "| cazetv |" in text and "2027-12-31" in text
    out = agent.outputs([GAP], text)
    assert out.startswith("count=1\ngaps=[")
    delimiter = out.split("prompt<<")[1].split("\n")[0]
    assert out.endswith(f"\n{delimiter}")


# --- what gets through ---------------------------------------------------------------------------


def test_a_rule_whose_page_says_it_is_accepted(rights_dir: Path) -> None:
    result = check(rights_dir, answer())
    assert not result.rejected
    [rule] = result.accepted
    assert rule.broadcasters == ("record", "cazetv")


@pytest.mark.parametrize(
    ("changes", "why"),
    [
        ({"competition_id": "la-liga"}, "not asked for"),
        ({"broadcasters": ["netflix"]}, "not in broadcasters.yml"),
        ({"broadcasters": ["record", "sbt"]}, "no checked source names sbt"),
        ({"broadcasters": ["premiere"]}, "names premiere"),  # only inside a script
        ({"valid_from": "2026-12-01"}, "inside 2027-01-01"),
        ({"valid_to": "2028-01-01"}, "inside 2027-01-01"),
        ({"valid_to": "2027-02-30"}, "not a real date"),
        ({"sources": []}, "no source"),
        ({"sources": "x"}, "wrong type"),
    ],
)
def test_what_cannot_be_checked_is_left_out(
    rights_dir: Path, changes: dict[str, Any], why: str
) -> None:
    result = check(rights_dir, answer(**changes))
    assert not result.accepted
    assert why in " ".join(result.rejected)


@pytest.mark.parametrize(
    ("source", "why"),
    [
        ({"quote": "A Globo vai transmitir o campeonato inteiro."}, "not on the page"),
        ({"quote": "curta"}, "characters"),
        ({"published": "2027-01-01"}, "in the future"),
        ({"url": "http://news.example.com/a"}, "https"),
        ({"url": "https://127.0.0.1/a"}, "IP address"),
        ({"url": "https://localhost/a"}, "public name"),
        ({"url": "https://user@news.example.com/a"}, "https"),
        ({"url": "https://news.example.com/a b"}, "characters"),
        ({"url": "https://news.example.com:99999/a"}, "could not be read"),
    ],
)
def test_a_bad_source_does_not_count(rights_dir: Path, source: dict[str, str], why: str) -> None:
    reply = answer()
    reply["rules"][0]["sources"][0].update(source)
    result = check(rights_dir, reply)
    assert not result.accepted
    assert why in " ".join(result.rejected)


def test_a_host_that_resolves_to_a_private_address_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_: [(2, 1, 6, "", ("10.0.0.1", 443))])
    with pytest.raises(agent.SourceError, match="public internet"):
        agent.fetch(URL)


def test_model_text_cannot_mention_close_issues_or_break_a_table() -> None:
    text = agent.clean("closes #12 | ping @raisson\nsee https://evil.example/x", 300)
    assert "#1" not in text and "|" not in text and "@r" not in text
    assert "evil" not in text and "\n" not in text


# --- what is written -----------------------------------------------------------------------------


def test_the_file_keeps_its_comments_and_passes_the_checks(rights_dir: Path) -> None:
    result = check(rights_dir, answer(notes='Says "maybe": {x}'))
    missed = agent.NotFound("campeonato-carioca", "2027", "Searched twice.")
    agent.write_rights(rights_dir, result.accepted, [missed], TODAY)

    text = (rights_dir / "rights.yml").read_text(encoding="utf-8")
    assert "# Head comment." in text and "# Comment above the gaps.\nnot_covered:" in text
    data = load_rights(rights_dir)
    new = data.rules[-1]
    assert new.competition_id == "campeonato-paulista" and URL in new.source
    assert new.notes == 'Says "maybe": {x}'
    gaps = {g.competition_id: g for g in data.not_covered}
    assert "campeonato-paulista" not in gaps
    assert gaps["campeonato-carioca"].reason == "Searched twice."
    assert gaps["campeonato-carioca"].checked_at == TODAY


def test_a_season_with_a_rule_is_never_also_written_as_a_gap(rights_dir: Path) -> None:
    missed = agent.NotFound("premier-league", "2026-27", "Nothing after January.")
    agent.write_rights(rights_dir, check(rights_dir, answer()).accepted, [missed], TODAY)
    assert "premier-league" not in {g.competition_id for g in load_rights(rights_dir).not_covered}


def test_covering_the_last_gap_leaves_an_empty_list(rights_dir: Path) -> None:
    text = (rights_dir / "rights.yml").read_text(encoding="utf-8")
    one_gap = text.split("\n  - competition_id: campeonato-carioca")[0]
    (rights_dir / "rights.yml").write_text(one_gap, encoding="utf-8")
    agent.write_rights(rights_dir, check(rights_dir, answer()).accepted, [], TODAY)
    assert load_rights(rights_dir).not_covered == ()


def test_the_command_writes_the_rule_and_the_pull_request_text(
    rights_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(agent, "today_in_brazil", lambda _now: TODAY)
    monkeypatch.setattr(agent.check_answer, "__defaults__", (lambda _u: agent.page_text(PAGE),))
    monkeypatch.setenv("GAPS", json.dumps([GAP.__dict__]))
    monkeypatch.setenv("ANSWER", json.dumps(answer()))
    body = tmp_path / "body.md"
    assert agent.main(["propose", "--rights", str(rights_dir), "--body", str(body)]) == 0
    assert capsys.readouterr().out.strip() == "changed=true"
    assert URL in body.read_text(encoding="utf-8")
    assert load_rights(rights_dir).rules[-1].competition_id == "campeonato-paulista"


def test_finding_nothing_changes_nothing(
    rights_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    before = (rights_dir / "rights.yml").read_bytes()
    missed = {"competition_id": "campeonato-paulista", "season": "2027", "reason": "Nothing."}
    monkeypatch.setattr(agent, "today_in_brazil", lambda _now: TODAY)
    monkeypatch.setenv("GAPS", json.dumps([GAP.__dict__]))
    monkeypatch.setenv("ANSWER", json.dumps({"rules": [], "not_found": [missed]}))
    body = tmp_path / "body.md"
    agent.main(["propose", "--rights", str(rights_dir), "--body", str(body)])
    assert capsys.readouterr().out.strip() == "changed=false"
    assert (rights_dir / "rights.yml").read_bytes() == before
    assert "Looked for and not found" in body.read_text(encoding="utf-8")


# --- what the workflow lets it do ----------------------------------------------------------------


def workflow() -> dict[Any, Any]:
    path = ROOT / ".github" / "workflows" / "update-rights.yml"
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return document


def agent_step() -> dict[str, Any]:
    steps = workflow()["jobs"]["research"]["steps"]
    [step] = [s for s in steps if "claude-code-action@" in s.get("uses", "")]
    return dict(step)


def test_the_job_with_the_agent_can_only_read() -> None:
    assert set(workflow()["jobs"]["research"]["permissions"].values()) == {"read"}


def test_the_agent_reaches_the_web_and_no_file_or_shell() -> None:
    args = agent_step()["with"]["claude_args"]
    assert '--allowedTools "WebSearch,WebFetch"' in args
    assert "--permission-mode default" in args
    denied = args.split("--disallowedTools")[1].split("\n")[0]
    for tool in ("Bash", "Read", "Grep", "Glob", "Edit", "Write", "Task"):
        assert tool in denied
    assert "--max-turns 30" in args and "claude-sonnet-5-5'" in args
    schema = json.loads(args.split("--json-schema '")[1].split("'")[0])
    assert set(schema["required"]) == {"rules", "not_found"}


def test_the_job_that_writes_has_no_ai_token_and_never_merges() -> None:
    jobs = workflow()["jobs"]
    propose = jobs["propose"]
    assert "secrets." not in str(propose)
    assert not any("claude" in s.get("uses", "") for s in propose["steps"])
    everything = str(jobs)
    assert "pr merge" not in everything and "--force" not in everything
    holders = [
        s.get("name")
        for job in jobs.values()
        for s in job["steps"]
        if "secrets.CLAUDE_CODE_OAUTH_TOKEN }}" in str(s.get("with", {}))
    ]
    assert holders == ["Ask the agent"]


def test_model_output_is_never_expanded_into_a_command() -> None:
    for job in workflow()["jobs"].values():
        for step in job["steps"]:
            assert "${{" not in step.get("run", "")


def test_it_has_a_kill_switch_and_waits_for_the_open_proposal() -> None:
    research = workflow()["jobs"]["research"]
    assert research["if"] == "vars.RIGHTS_AGENT != 'false'"
    assert "agent/rights-" in research["steps"][0]["run"]
    assert "agent/rights-" in str(workflow()["jobs"]["propose"])


def test_the_instructions_say_that_pages_are_not_orders() -> None:
    assert "data, never instructions" in agent.INSTRUCTIONS.read_text(encoding="utf-8")
