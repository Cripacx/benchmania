#!/bin/sh
# usage: venv.sh <checkout> <requirements.txt>: the workload's environment, as a developer of the project has it.
# A virtual environment `.venv` in the checkout, without pip (so that no tool resolves pip's own sources from it),
# with exactly the pinned packages of requirements.txt and none of their dependencies beyond that list. The project
# itself is not installed: every checker gets its directories as arguments and finds them in the checkout.
# The environment must not contain a type checker, or a checker on PATH could be the project's copy.
set -eu
cd "$1"
python -m venv --without-pip .venv
if grep -qv '^\s*\(#.*\)\?$' "$2"; then
  pip --python .venv/bin/python install --no-deps --only-binary :all: -r "$2"
  pip --python .venv/bin/python check
fi
for tool in mypy dmypy pyright basedpyright ty pyrefly zuban zmypy; do
  if [ -e ".venv/bin/$tool" ]; then echo "the environment of $1 contains $tool" >&2; exit 1; fi
done
