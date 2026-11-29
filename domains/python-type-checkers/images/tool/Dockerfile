# One checker on top of the workloads image (built by the harness, so every tool image shares its layers).
# The harness passes INSTALLER (pip or npm, [checker] installer of impl.toml), PACKAGE ([checker] package) and
# VERSION (its entry in [versions]). A pip package goes into its own virtual environment /opt/tool, an npm
# package into /opt/tool/node_modules; neither is in a workload's environment.
ARG WORKLOADS
FROM ${WORKLOADS}
ARG INSTALLER
ARG PACKAGE
ARG VERSION
RUN set -eu; mkdir -p /opt/tool; cd /opt/tool; \
    if [ "$INSTALLER" = pip ]; then \
      python -m venv /opt/tool && /opt/tool/bin/pip install "${PACKAGE}==${VERSION}" \
      && test "$(/opt/tool/bin/python -c "import importlib.metadata as m; print(m.version('${PACKAGE}'))")" = "${VERSION}"; \
    elif [ "$INSTALLER" = npm ]; then \
      echo '{"private":true}' > package.json && npm install --no-audit --no-fund --save-exact "${PACKAGE}@${VERSION}" \
      && test "$(node -p "require('/opt/tool/node_modules/${PACKAGE}/package.json').version")" = "${VERSION}"; \
    else echo "unknown installer ${INSTALLER}" >&2; exit 1; fi
COPY timer.py /bench/timer.py
