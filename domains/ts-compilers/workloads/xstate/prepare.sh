#!/bin/sh
# Runs in the checkout at image build time. Dependencies come from the lockfile, without install scripts.
# Then the repository's own `preconstruct dev` (the second half of its postinstall script, which --ignore-scripts
# skips): it writes the dist/ entry files of every package so that they point at its sources, and without them
# every import of a sibling package (`xstate`, `@xstate/store`) fails to resolve. The first half,
# `manypkg check`, only checks the workspace and writes nothing. Nothing else changes.
set -eu
corepack pnpm install --frozen-lockfile --ignore-scripts
corepack pnpm exec preconstruct dev
