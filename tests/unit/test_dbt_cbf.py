"""CBF's tables go through dbt (ADR-005): matches, broadcasters and the clubs they bring.

One build, shared: every dbt build takes seconds. The matches are made up.
"""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from dbt_helpers import FIXTURES, NOW, TODAY, override, query, response, rights_with, rule

from ubi_ludus.pipeline import config
from ubi_ludus.pipeline.dbt_runner import run_dbt
from ubi_ludus.pipeline.providers.base import RawResponse
from ubi_ludus.pipeline.warehouse import (
    connect,
    load_competitions,
    load_previous_matches,
    load_provider_responses,
    load_rights_tables,
    load_teams,
)

pytestmark = pytest.mark.dbt


def game(
    number: int,
    home: str,
    away: str,
    transmission: str,
    day: str = "04/11/2026",
    hour: str = "21:30",
    states: tuple[str, str] = ("SP", "RJ"),
) -> dict[str, Any]:
    return {
        "ref_jogo": str(number),
        "rodada": "33",
        "data": f" {day}",
        "hora": hour,
        "transmissao": transmission,
        "mandante": {"nome": home, "uf": states[0]},
        "visitante": {"nome": away, "uf": states[1]},
    }


def table(competition_id: str, phase: str, kind: str, *games: dict[str, Any]) -> RawResponse:
    return RawResponse(
        provider="cbf",
        resource="tabela-detalhada",
        params={"year": "2026"},
        fetched_at=datetime(2026, 11, 2, 9, tzinfo=UTC),
        payload={phase: {"tipo": kind, "jogos": list(games)}},
        competition_id=competition_id,
    )


@pytest.fixture(scope="module")
def database(tmp_path_factory: pytest.TempPathFactory) -> Path:
    tmp_path = tmp_path_factory.mktemp("cbf")
    serie_a = {
        "matches": [
            {
                "id": 1,
                "utcDate": "2026-11-05T00:30:00Z",
                "status": "TIMED",
                "matchday": 33,
                "stage": "REGULAR_SEASON",
                "season": {"startDate": "2026-01-28", "endDate": "2026-12-06"},
                "homeTeam": {"name": "SE Palmeiras"},
                "awayTeam": {"name": "CR Flamengo"},
            }
        ]
    }
    responses = [
        response("brasileirao-serie-a", serie_a),
        # The same match as football-data.org's, with who broadcasts it.
        table(
            "brasileirao-serie-a",
            "Fase Única",
            "pontos",
            game(1, "Palmeiras", "Flamengo", "Premiere, YouTube / Cazé TV, Canal Novo"),
        ),
        table(
            "copa-do-brasil",
            "1ª Fase",
            "eliminacao",
            game(10, "Clube Novo S.A.F.", "Outro Novo - SAF", "CBF TV", states=("TO", "MT")),
            # A namesake from another state is another club.
            game(11, "Fluminense", "Palmeiras", "", states=("PI", "SP")),
            game(12, "A definir", "Flamengo", "Amazon Prime", states=("", "RJ")),
            game(13, "Sem Data", "Flamengo", "Globo", day="", hour=""),
        ),
    ]
    rights = rights_with(
        rule("copa-do-brasil", "all", ["globo", "sportv"]),
        rule("brasileirao-serie-a", "all", ["globo", "sportv"]),
        overrides=(override("cbf-12", "add", ["sportv"]),),
    )
    database = tmp_path / "warehouse.duckdb"
    con = connect(database)
    load_teams(con, FIXTURES / "teams.yml")
    load_competitions(con, config.load_competitions())
    load_provider_responses(con, responses)
    load_previous_matches(con, None)
    load_rights_tables(con, rights)
    con.close()
    run_dbt(database, work_dir=tmp_path / "dbt-work", run_at=NOW, today=TODAY)
    return database


def broadcasts(database: Path, match_id: str) -> list[tuple[Any, ...]]:
    return query(
        database,
        "select broadcaster_id, confidence, source from int_broadcasts "  # noqa: S608
        f"where match_id = '{match_id}' order by broadcaster_id",
    )


def test_a_match_both_know_is_published_once_with_cbfs_broadcasters(database: Path) -> None:
    ids = query(database, "select id from matches where competition_id = 'brasileirao-serie-a'")
    assert ids == [("football-data-1",)]
    # CBF's list replaces the rule: "may" gives way to "does".
    assert broadcasts(database, "football-data-1") == [
        ("cazetv", "confirmed", "provider"),
        ("premiere", "confirmed", "provider"),
    ]


def test_a_word_we_cannot_read_is_reported(database: Path) -> None:
    assert query(
        database,
        "select provider_word from int_provider_broadcasts where broadcaster_id is null",
    ) == [("Canal Novo",)]


def test_a_cup_match_has_its_round_kickoff_and_new_clubs(database: Path) -> None:
    assert query(
        database,
        "select round, kickoff_utc, home_team_id, away_team_id from matches where id = 'cbf-10'",
    ) == [("fase-1", "2026-11-05T00:30:00Z", "cbf-clube-novo-to", "cbf-outro-novo-mt")]
    assert query(database, "select name, country from teams where id = 'cbf-clube-novo-to'") == [
        ("Clube Novo", "BR")
    ]


def test_a_namesake_from_another_state_is_another_club(database: Path) -> None:
    assert query(
        database, "select home_team_id, away_team_id from matches where id = 'cbf-11'"
    ) == [("cbf-fluminense-pi", "palmeiras")]


def test_a_match_cbf_names_nobody_for_keeps_the_rule(database: Path) -> None:
    assert broadcasts(database, "cbf-11") == [
        ("globo", "rule", "rights_rule"),
        ("sportv", "rule", "rights_rule"),
    ]


def test_an_override_still_wins_over_cbf(database: Path) -> None:
    assert broadcasts(database, "cbf-12") == [
        ("prime-video", "confirmed", "provider"),
        ("sportv", "confirmed", "override"),
    ]


def test_a_side_not_decided_has_no_team_and_a_match_with_no_date_waits(database: Path) -> None:
    assert query(database, "select home_team_id from matches where id = 'cbf-12'") == [(None,)]
    assert query(database, "select id from matches where id = 'cbf-13'") == []
