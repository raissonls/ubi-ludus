#!/usr/bin/env bash
# Installs exactly what uv.lock lists, checking the hash of every file, and then this project
# without looking for dependencies. Every workflow that installs the project uses it.
#
#   bash .github/install-locked.sh        # what the pipeline and the e-mail need
#   bash .github/install-locked.sh dev    # plus the tools of the checks (the dev extra)
#
# It leaves the list it installed from in $RUNNER_TEMP/locked-requirements.txt, for pip-audit.
set -euo pipefail

out="${RUNNER_TEMP:-.}"
extra=()
[ "${1:-}" != "dev" ] || extra=(--extra dev)

python -m pip install --require-hashes --only-binary :all: -r .github/uv-requirements.txt
# --locked stops here when pyproject.toml and uv.lock disagree.
python -m uv export --locked --quiet --no-emit-project --only-group build -o "$out/locked-build.txt"
python -m uv export --locked --quiet --no-emit-project --group build "${extra[@]}" \
  -o "$out/locked-requirements.txt"
# The build tools first: with no isolated build environment, nothing is fetched outside the lock.
python -m pip install --require-hashes -r "$out/locked-build.txt"
python -m pip install --require-hashes --no-build-isolation -r "$out/locked-requirements.txt"
python -m pip install --no-deps --no-build-isolation -e .
