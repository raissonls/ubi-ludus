"""The CBF adapter against hand-written answers: no network, nothing recorded from CBF."""

import json
from collections.abc import Mapping
from datetime import UTC, date, datetime
from typing import Any

import pytest

from ubi_ludus.pipeline.providers.base import FetchRequest, FetchTarget, ProviderError
from ubi_ludus.pipeline.providers.cbf import CbfAdapter, edition_id
from ubi_ludus.pipeline.providers.http import HttpResponse
from ubi_ludus.pipeline.window import DateWindow

# The page carries its data inside a script string, so its quotes are escaped.
PAGE = r'<script>"[{\"year\":\"2026\",\"id\":\"111\"},{\"year\":\"2027\",\"id\":\"222\"}]"</script>'
TABLE = {"1ª Fase": {"tipo": "eliminacao", "jogos": []}}
NOW = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)


class Site:
    def __init__(self, table: Any = TABLE, status: int = 200) -> None:
        self.table = table
        self.status = status
        self.calls: list[str] = []

    def __call__(self, url: str, headers: Mapping[str, str]) -> HttpResponse:
        self.calls.append(url)
        assert headers["User-Agent"].startswith("ubi-ludus/")
        if "/api/" in url:
            body = self.table if isinstance(self.table, bytes) else json.dumps(self.table).encode()
        else:
            body = PAGE.encode()
        return HttpResponse(self.status, {}, body)


def request(first: date, last: date, path: str = "copa-do-brasil/masculino") -> FetchRequest:
    target = FetchTarget("copa-do-brasil", path, DateWindow(first, last))
    return FetchRequest("cbf", (target,), first)


def test_the_edition_number_is_read_from_the_page_for_its_year() -> None:
    assert edition_id(PAGE, 2027) == "222"
    assert edition_id('{"year":"2026","id":"7"}', 2026) == "7"
    assert edition_id(PAGE, 2028) is None


def test_a_window_over_new_year_reads_both_editions() -> None:
    site = Site()
    adapter = CbfAdapter(http_get=site, now=lambda: NOW)
    responses = adapter.fetch(request(date(2026, 12, 25), date(2027, 1, 8)))
    assert [r.params for r in responses] == [{"year": "2026"}, {"year": "2027"}]
    assert [r.competition_id for r in responses] == ["copa-do-brasil"] * 2
    assert responses[0].payload == TABLE and responses[0].fetched_at == NOW
    assert [url.rsplit("/", 2)[-2:] for url in site.calls] == [
        ["masculino", "2026"],
        ["campeonato", "111"],
        ["masculino", "2027"],
        ["campeonato", "222"],
    ]


def test_an_edition_not_published_yet_is_not_an_error() -> None:
    site = Site()
    assert CbfAdapter(http_get=site).fetch(request(date(2028, 1, 1), date(2028, 1, 15))) == []
    assert len(site.calls) == 1


@pytest.mark.parametrize(
    "site",
    [Site(status=403), Site(table=b"<html>"), Site(table={"erro": "x"}), Site(table=[])],
    ids=["refused", "not-json", "other-shape", "not-an-object"],
)
def test_a_site_that_refuses_or_changed_fails_the_provider(site: Site) -> None:
    adapter = CbfAdapter(http_get=site)
    with pytest.raises(ProviderError, match="CBF served none"):
        adapter.fetch(request(date(2027, 1, 1), date(2027, 1, 15)))
    assert adapter.skipped[0][0] == "copa-do-brasil"


def test_a_provider_id_cannot_leave_the_tables_address() -> None:
    site = Site()
    with pytest.raises(ProviderError, match="not the path"):
        CbfAdapter(http_get=site).fetch(
            request(date(2027, 1, 1), date(2027, 1, 15), path="../../x?y=1")
        )
    assert site.calls == []


def test_the_provider_is_optional() -> None:
    assert CbfAdapter.optional
