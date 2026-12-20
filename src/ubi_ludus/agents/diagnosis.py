"""The plain code on both sides of the failure diagnosis agent (agents/README.md).

The agent only reads files and answers. This module does the rest, the same way every time:

``collect``  before the agent: puts what it needs about a failed run into a folder.
``receipt``  after the agent: what the run used (model, turns, tokens).
``render``   after the agent: turns its answer into the comment, and removes what must not be
             published.

Standard library only: the workflow runs it without installing anything.

Usage (CI)::

    python -m ubi_ludus.agents.diagnosis collect --run-id <id> --out evidence
    python -m ubi_ludus.agents.diagnosis receipt --execution-file <file> --out receipt.json
    DIAGNOSIS='<json>' python -m ubi_ludus.agents.diagnosis render --run-url <url>
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

#: Runs a command and returns what it printed. Tests give their own.
Runner = Callable[[Sequence[str]], str]

HISTORY_SIZE = 30
MAX_LINE = 1000
MAX_LINES_PER_JOB = 5000
MAX_FIELD = 3000

ANSI = re.compile(r"\x1b\[[0-9;]*m")
TIMESTAMP = re.compile(r"^\ufeff?\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d+Z ?")
INSTALLED = re.compile(r"Successfully installed (.+)$")
BROWSER = re.compile(r"(Chrome for Testing|Chromium|WebKit|Firefox) (\d[\d.]*) .*playwright")


def run_command(command: Sequence[str]) -> str:
    result = subprocess.run(  # noqa: S603 - fixed commands, the only input is a number or a sha
        list(command), capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    if result.returncode != 0:
        raise SystemExit(f"{' '.join(command[:3])} failed: {result.stderr.strip()}")
    return result.stdout


# --- before the agent -------------------------------------------------------------------------


def clean_log(text: str) -> str:
    """``gh run view --log`` output without colours and timestamps, and of a bounded size.

    Each line is ``job<TAB>step<TAB>timestamp message``. The last lines of each job are kept:
    that is where the error and the summary are."""
    jobs: dict[str, list[str]] = {}
    for line in text.splitlines():
        parts = line.split("\t", 2)
        job, message = (parts[0], parts[2]) if len(parts) == 3 else ("", line)
        message = TIMESTAMP.sub("", ANSI.sub("", message))
        jobs.setdefault(job, []).append(message[:MAX_LINE])
    out: list[str] = []
    for job, lines in jobs.items():
        out.append(f"===== job: {job or 'unknown'} =====")
        if len(lines) > MAX_LINES_PER_JOB:
            out.append(f"(the first {len(lines) - MAX_LINES_PER_JOB} lines were left out)")
        out.extend(lines[-MAX_LINES_PER_JOB:])
    return "\n".join(out) + "\n"


def versions(log: str) -> dict[str, str]:
    """The Python packages and the browsers that a run installed, from its full log."""
    found: dict[str, str] = {}
    for line in log.splitlines():
        line = ANSI.sub("", line)
        if installed := INSTALLED.search(line):
            for token in installed.group(1).split():
                name, _, version = token.rpartition("-")
                if name and version[:1].isdigit():
                    found[name.lower()] = version
        elif browser := BROWSER.search(line):
            found[f"browser: {browser.group(1)}"] = browser.group(2)
    return found


def changes(before: dict[str, str], after: dict[str, str]) -> list[str]:
    """What differs between two runs, one line each. The project itself is left out."""
    lines = []
    for name in sorted(before.keys() | after.keys()):
        old, new = before.get(name), after.get(name)
        if old != new and name != "ubi-ludus":
            lines.append(f"- {name}: {old or 'not installed'} -> {new or 'not installed'}")
    return lines


def around(
    history: list[dict[str, Any]], run_id: int
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """The last green run before this one, and the first red run after that green one.

    ``history`` is newest first, as ``gh run list`` gives it. The cause of a failure that repeats
    is in what changed before the first red run, not before the latest one."""
    older = [r for r in history if r["databaseId"] <= run_id]
    older.sort(key=lambda r: r["databaseId"], reverse=True)
    first_red = None
    for run in older:
        if run["conclusion"] == "success":
            return run, first_red
        if run["conclusion"] == "failure":
            first_red = run
    return None, first_red


def describe(run: dict[str, Any]) -> str:
    return (
        f"run {run['databaseId']}, {run['createdAt'][:16]} UTC, {run['conclusion']}, "
        f"commit {run['headSha'][:8]}, started by {run['event']}"
    )


def collect(run_id: int, out: Path, run: Runner = run_command) -> str:
    """Write the evidence about one run into ``out`` and return the name of its workflow."""
    fields = "databaseId,workflowName,workflowDatabaseId,conclusion,event,createdAt,headSha,url"
    fields += ",jobs"
    failed = json.loads(run(["gh", "run", "view", str(run_id), "--json", fields]))
    history = json.loads(
        run(
            [
                "gh", "run", "list", "--workflow", str(failed["workflowDatabaseId"]),
                "--branch", "main", "--limit", str(HISTORY_SIZE),
                "--json", "databaseId,conclusion,createdAt,headSha,event",
            ]
        )
    )  # fmt: skip
    green, first_red = around(history, run_id)

    out.mkdir(parents=True, exist_ok=True)

    def write(name: str, text: str) -> None:
        (out / name).write_text(text, encoding="utf-8")

    jobs = "\n".join(f"- {job['name']}: {job['conclusion']}" for job in failed["jobs"])
    write(
        "run.md",
        f"# {failed['workflowName']}\n\n{describe(failed)}\n\n{failed['url']}\n\n{jobs}\n",
    )
    write(
        "history.md",
        "# Recent runs, newest first\n\n"
        + "\n".join(f"- {describe(r)}" for r in history)
        + f"\n\nLast green run before the failed one: {describe(green) if green else 'none found'}"
        + f"\nFirst red run after it: {describe(first_red) if first_red else 'none found'}\n",
    )
    write("failed.log", clean_log(run(["gh", "run", "view", str(run_id), "--log-failed"])))

    def installed(of: int) -> dict[str, str]:
        try:
            return versions(run(["gh", "run", "view", str(of), "--log"]))
        except SystemExit:  # GitHub deletes old logs: the agent is told, not stopped
            return {}

    now = installed(run_id)
    compared = ["# What changed in what was installed"]
    pairs: list[tuple[str, int, int]] = []
    if green and first_red:
        pairs.append(("last green -> first red", green["databaseId"], first_red["databaseId"]))
    if first_red and first_red["databaseId"] != run_id:
        pairs.append(("first red -> this run", first_red["databaseId"], run_id))
    for title, old, new in pairs:
        before, after = installed(old), now if new == run_id else installed(new)
        compared.append(f"\n## {title}\n")
        if not before or not after:
            compared.append("Not known: a log could not be read.")
        else:
            compared.extend(changes(before, after) or ["Nothing changed."])
    write("versions.md", "\n".join(compared) + "\n")

    commits = "Not known: no green run to compare with.\n"
    if green and first_red:
        span = f"{green['headSha']}..{first_red['headSha']}"
        commits = run(["git", "log", "--stat", "--format=%h %cs %s", span]) or "No new commits.\n"
    write("commits.md", f"# Commits between the last green and the first red run\n\n{commits}")
    return str(failed["workflowName"])


# --- after the agent --------------------------------------------------------------------------

SECRETS = re.compile(r"sk-ant-[A-Za-z0-9_-]+|gh[pousr]_[A-Za-z0-9]{20,}|[\w.+-]+@[\w-]+\.[\w.-]+")
MENTION = re.compile(r"@(?=\w)")
# What GitHub turns into a link without Markdown around it: an address with its scheme, or one
# starting with "www.".
LINK = re.compile(r"(?:https?://(?!github\.com/)|(?<![a-z0-9./-])www\.)[^\s)\]>]+", re.IGNORECASE)
# The two Markdown forms that make a link of any address, "//host" included: [text](address) and
# the definition "[name]: address".
LINK_SYNTAX = re.compile(r"\](?=[(:])")


def safe(text: object) -> str:
    """Make a text written by a model safe to publish: no secrets or addresses, nobody notified,
    no images or HTML, no links out of GitHub, and not too long."""
    clean = SECRETS.sub("(removed)", str(text))
    clean = LINK.sub("(link removed)", clean)
    clean = LINK_SYNTAX.sub("] ", clean)
    clean = MENTION.sub("@\u200b", clean)
    clean = clean.replace("![", "[").replace("<", "&lt;")
    return clean[:MAX_FIELD]


TOKENS = {
    "input_tokens": ("inputTokens", "input_tokens"),
    "cache_write_tokens": ("cacheCreationInputTokens", "cache_creation_input_tokens"),
    "cache_read_tokens": ("cacheReadInputTokens", "cache_read_input_tokens"),
    "output_tokens": ("outputTokens", "output_tokens"),
}


def receipt(execution: Path) -> dict[str, Any] | None:
    """What a run of the agent used, from the file the action leaves. None if there is none.

    ``modelUsage`` is per model and covers every call; ``usage`` is the fallback."""
    if not execution.is_file():
        return None
    messages = json.loads(execution.read_text(encoding="utf-8"))
    results = [m for m in messages if m.get("type") == "result"]
    if not results:
        return None
    last = results[-1]
    models: dict[str, Any] = last.get("modelUsage") or {}
    used: dict[str, Any] = {
        "model": ", ".join(sorted(models)) or "unknown",
        "outcome": last.get("subtype", "unknown"),
        "turns": last.get("num_turns", 0),
        "seconds": round(last.get("duration_ms", 0) / 1000),
        "api_price_usd": round(last.get("total_cost_usd", 0), 4),
    }
    if last.get("is_error"):  # the action hides the message: without it nothing can be fixed
        if used["outcome"] == "success":  # a refused request is still labelled success
            used["outcome"] = "error"
        message = " ".join(str(last.get("result") or "no message").split())
        used["error"] = safe(message)[:300]
    for ours, (per_model, total) in TOKENS.items():
        used[ours] = (
            sum(m.get(per_model, 0) for m in models.values())
            if models
            else (last.get("usage") or {}).get(total, 0)
        )
    return used


def usage_line(used: dict[str, Any] | None) -> str:
    if used is None:
        return "Usage: not recorded (the agent left no execution file)."
    read = used["input_tokens"] + used["cache_write_tokens"] + used["cache_read_tokens"]
    return (
        f"Usage: {used['model']}, {used['turns']} turns, {read:,} tokens in "
        f"({used['cache_read_tokens']:,} from cache), {used['output_tokens']:,} out, "
        f"{used['seconds']} s, {used['outcome']}. At API prices: US$ {used['api_price_usd']:.4f} "
        "(taken from the subscription's limit, not billed)."
        + (f" Error: {used['error']}" if "error" in used else "")
    )


def render(answer: str, run_url: str, usage: str = "") -> str:
    """The issue comment, from the agent's structured answer."""
    data = json.loads(answer)
    proof = "\n".join(f"- {safe(item)}" for item in data["evidence"][:10])
    return (
        f"### Diagnosis by the agent (confidence: {safe(data['confidence'])})\n\n"
        f"**In short:** {safe(data['summary'])}\n\n"
        f"**Likely cause:** {safe(data['cause'])}\n\n"
        f"**Evidence**\n\n{proof}\n\n"
        f"**Suggested fix:** {safe(data['suggested_fix'])}\n\n"
        f"**Not checked:** {safe(data['not_checked'])}\n\n"
        f"<sub>About [this run]({run_url}). Written by an AI agent that read its logs "
        f"(agents/README.md): check it before acting."
        f"{'<br>' + safe(usage) if usage else ''}</sub>\n"
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else "")
    commands = parser.add_subparsers(dest="command", required=True)
    gather = commands.add_parser("collect")
    gather.add_argument("--run-id", type=int, required=True)
    gather.add_argument("--out", type=Path, required=True)
    record = commands.add_parser("receipt")
    record.add_argument("--execution-file", type=Path, required=True)
    record.add_argument("--out", type=Path, required=True)
    post = commands.add_parser("render")
    post.add_argument("--run-url", required=True)
    args = parser.parse_args(argv)
    if args.command == "collect":
        print(f"workflow={collect(args.run_id, args.out)}")
    elif args.command == "receipt":
        used = receipt(args.execution_file)
        if used is not None:
            args.out.write_text(json.dumps(used, indent=2) + "\n", encoding="utf-8")
        print(usage_line(used))
    else:
        print(render(os.environ["DIAGNOSIS"], args.run_url, os.environ.get("USAGE", "")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
