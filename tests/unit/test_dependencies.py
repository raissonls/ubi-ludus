"""Dependencies are installed from a lockfile with hashes, and kept current by Dependabot."""

import re
import tomllib
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
SCRIPT = (ROOT / ".github" / "install-locked.sh").read_text(encoding="utf-8")

#: The repository's settings allow this action at one commit only (Settings, Actions, General).
#: A workflow that names another commit does not start, and no check of a pull request runs it.
#: Change the setting first, then this line.
ALLOWED_CLAUDE_ACTION = "anthropics/claude-code-action@bbf0250c9672175517039bce8e01e0ec1dfc7b23"


def steps() -> list[tuple[str, dict[str, Any]]]:
    return [
        (path.name, step)
        for path in WORKFLOWS
        for job in yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"].values()
        for step in job["steps"]
    ]


def test_every_locked_file_has_a_hash() -> None:
    packages = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))["package"]
    registry = [p for p in packages if "registry" in p["source"]]
    assert len(registry) > 50
    for package in registry:
        files = package.get("wheels", []) + ([package["sdist"]] if "sdist" in package else [])
        assert files and all(f["hash"].startswith("sha256:") for f in files), package["name"]


def test_the_tool_that_reads_the_lock_is_pinned_by_hash_too() -> None:
    text = (ROOT / ".github" / "uv-requirements.txt").read_text(encoding="utf-8")
    assert re.search(r"^uv==\d+\.\d+\.\d+ \\$", text, re.MULTILINE)
    assert "--hash=sha256:" in text


def test_no_workflow_installs_around_the_lock() -> None:
    for name, step in steps():
        assert "pip install" not in str(step.get("run", "")), name
        if step.get("with", {}).get("cache") == "pip":
            assert step["with"]["cache-dependency-path"] == "uv.lock", name


def test_the_install_checks_hashes_and_resolves_nothing() -> None:
    installs = [line for line in SCRIPT.splitlines() if "pip install" in line]
    assert len(installs) == 4
    *locked, project = installs
    assert all("--require-hashes" in line for line in locked)
    assert project.endswith("--no-deps --no-build-isolation -e .")
    assert SCRIPT.count("uv export --locked") == 2  # a stale uv.lock stops the run


def test_ci_audits_the_list_it_installed() -> None:
    runs = [str(s.get("run", "")) for name, s in steps() if name == "ci.yml"]
    install = next(i for i, run in enumerate(runs) if "install-locked.sh dev" in run)
    audit = next(i for i, run in enumerate(runs) if run.startswith("pip-audit "))
    assert install < audit
    assert "--require-hashes" in runs[audit] and "locked-requirements.txt" in runs[audit]


def test_dependabot_keeps_the_lock_and_the_installer_current_after_a_cooldown() -> None:
    config = yaml.safe_load((ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8"))
    updates = config["updates"]
    assert {(u["package-ecosystem"], u["directory"]) for u in updates} == {
        ("github-actions", "/"),
        ("uv", "/"),
        ("pip", "/.github"),
    }
    assert all(u["cooldown"]["default-days"] >= 7 for u in updates)


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_the_claude_action_is_the_commit_the_settings_allow(path: Path) -> None:
    used = re.findall(r"anthropics/claude-code-action@\w+", path.read_text(encoding="utf-8"))
    assert all(action == ALLOWED_CLAUDE_ACTION for action in used)
