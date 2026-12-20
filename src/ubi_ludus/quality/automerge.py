"""May a Dependabot pull request be merged without the owner reading it?

``.github/workflows/auto-merge.yml`` asks this after CI has passed. The answer is yes only for a
pull request that Dependabot opened, holding only Dependabot's own signed commits, touching only
the files that pin Python dependencies, and still at the commit that was tested.

Updates of GitHub Actions change ``.github/workflows/``, so they are never merged here: they stay
for the owner (the token of a workflow is not allowed to change workflows, and CI does not run the
other workflows, so a passing run says little about them).

Standard library only: the job installs nothing.

Usage (CI)::

    python -m ubi_ludus.quality.automerge --head <sha> --pr pr.json \\
        --commits commits.json --files files.json

It prints ``merge=true`` or ``merge=false`` and the reason on standard error.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

BOT = "dependabot[bot]"
BASE = "main"

#: The only files a merge may change: what Dependabot edits when it updates a Python package.
ALLOWED_FILES = frozenset({"uv.lock", "pyproject.toml", ".github/uv-requirements.txt"})


def refusal(
    pr: dict[str, Any], commits: list[dict[str, Any]], files: list[dict[str, Any]], tested: str
) -> str | None:
    """Why this pull request must wait for the owner, or None when it may be merged. The three
    are what GitHub's API answers for the pull request, its commits and its files."""
    author = (pr.get("user") or {}).get("login")
    if author != BOT:
        return f"it was opened by {author}, not by Dependabot"
    if pr.get("draft"):
        return "it is a draft"
    if pr["base"]["ref"] != BASE:
        return f"it is not for {BASE}"
    if (pr["head"].get("repo") or {}).get("full_name") != pr["base"]["repo"]["full_name"]:
        return "it comes from another repository"
    if pr["head"]["sha"] != tested:
        return "it changed after the tests ran"
    if len(commits) != pr["commits"] or len(files) != pr["changed_files"] or not files:
        return "its commits or files could not all be read"
    for commit in commits:
        by = (commit.get("author") or {}).get("login")
        if by != BOT or not commit["commit"]["verification"]["verified"]:
            return f"commit {commit['sha'][:7]} is not a signed commit of Dependabot"
    names = [f["filename"] for f in files] + [
        f["previous_filename"] for f in files if "previous_filename" in f
    ]
    others = sorted(set(names) - ALLOWED_FILES)
    if others:
        return "it changes more than the dependency files: " + ", ".join(others)
    return None


def read_pages(path: Path) -> list[dict[str, Any]]:
    """The items of ``gh api --paginate --slurp``: a list of pages, each a list."""
    return [item for page in json.loads(path.read_text(encoding="utf-8")) for item in page]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else "")
    parser.add_argument("--head", required=True, help="the commit that CI tested")
    parser.add_argument("--pr", required=True, type=Path)
    parser.add_argument("--commits", required=True, type=Path)
    parser.add_argument("--files", required=True, type=Path)
    args = parser.parse_args(argv)
    why_not = refusal(
        json.loads(args.pr.read_text(encoding="utf-8")),
        read_pages(args.commits),
        read_pages(args.files),
        args.head,
    )
    print(f"merge={'false' if why_not else 'true'}")
    print(f"left for the owner: {why_not}" if why_not else "merging", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
