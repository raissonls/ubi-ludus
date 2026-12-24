"""The weekly e-mail about the project itself, to the owner (docs/runbook.md).

It says what waits for them, what is still failing, what was merged without them and what the AI
agents used, so that the owner does not have to go and look. "Waits for them" means that something
is asked of them: a weekly review that finds nothing to do is listed, but does not count.

It is plain code: no AI is called. It reads GitHub with the ``gh`` command and sends through the
same SMTP code as the morning e-mail. Like that e-mail, it is written in Portuguese.

Titles of pull requests and issues can be written by anyone, and receipts are files made by a run:
both are treated as text to clean and escape, never as markup.

Run it with ``python -m ubi_ludus.email.weekly``; ``--dry-run`` prints it and sends nothing.
"""

from __future__ import annotations

import io
import json
import re
import sys
import tempfile
from argparse import ArgumentParser
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from html import escape
from pathlib import Path
from typing import Any

from ubi_ludus.agents.diagnosis import Runner, run_command
from ubi_ludus.email.render import RenderedEmail
from ubi_ludus.email.send import (
    EmailConfigError,
    EmailSendError,
    EmailSettings,
    SmtpFactory,
    build_message,
    send_message,
)
from ubi_ludus.pipeline.env import load_env_file
from ubi_ludus.pipeline.window import BRAZIL_TZ

DAYS = 7

#: The labels of the issues that wait for the owner, and what each one is.
ALERT_LABELS = {
    "pipeline-failure": "a execução diária falhou",
    "browser-matrix-failure": "a bateria de navegadores falhou",
    "review": "revisão semanal",
}
FAILED = ("failure", "timed_out", "startup_failure")
#: The two figures of a weekly review (pipeline/review.py) that ask something of the owner.
REVIEW_UNKNOWN = re.compile(r"\*\*(\d+) unknown\*\*")
NOTHING_TO_DO = "0 jogos sem canal e 0 regras vencidas sem substituta"
REVIEW_ENDED = re.compile(r"ended with nothing to replace them: \*\*(\d+)\*\*")
#: The login ``gh`` gives to a merge made with a workflow's token: only auto-merge.yml does that.
AUTOMATION = "app/github-actions"
AGENT_WORKFLOW = "diagnose-failure.yml"
#: The events that start that workflow. A pull request could add another and upload what it likes.
AGENT_EVENTS = {"workflow_run", "workflow_dispatch"}
RECEIPT_PREFIX = "agent-receipt-"
#: The most a query returns. Reaching it is said in the e-mail.
LIMIT = 200
#: Lines listed per section; the rest are counted.
MAX_ITEMS = 20

_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069]+")


@dataclass(frozen=True)
class Item:
    text: str
    url: str = ""


@dataclass(frozen=True)
class Section:
    title: str
    items: tuple[Item, ...]
    empty: str
    note: str = ""


@dataclass(frozen=True)
class Digest:
    since: datetime
    until: datetime
    #: Pull requests and issues open now that ask something of the owner.
    waiting: int
    failures: int
    merged: int
    sections: tuple[Section, ...]


def clean(value: object, limit: int = 160) -> str:
    """A text from outside, on one line and not too long."""
    text = _CONTROL.sub(" ", str(value)).strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _count(number: int, one: str, many: str) -> str:
    return f"{number} {one if number == 1 else many}"


def _number(value: int) -> str:
    return f"{value:,}".replace(",", ".")


def _day(moment: str | datetime) -> str:
    if isinstance(moment, str):
        moment = datetime.fromisoformat(moment.replace("Z", "+00:00"))
    return moment.astimezone(BRAZIL_TZ).strftime("%d/%m")


def _capped(items: list[Item]) -> tuple[Item, ...]:
    if len(items) <= MAX_ITEMS:
        return tuple(items)
    return (*items[:MAX_ITEMS], Item(f"e mais {len(items) - MAX_ITEMS}"))


def _truncated(rows: list[Any]) -> str:
    return f"A consulta parou em {LIMIT} resultados: pode haver mais." if len(rows) >= LIMIT else ""


def _gh(run: Runner, *arguments: str) -> Any:
    return json.loads(run(["gh", *arguments]))


# --- what waits for the owner ------------------------------------------------------------------


def checks(rollup: Sequence[Mapping[str, Any]]) -> str:
    """The state of a pull request's checks in a few words, naming the ones that failed."""
    if not rollup:
        return "sem checks"
    failed: list[str] = []
    running = 0
    for check in rollup:
        if "state" in check:  # a commit status
            state = str(check.get("state", "")).upper()
            done = state not in ("PENDING", "EXPECTED")
            ok = state == "SUCCESS"
        else:  # a check run
            done = str(check.get("status", "")).upper() == "COMPLETED"
            ok = str(check.get("conclusion", "")).upper() in ("SUCCESS", "NEUTRAL", "SKIPPED")
        if not done:
            running += 1
        elif not ok:
            failed.append(clean(check.get("name") or check.get("context") or "?", 60))
    if failed:
        return "checks com falha: " + ", ".join(sorted(set(failed)))
    if running:
        return "checks em andamento"
    return "checks passando"


def open_pull_requests(run: Runner) -> tuple[Section, int]:
    fields = "number,title,url,isDraft,createdAt,statusCheckRollup"
    rows = _gh(run, "pr", "list", "--state", "open", "--limit", str(LIMIT), "--json", fields)
    items = [
        Item(
            f"#{int(row['number'])} {clean(row['title'])} "
            f"({'rascunho, ' if row['isDraft'] else ''}aberto em {_day(row['createdAt'])}; "
            f"{checks(row['statusCheckRollup'] or [])})",
            str(row["url"]),
        )
        for row in sorted(rows, key=lambda r: r["number"])
    ]
    section = Section(
        "Pull requests abertos", _capped(items), "Nenhum pull request aberto.", _truncated(rows)
    )
    return section, len(rows)


def review_figures(body: str) -> tuple[int, int] | None:
    """Matches of the owner's teams with no broadcaster, and rules that ended with no successor,
    as a weekly review (pipeline/review.py) counts them; None when the text is not that."""
    unknown, ended = REVIEW_UNKNOWN.search(body), REVIEW_ENDED.search(body)
    return (int(unknown[1]), int(ended[1])) if unknown and ended else None


def open_alerts(run: Runner) -> tuple[Section, int]:
    """Open issues of the three labels. Those that ask something of the owner come first and are
    the ones counted; a weekly review with nothing to do is only listed."""
    ask: list[Item] = []
    read: list[Item] = []
    for label, meaning in ALERT_LABELS.items():
        rows = _gh(
            run,
            "issue", "list", "--state", "open", "--label", label, "--limit", str(LIMIT),
            "--json", "number,title,url,createdAt,body",
        )  # fmt: skip
        for row in rows:
            detail, needs = meaning, True
            if label == "review":
                figures = review_figures(str(row.get("body") or ""))
                if figures is None:
                    detail = f"{meaning}; não consegui ler o resumo, abra para ver"
                elif figures == (0, 0):
                    detail = f"{meaning}; nada a fazer: {NOTHING_TO_DO}"
                    needs = False
                else:
                    unknown, ended = figures
                    games = _count(unknown, "jogo sem canal", "jogos sem canal")
                    rules = _count(
                        ended, "regra vencida sem substituta", "regras vencidas sem substituta"
                    )
                    detail = f"{meaning}; pede ação: {games} e {rules}"
            opened = _day(row["createdAt"])
            item = Item(
                f"#{int(row['number'])} {clean(row['title'])} ({detail}; aberta em {opened})",
                str(row["url"]),
            )
            (ask if needs else read).append(item)
    return Section("Issues abertas", _capped(ask + read), "Nenhuma."), len(ask)


# --- the week ----------------------------------------------------------------------------------


#: Runs read per workflow to find its latest finished one: skipped and cancelled runs come first
#: now and then, but not five in a row.
RECENT_RUNS = 5


def failing_now(run: Runner) -> tuple[Section, int]:
    """The workflows whose latest finished run on main failed: what is still broken, not what was
    fixed since. Runs of work branches, skipped runs and cancelled runs say nothing about it.

    It asks workflow by workflow, because one list of all the runs of main would stop at its limit
    and could leave out a workflow that runs only once a week."""
    workflows = _gh(run, "workflow", "list", "--limit", str(LIMIT), "--json", "id,name,state")
    items: list[Item] = []
    for workflow in sorted(workflows, key=lambda w: str(w["name"])):
        if workflow.get("state") != "active":
            continue
        rows = _gh(
            run,
            "run", "list", "--workflow", str(workflow["id"]), "--branch", "main",
            "--limit", str(RECENT_RUNS),
            "--json", "databaseId,status,conclusion,createdAt,url",
        )  # fmt: skip
        finished = [
            r
            for r in rows
            if r.get("status") == "completed"
            and r.get("conclusion") not in (None, "", "skipped", "cancelled")
        ]
        if not finished:
            continue
        last = max(finished, key=lambda r: r["databaseId"])
        if last["conclusion"] in FAILED:
            items.append(
                Item(
                    f"{clean(workflow['name'], 60)}: a última execução na main falhou em "
                    f"{_day(last['createdAt'])}",
                    str(last["url"]),
                )
            )
    section = Section("Falhando agora na main", _capped(items), "Nada está falhando na main.")
    return section, len(items)


def merged_by_itself(run: Runner, since: str) -> tuple[Section, int]:
    rows = _gh(
        run,
        "pr", "list", "--state", "merged", "--search", f"merged:>={since}", "--limit", str(LIMIT),
        "--json", "number,title,url,mergedAt,mergedBy",
    )  # fmt: skip
    items = [
        Item(f"#{int(row['number'])} {clean(row['title'])} ({_day(row['mergedAt'])})", row["url"])
        for row in sorted(rows, key=lambda r: r["mergedAt"])
        if (row.get("mergedBy") or {}).get("login") == AUTOMATION
    ]
    section = Section(
        "Mesclados sem você", _capped(items), "Nada foi mesclado sozinho.", _truncated(rows)
    )
    return section, len(items)


# --- what the agents used ----------------------------------------------------------------------


@dataclass(frozen=True)
class Receipts:
    used: tuple[dict[str, Any], ...]
    unreadable: int


def read_receipts(run: Runner, since: str, directory: Path) -> Receipts:
    """The receipts of the week, as ``agents.diagnosis receipt`` wrote them."""
    agent_runs = _gh(
        run,
        "run", "list", "--workflow", AGENT_WORKFLOW, "--created", f">={since}",
        "--limit", "1000", "--json", "databaseId,event",
    )  # fmt: skip
    trusted = {r["databaseId"] for r in agent_runs if r["event"] in AGENT_EVENTS}
    if not trusted:
        return Receipts((), 0)
    pages = _gh(
        run, "api", "--paginate", "--slurp", "repos/{owner}/{repo}/actions/artifacts?per_page=100"
    )
    used: list[dict[str, Any]] = []
    unreadable = 0
    for artifact in (a for page in pages for a in page["artifacts"]):
        name = str(artifact["name"])
        run_id = (artifact.get("workflow_run") or {}).get("id")
        if not name.startswith(RECEIPT_PREFIX) or run_id not in trusted or artifact["expired"]:
            continue
        # Two runs may leave an artifact with the same name: one folder for each.
        folder = directory / str(int(artifact["id"]))
        try:
            run(["gh", "run", "download", str(run_id), "-n", name, "-D", str(folder)])
            receipt = json.loads((folder / "receipt.json").read_text(encoding="utf-8"))
            used.append(_receipt(receipt))
        except (SystemExit, OSError, ValueError, TypeError, KeyError, AttributeError):
            unreadable += 1  # one bad receipt must not stop the e-mail; it is said instead
    return Receipts(tuple(used), unreadable)


TOKEN_FIELDS = ("input_tokens", "cache_write_tokens", "cache_read_tokens", "output_tokens")


def _receipt(data: Mapping[str, Any]) -> dict[str, Any]:
    used: dict[str, Any] = {name: int(data.get(name, 0)) for name in (*TOKEN_FIELDS, "turns")}
    used["model"] = clean(data.get("model", "unknown"), 80)
    used["ok"] = data.get("outcome") == "success"
    used["price"] = float(data.get("api_price_usd", 0))
    return used


def agent_use(receipts: Receipts) -> Section:
    """One line per model and one with the total."""

    def line(name: str, used: Sequence[Mapping[str, Any]]) -> Item:
        total = {key: sum(u[key] for u in used) for key in (*TOKEN_FIELDS, "turns")}
        read = sum(total[key] for key in TOKEN_FIELDS[:3])
        failed = sum(not u["ok"] for u in used)
        price = f"{sum(u['price'] for u in used):.2f}".replace(".", ",")
        return Item(
            f"{name}: {_count(len(used), 'execução', 'execuções')}"
            f"{f' ({failed} sem sucesso)' if failed else ''}, "
            f"{_count(total['turns'], 'turno', 'turnos')}, "
            f"{_number(read)} tokens de entrada "
            f"({_number(total['cache_read_tokens'])} do cache), "
            f"{_number(total['output_tokens'])} de saída, US$ {price} a preço de API"
        )

    models = sorted({u["model"] for u in receipts.used})
    items = [line(model, [u for u in receipts.used if u["model"] == model]) for model in models]
    if len(models) > 1:
        items.append(line("Total", receipts.used))
    notes = []
    if receipts.used:
        notes.append("O uso sai do limite da sua assinatura: o valor em dólar não é cobrado.")
    if receipts.unreadable:
        notes.append(f"Recibos que não puderam ser lidos: {receipts.unreadable}.")
    return Section(
        "Consumo dos agentes de IA na semana",
        tuple(items),
        "Nenhum recibo de agente na semana.",
        " ".join(notes),
    )


# --- the e-mail --------------------------------------------------------------------------------


def collect(now: datetime, run: Runner = run_command) -> Digest:
    since = now - timedelta(days=DAYS)
    stamp = since.astimezone(BRAZIL_TZ).isoformat(timespec="seconds")
    pulls, open_prs = open_pull_requests(run)
    alerts, open_issues = open_alerts(run)
    failures, failed = failing_now(run)
    merged, merged_count = merged_by_itself(run, stamp)
    with tempfile.TemporaryDirectory() as directory:
        receipts = read_receipts(run, stamp, Path(directory))
    return Digest(
        since=since,
        until=now,
        waiting=open_prs + open_issues,
        failures=failed,
        merged=merged_count,
        sections=(pulls, alerts, failures, merged, agent_use(receipts)),
    )


def _link(url: str) -> str:
    """Only links into GitHub are kept."""
    return url if url.startswith("https://github.com/") and not _CONTROL.search(url) else ""


def render_digest(digest: Digest) -> RenderedEmail:
    waiting = (
        "nada espera você"
        if digest.waiting == 0
        else f"{_count(digest.waiting, 'item espera', 'itens esperam')} você"
    )
    broken = (
        "Nada está falhando na main"
        if digest.failures == 0
        else _count(
            digest.failures, "workflow está falhando na main", "workflows estão falhando na main"
        )
    )
    subject = f"Ubi Ludus, semana de {_day(digest.since)} a {_day(digest.until)}: {waiting}"
    summary = (
        f"{waiting[0].upper()}{waiting[1:]}. {broken} e "
        f"{_count(digest.merged, 'pull request foi mesclado', 'pull requests foram mesclados')} "
        "sem você."
    )
    text = [subject, "", summary]
    html = [
        '<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"></head>',
        '<body style="font-family:Arial,Helvetica,sans-serif;line-height:1.5">',
        f'<h1 style="font-size:20px">{escape(subject)}</h1><p>{escape(summary)}</p>',
    ]
    for section in digest.sections:
        text += ["", section.title.upper()]
        html.append(f'<h2 style="font-size:16px">{escape(section.title)}</h2>')
        if not section.items:
            text.append(section.empty)
            html.append(f"<p>{escape(section.empty)}</p>")
        else:
            html.append("<ul>")
            for item in section.items:
                url = _link(item.url)
                text.append(f"- {item.text}")
                if url:
                    text.append(f"  {url}")
                    html.append(f'<li><a href="{escape(url)}">{escape(item.text)}</a></li>')
                else:
                    html.append(f"<li>{escape(item.text)}</li>")
            html.append("</ul>")
        if section.note:
            text.append(section.note)
            html.append(f'<p style="font-size:13px">{escape(section.note)}</p>')
    html.append("</body></html>")
    return RenderedEmail(subject=subject, html="\n".join(html), text="\n".join(text) + "\n")


def send_digest(
    *,
    now: datetime,
    dry_run: bool,
    environ: Mapping[str, str] | None = None,
    run: Runner = run_command,
    smtp_factory: SmtpFactory | None = None,
) -> RenderedEmail:
    """Build the week's e-mail and, unless this is a dry run, send it."""
    # The secrets first: a missing one is said before any time is spent.
    settings = None if dry_run else EmailSettings.from_env(environ)
    email = render_digest(collect(now, run))
    if settings is not None:
        send_message(build_message(email, settings), settings, smtp_factory=smtp_factory)
    return email


def main(argv: Sequence[str] | None = None) -> int:
    parser = ArgumentParser(description="Send the weekly project e-mail to the owner.")
    parser.add_argument("--dry-run", action="store_true", help="print it, send nothing")
    args = parser.parse_args(argv)
    load_env_file()  # your own machine only; in CI the variables are already set
    # A title may hold a character the console cannot show.
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="replace")
    try:
        email = send_digest(now=datetime.now(BRAZIL_TZ), dry_run=args.dry_run)
    except (EmailConfigError, EmailSendError) as exc:
        print(f"error: {exc}", file=sys.stderr)  # noqa: T201
        return 1
    if args.dry_run:
        print(f"{email.text}\nDry run: nothing was sent.")  # noqa: T201
    else:
        print("E-mail sent.")  # noqa: T201
    return 0


if __name__ == "__main__":
    sys.exit(main())
