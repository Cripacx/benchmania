# Base of every python-type-checkers image: a pinned Python (the workloads' environments and the timer run on
# it, the pip-installed checkers too), Node.js for pyright (its npm package is its primary distribution), and git
# to fetch the workloads. The harness passes PYTHON and NODE from `[defaults]` of domain.toml and records them
# with every result; `check` verifies the Python version of every image.
ARG PYTHON
ARG NODE
FROM node:${NODE}-trixie-slim AS node
FROM python:${PYTHON}-slim-trixie
RUN apt-get update \
 && apt-get install -y --no-install-recommends git ca-certificates \
 && rm -rf /var/lib/apt/lists/*
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm && node --version && npm --version
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1 PYTHONDONTWRITEBYTECODE=1
COPY fetch.sh venv.sh /bench/
