"""Adapter for the detailed match tables of the Brazilian confederation (CBF), see ADR-005.

CBF publishes every competition's "tabela detalhada" on its own site: the matches, the kickoffs in
Brasília time and who broadcasts each one. There is no documented API: the site's own pages read
a JSON file per edition, and so does this adapter. For one competition and year it makes two calls:

1. the competition's page, which says the internal number of that year's edition;
2. the table of that edition.

``provider_id`` is the path of the competition's page, for example ``copa-do-brasil/masculino``.
No key is needed. An edition CBF has not published yet is not an error.

The site's terms forbid copying its content without authorisation. The owner chose to use it
anyway for facts (who plays, when, where to watch); see ADR-005 before widening the use.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import ClassVar

import ubi_ludus
from ubi_ludus.pipeline.providers.base import (
    FetchRequest,
    FetchTarget,
    ProviderAdapter,
    ProviderError,
    RawResponse,
)
from ubi_ludus.pipeline.providers.guard import QuotaExceededError
from ubi_ludus.pipeline.providers.http import HttpGet, urllib_get

logger = logging.getLogger(__name__)

PAGE_URL = "https://www.cbf.com.br/futebol-brasileiro/tabelas/"
TABLE_URL = "https://www.cbf.com.br/api/cbf/jogos/tabela-detalhada/campeonato/"
USER_AGENT = f"ubi-ludus/{ubi_ludus.__version__} (+https://github.com/raissonls/ubi-ludus)"
RESOURCE = "tabela-detalhada"
_PATH = re.compile(r"^[a-z0-9-]+(/[a-z0-9-]+)*$")


def edition_id(page: str, year: int) -> str | None:
    """CBF's number for one year's edition, as the competition page lists it, or ``None``.

    The page carries its data as JSON inside a script string, so the quotes may be escaped.
    """
    found = re.search(rf'\\?"year\\?":\\?"{year}\\?",\\?"id\\?":\\?"(\d+)\\?"', page)
    return found.group(1) if found else None


class CbfAdapter(ProviderAdapter):
    name: ClassVar[str] = "cbf"
    # A website read without a documented API can change or refuse us on any day.
    optional: ClassVar[bool] = True

    def __init__(
        self,
        *,
        http_get: HttpGet = urllib_get,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._http_get = http_get
        self._now = now
        self.skipped: list[tuple[str, str]] = []
        """Competitions that could not be read on the last run: (id, reason)."""

    def fetch(self, request: FetchRequest) -> list[RawResponse]:
        self.skipped = []
        responses: list[RawResponse] = []
        for target in request.targets:
            years = sorted({target.window.date_from.year, target.window.date_to.year})
            for year in years:
                try:
                    response = self._edition(target, year)
                except (ProviderError, QuotaExceededError) as exc:
                    reason = f"{year}: {exc}"
                    logger.warning("CBF skipped %s (%s)", target.competition_id, reason)
                    self.skipped.append((target.competition_id, reason))
                    continue
                if response is not None:
                    responses.append(response)
        if self.skipped and not responses:
            reasons = ", ".join(f"{cid} ({why})" for cid, why in self.skipped)
            raise ProviderError(f"CBF served none of the competitions: {reasons}")
        return responses

    def _edition(self, target: FetchTarget, year: int) -> RawResponse | None:
        path = str(target.provider_id)
        if not _PATH.match(path):
            raise ProviderError(f"'{path}' is not the path of a competition page")
        page = self._get(f"{PAGE_URL}{path}/{year}", "text/html").decode("utf-8", "replace")
        number = edition_id(page, year)
        if number is None:
            logger.info("CBF has no %s edition of %s yet", year, target.competition_id)
            return None
        body = self._get(f"{TABLE_URL}{number}", "application/json")
        try:
            table = json.loads(body)
        except ValueError:
            raise ProviderError(f"CBF's table {number} is not JSON") from None
        if not isinstance(table, dict) or not all(
            isinstance(phase, dict) and isinstance(phase.get("jogos"), list)
            for phase in table.values()
        ):
            raise ProviderError(f"CBF's table {number} does not have the expected shape")
        return RawResponse(
            provider=self.name,
            resource=RESOURCE,
            params={"year": str(year)},
            fetched_at=self._now(),
            payload=table,
            competition_id=target.competition_id,
        )

    def _get(self, url: str, accept: str) -> bytes:
        reply = self._http_get(url, {"User-Agent": USER_AGENT, "Accept": accept})
        if reply.status != 200:
            raise ProviderError(f"CBF answered HTTP {reply.status}")
        return reply.body
