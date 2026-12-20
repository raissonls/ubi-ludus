"""The plain code on both sides of the rights agent (agents/README.md).

The agent only searches the web and answers. This module does the rest, the same way every time:

``gaps``     before the agent: finds the rules that are ending or missing and writes the question.
``propose``  after the agent, in a job with no AI token: checks every proposed rule (schema,
             catalogue, dates, and that the pages it cites really say what it claims), writes the
             ones that pass into ``data/rights/rights.yml`` and writes the pull request text.

Usage (CI)::

    python -m ubi_ludus.agents.rights_update gaps >> "$GITHUB_OUTPUT"
    GAPS='<json>' ANSWER='<json>' python -m ubi_ludus.agents.rights_update propose --body pr.md
"""

from __future__ import annotations

import argparse
import html.parser
import http.client
import ipaddress
import json
import os
import re
import shutil
import socket
import tempfile
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from ubi_ludus.agents.diagnosis import safe
from ubi_ludus.pipeline.config import load_competitions
from ubi_ludus.pipeline.review import rule_endings
from ubi_ludus.pipeline.rights import DEFAULT_DIR, Broadcaster, RightsData, load_rights
from ubi_ludus.pipeline.window import today_in_brazil

ROOT = Path(__file__).resolve().parents[3]
INSTRUCTIONS = ROOT / "agents" / "update-rights.md"

#: The most competitions one run asks about: what bounds its usage.
MAX_GAPS = 5
#: A gap somebody looked into more recently than this is left alone.
RECHECK_DAYS = 14
#: A season with less than this left is not worth researching.
MIN_DAYS_LEFT = 14
MAX_SOURCES = 3
MIN_QUOTE = 25
MAX_QUOTE = 200
MAX_NOTES = 300
MAX_SOURCE_FIELD = 500  # long_text in schemas/common.schema.json
MAX_PAGE_BYTES = 3_000_000


# --- what is missing ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Gap:
    """A competition and season that needs a rule, and the first day the rule may start."""

    competition_id: str
    season: str
    first_day: str
    why: str

    @property
    def last_day(self) -> str:
        return season_bounds(self.season)[1].isoformat()


def season_bounds(season: str) -> tuple[date, date]:
    """The days a season's rules may cover: a year, or July to June for ``2026-27``."""
    year = int(season[:4])
    if len(season) == 4:
        return date(year, 1, 1), date(year, 12, 31)
    return date(year, 7, 1), date(year + 1, 6, 30)


def next_season(season: str) -> str:
    year = int(season[:4]) + 1
    return str(year) if len(season) == 4 else f"{year}-{(year + 1) % 100:02d}"


def find_gaps(rights: RightsData, today: date, limit: int = MAX_GAPS) -> list[Gap]:
    """Rules that are ending or ended with nothing after them (what the weekly review lists),
    then the ``not_covered`` entries that nobody has looked into lately."""
    looked = {(g.competition_id, g.season): g.checked_at for g in rights.not_covered}
    recently = today - timedelta(days=RECHECK_DAYS)
    gaps: dict[tuple[str, str], Gap] = {}

    ending, ended = rule_endings(rights.rules, today, set())
    for entry in sorted((*ending, *ended), key=lambda e: e.days_left):
        rule = entry.rule
        if any(
            r.competition_id == rule.competition_id and r.valid_to > rule.valid_to
            for r in rights.rules
        ):
            continue
        # A deal that stops in mid-season leaves the same season open; else it is the next one.
        season = rule.season
        if (season_bounds(season)[1] - rule.valid_to).days <= 30:
            season = next_season(season)
        key = (rule.competition_id, season)
        if key in looked and looked[key] > recently:
            continue
        first = max(season_bounds(season)[0], rule.valid_to + timedelta(days=1))
        verb = "ends" if entry.days_left >= 0 else "ended"
        why = f"the {rule.season} rule {verb} on {rule.valid_to}"
        gaps.setdefault(key, Gap(*key, first.isoformat(), why))

    for gap in sorted(rights.not_covered, key=lambda g: (g.checked_at, g.competition_id)):
        key = (gap.competition_id, gap.season)
        first, last = season_bounds(gap.season)
        if gap.checked_at > recently or (last - today).days < MIN_DAYS_LEFT:
            continue
        why = f"not covered; last looked on {gap.checked_at}: {gap.reason}"
        gaps.setdefault(key, Gap(*key, first.isoformat(), why))

    return list(gaps.values())[:limit]


def question(
    gaps: Sequence[Gap],
    rights: RightsData,
    names: dict[str, str],
    today: date,
    instructions: str,
) -> str:
    """The whole prompt: the instructions, then everything the agent needs about the gaps. The
    agent has no file access, so nothing else reaches it."""
    lines = [instructions.rstrip(), "", "## This run", "", f"Today is {today} (Brazil).", ""]
    lines += ["### Competitions to research", ""]
    for gap in gaps:
        name = names.get(gap.competition_id, gap.competition_id)
        lines.append(
            f"- competition_id `{gap.competition_id}` ({name}), season `{gap.season}`, dates from "
            f"{gap.first_day} to {gap.last_day}. Why: {gap.why}."
        )
        for rule in rights.rules:
            if rule.competition_id == gap.competition_id:
                lines.append(
                    f"  - rule we had for {rule.season}: {', '.join(rule.broadcasters)}. "
                    f"Source: {rule.source}"
                )
    lines += ["", "### Broadcaster ids you may use", "", "| id | name | kind |", "|---|---|---|"]
    lines += [f"| {b.id} | {b.name} | {b.kind} |" for b in rights.broadcasters]
    return "\n".join(lines) + "\n"


def outputs(gaps: Sequence[Gap], prompt: str) -> str:
    """The step outputs, in the format of ``$GITHUB_OUTPUT``."""
    end = f"END-{uuid.uuid4().hex}"
    listed = json.dumps([asdict(g) for g in gaps])
    return f"count={len(gaps)}\ngaps={listed}\nprompt<<{end}\n{prompt}{end}"


# --- reading a cited page ----------------------------------------------------------------------


class SourceError(Exception):
    """A cited page cannot be used; the message says why."""


def check_url(url: str) -> None:
    """Only https to a public host: the address comes from a model that read the web."""
    if len(url) > 300 or not url.isascii() or re.search(r"[\s<>()\[\]|`\"'\\]", url):
        raise SourceError("the address has characters or a length that are not accepted")
    try:
        parts = urllib.parse.urlsplit(url)
        host, port = parts.hostname or "", parts.port
    except ValueError:
        raise SourceError("the address could not be read") from None
    if parts.scheme != "https" or "@" in parts.netloc or port not in (None, 443):
        raise SourceError("only plain https addresses are accepted")
    if "." not in host or host.endswith((".local", ".internal", ".localhost")):
        raise SourceError("the host is not a public name")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return
    raise SourceError("an IP address is not a source")


def _check_resolves_publicly(host: str) -> None:
    try:
        found = socket.getaddrinfo(host, 443)
    except OSError as exc:
        raise SourceError("the host does not exist") from exc
    if not all(ipaddress.ip_address(entry[4][0]).is_global for entry in found):
        raise SourceError("the host is not on the public internet")


class _CheckedRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        check_url(newurl)
        _check_resolves_publicly(urllib.parse.urlsplit(newurl).hostname or "")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _Text(html.parser.HTMLParser):
    """The words of a page: scripts and styles left out, structured article data kept."""

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._skip = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "style" or (tag == "script" and dict(attrs).get("type") != "application/ld+json"):
            self._skip = True

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._skip = False

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def page_text(markup: str) -> str:
    reader = _Text()
    reader.feed(markup)
    reader.close()
    return " ".join(reader.parts)


def fetch(url: str) -> str:
    """The text of one cited page."""
    check_url(url)
    _check_resolves_publicly(urllib.parse.urlsplit(url).hostname or "")
    opener = urllib.request.build_opener(_CheckedRedirects)
    request = urllib.request.Request(  # noqa: S310 - check_url allows https only
        url, headers={"User-Agent": "Mozilla/5.0 (compatible; source-check)"}
    )
    try:
        with opener.open(request, timeout=20) as response:
            body = response.read(MAX_PAGE_BYTES)
            charset = response.headers.get_content_charset() or "utf-8"
    except urllib.error.HTTPError as exc:
        raise SourceError(f"the page answered {exc.code}") from exc
    except (OSError, http.client.HTTPException, ValueError) as exc:
        raise SourceError("the page could not be read") from exc
    try:
        return page_text(body.decode(charset, errors="replace"))
    except LookupError:
        return page_text(body.decode("utf-8", errors="replace"))


def words(text: str) -> str:
    """Lower case, no accents, only letters and digits: so that a quote survives typography."""
    plain = unicodedata.normalize("NFKD", text.casefold())
    return " ".join(re.findall(r"[a-z0-9]+", plain.encode("ascii", "ignore").decode()))


def names_broadcaster(text: str, broadcaster: Broadcaster) -> bool:
    """Whether a page names a channel. Spaces are ignored: "ge tv" is also written "geTV"."""
    name = re.sub(r"\(.*?\)", "", broadcaster.name).removeprefix("TV ")
    return words(name).replace(" ", "") in words(text).replace(" ", "")


# --- checking the answer -----------------------------------------------------------------------


@dataclass(frozen=True)
class Source:
    url: str
    publisher: str
    published: date
    quote: str


@dataclass(frozen=True)
class Proposal:
    competition_id: str
    season: str
    broadcasters: tuple[str, ...]
    valid_from: date
    valid_to: date
    sources: tuple[Source, ...]
    """Only those whose page was read and holds the quote."""
    notes: str


@dataclass(frozen=True)
class NotFound:
    competition_id: str
    season: str
    reason: str


@dataclass(frozen=True)
class Checked:
    accepted: tuple[Proposal, ...]
    not_found: tuple[NotFound, ...]
    rejected: tuple[str, ...]
    """One line per rule or source that did not pass, and why."""


def clean(text: object, limit: int) -> str:
    """A model's text as one harmless line: it ends up in YAML, in an issue table and in a pull
    request, so no mentions, no table breaks and no "closes #1"."""
    line = " ".join(safe(text).split()).replace("|", "/").replace("#", "#\u200b")
    return "".join(c for c in line if c.isprintable() or c == "\u200b")[:limit].strip()


def _day(text: object, what: str) -> date:
    try:
        return date.fromisoformat(str(text))
    except ValueError:
        raise SourceError(f"{what} is not a real date") from None


def _source(item: dict[str, Any], today: date, read: Callable[[str], str]) -> tuple[Source, str]:
    url = str(item["url"])
    check_url(url)
    published = _day(item["published"], "the publication date")
    if published > today:
        raise SourceError("the publication date is in the future")
    quote = " ".join(str(item["quote"]).split())
    if not MIN_QUOTE <= len(quote) <= MAX_QUOTE or len(words(quote)) < MIN_QUOTE // 2:
        raise SourceError(f"the quote must have {MIN_QUOTE} to {MAX_QUOTE} characters of text")
    text = read(url)
    if words(quote) not in words(text):
        raise SourceError("the quote is not on the page")
    return Source(url, clean(item["publisher"], 60), published, quote), text


def _rule(
    item: dict[str, Any],
    gap: Gap,
    rights: RightsData,
    today: date,
    read: Callable[[str], str],
    rejected: list[str],
) -> Proposal:
    catalogue = {b.id: b for b in rights.broadcasters}
    ids = tuple(dict.fromkeys(str(b) for b in item["broadcasters"]))
    if not ids or any(i not in catalogue for i in ids):
        unknown = ", ".join(clean(i, 40) for i in ids if i not in catalogue) or "none given"
        raise SourceError(f"broadcasters that are not in broadcasters.yml: {unknown}")

    valid_from = _day(item["valid_from"], "valid_from")
    valid_to = _day(item["valid_to"], "valid_to")
    first, last = _day(gap.first_day, "first_day"), season_bounds(gap.season)[1]
    if not first <= valid_from <= valid_to <= last:
        raise SourceError(f"the dates must be inside {first} to {last}, in order")
    if valid_to < today:
        raise SourceError("the rule has already ended")

    sources: list[Source] = []
    pages: list[str] = []
    for entry in item["sources"][:MAX_SOURCES]:
        try:
            source, text = _source(entry, today, read)
        except SourceError as exc:
            where = clean(entry.get("publisher", "a source"), 60)
            rejected.append(f"{gap.competition_id} {gap.season}, source {where}: {exc}")
            continue
        sources.append(source)
        pages.append(text)
    if not sources:
        raise SourceError("no source could be checked")
    missing = [i for i in ids if not any(names_broadcaster(t, catalogue[i]) for t in pages)]
    if missing:
        raise SourceError(f"no checked source names {', '.join(missing)}")
    notes = clean(item.get("notes", ""), MAX_NOTES)
    return Proposal(
        gap.competition_id, gap.season, ids, valid_from, valid_to, tuple(sources), notes
    )


def check_answer(
    answer: dict[str, Any],
    gaps: Sequence[Gap],
    rights: RightsData,
    today: date,
    read: Callable[[str], str] = fetch,
) -> Checked:
    """Keep only what can be verified, and only about what was asked."""
    asked = {(g.competition_id, g.season): g for g in gaps}
    accepted: dict[tuple[str, str], Proposal] = {}
    rejected: list[str] = []
    for item in answer.get("rules", [])[: 2 * MAX_GAPS]:
        key = (str(item.get("competition_id")), str(item.get("season")))
        label = f"{clean(key[0], 40)} {clean(key[1], 10)}"
        if key not in asked or key in accepted:
            rejected.append(f"{label}: not asked for, or proposed twice")
            continue
        try:
            accepted[key] = _rule(item, asked[key], rights, today, read, rejected)
        except SourceError as exc:
            rejected.append(f"{label}: {exc}")
        except (KeyError, TypeError, AttributeError):
            rejected.append(f"{label}: a field is missing or has the wrong type")
    not_found = tuple(
        NotFound(key[0], key[1], clean(item.get("reason", ""), MAX_NOTES))
        for item in answer.get("not_found", [])
        if (key := (str(item.get("competition_id")), str(item.get("season")))) in asked
        and key not in accepted
    )
    return Checked(tuple(accepted.values()), not_found, tuple(rejected))


# --- writing rights.yml ------------------------------------------------------------------------


def _text(value: str) -> str:
    """A YAML double-quoted string (JSON's form is valid YAML)."""
    return json.dumps(value, ensure_ascii=False)


def rule_yaml(rule: Proposal, today: date) -> str:
    cited = "; ".join(f"{s.publisher}, {s.published} ({s.url})" for s in rule.sources)
    source = f"Rights agent, checked {today}. {cited}"
    while len(source) > MAX_SOURCE_FIELD and "; " in source:
        source = source.rsplit("; ", 1)[0]
    lines = [
        f"  - competition_id: {rule.competition_id}",
        f"    season: {_text(rule.season)}",
        "    scope: all",
        f"    broadcasters: [{', '.join(rule.broadcasters)}]",
        f"    valid_from: {rule.valid_from}",
        f"    valid_to: {rule.valid_to}",
        f"    source: {_text(source)}",
    ]
    if rule.notes:
        lines.append(f"    notes: {_text(rule.notes)}")
    return "\n".join(lines) + "\n"


def _gap_yaml(competition_id: str, season: str, reason: str, day: date) -> str:
    return (
        f"  - competition_id: {competition_id}\n"
        f"    season: {_text(season)}\n"
        f"    reason: {_text(reason)}\n"
        f"    checked_at: {day}\n"
    )


def _key(block: str) -> tuple[str, str]:
    competition = re.search(r"competition_id:\s*([a-z0-9-]+)", block)
    season = re.search(r"season:\s*\"?([0-9-]+)", block)
    if not competition or not season:
        raise SystemExit("rights.yml: a not_covered entry could not be read")
    return competition.group(1), season.group(1)


def apply(
    text: str, accepted: Sequence[Proposal], not_found: Sequence[NotFound], today: date
) -> str:
    """``rights.yml`` with the new rules, keeping every comment: the file is edited by hand, so it
    is changed in place and never dumped again."""
    head, marker, tail = text.partition("\nnot_covered:")
    if marker:
        tail = tail.partition("\n")[2]
    lines = head.rstrip("\n").split("\n")
    end = len(lines)
    while end and (not lines[end - 1].strip() or lines[end - 1].startswith("#")):
        end -= 1
    before, comment = "\n".join(lines[:end]), "\n".join(lines[end:]).strip("\n")

    blocks = [b.strip("\n") + "\n" for b in re.split(r"(?m)^(?=  - )", tail) if b.strip()]
    gaps = {_key(block): block for block in blocks}
    for rule in accepted:
        gaps.pop((rule.competition_id, rule.season), None)
    for found in not_found:
        if found.reason:
            key = (found.competition_id, found.season)
            gaps[key] = _gap_yaml(*key, found.reason, today)

    out = before + "\n"
    for rule in accepted:
        out += "\n" + rule_yaml(rule, today)
    out += "\n" + (comment + "\n" if comment else "")
    out += "not_covered:\n" + "\n".join(gaps.values()) if gaps else "not_covered: []\n"
    return out


def write_rights(
    directory: Path, accepted: Sequence[Proposal], not_found: Sequence[NotFound], today: date
) -> None:
    """Change ``rights.yml``, but only if the four files still pass every check afterwards."""
    with tempfile.TemporaryDirectory() as scratch:
        copy = Path(scratch) / "rights"
        shutil.copytree(directory, copy)
        target = copy / "rights.yml"
        # A season that already has a rule (a deal that stops half way) cannot also be a gap.
        covered = {(r.competition_id, r.season) for r in load_rights(copy).rules}
        gaps = [n for n in not_found if (n.competition_id, n.season) not in covered]
        new = apply(target.read_text(encoding="utf-8"), accepted, gaps, today)
        target.write_text(new, encoding="utf-8", newline="\n")
        load_rights(copy)  # raises with every problem
        shutil.copyfile(target, directory / "rights.yml")


def pull_request_body(checked: Checked, run_url: str, usage: str) -> str:
    lines = [
        "Proposed by the rights agent ([agents/README.md](../blob/main/agents/README.md)). "
        "**Nothing here merges by itself**: open each link and check the claim before merging.",
        "",
        "GitHub does not start the checks on a pull request that a workflow opens: close and "
        "reopen it to run them.",
    ]
    for rule in checked.accepted:
        lines += [
            "",
            f"### `{rule.competition_id}` {rule.season}",
            "",
            f"{', '.join(rule.broadcasters)}, {rule.valid_from} to {rule.valid_to}",
            "",
        ]
        lines += [
            f"- {s.publisher}, {s.published}: {s.url}\n  > {clean(s.quote, MAX_QUOTE)}"
            for s in rule.sources
        ]
        if rule.notes:
            lines += ["", f"Notes: {rule.notes}"]
    if checked.not_found:
        lines += ["", "### Looked for and not found", ""]
        lines += [f"- `{n.competition_id}` {n.season}: {n.reason}" for n in checked.not_found]
    if checked.rejected:
        lines += ["", "### Left out by the checks", ""]
        lines += [f"- {line}" for line in checked.rejected]
    lines += [
        "",
        "Checked by code: the pages were read again, each quote is on its page, each channel is "
        "named on one of them, and the dates fit the season. **Not** checked: that the page is "
        "trustworthy, current and really about this competition and season.",
        "",
        f"<sub>[Run]({run_url}). {safe(usage)}</sub>",
    ]
    return "\n".join(lines) + "\n"


# --- command line ------------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else "")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("gaps").add_argument("--rights", type=Path, default=DEFAULT_DIR)
    propose = commands.add_parser("propose")
    propose.add_argument("--rights", type=Path, default=DEFAULT_DIR)
    propose.add_argument("--body", type=Path, required=True)
    propose.add_argument("--run-url", default="")
    args = parser.parse_args(argv)

    today = today_in_brazil(datetime.now(UTC))
    rights = load_rights(args.rights)
    if args.command == "gaps":
        gaps = find_gaps(rights, today)
        names = {c.id: c.name for c in load_competitions()}
        instructions = INSTRUCTIONS.read_text(encoding="utf-8")
        print(outputs(gaps, question(gaps, rights, names, today, instructions)))
        return 0

    asked = [Gap(**g) for g in json.loads(os.environ["GAPS"])]
    checked = check_answer(json.loads(os.environ["ANSWER"]), asked, rights, today)
    body = pull_request_body(checked, args.run_url, os.environ.get("USAGE", ""))
    args.body.write_text(body, encoding="utf-8")
    if checked.accepted:  # "nothing found" alone is not worth a pull request
        write_rights(args.rights, checked.accepted, checked.not_found, today)
    print(f"changed={'true' if checked.accepted else 'false'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
