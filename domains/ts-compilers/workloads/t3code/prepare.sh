#!/bin/sh
# Runs in the checkout at image build time. Dependencies come from the lockfile, without install scripts, for the
# client runtime and the workspace packages it depends on (@t3tools/contracts, @t3tools/shared).
# The overlay leaves out one thing: the @effect/language-service plugin entry of tsconfig.base.json. tsc ignores
# language-service plugins on the command line, but tsc-rs has the plugin's diagnostics built in and runs them
# when the entry is there (about 850 extra TS377xxx warnings on this package), and an empty "plugins" list in an
# extending tsconfig does not turn them off. Nothing else changes: the overlay is the package's own tsconfig.json
# with the copy of the base config, and the script stops if either file is not what it expects.
set -eu
corepack pnpm install --frozen-lockfile --ignore-scripts --filter '@t3tools/client-runtime...'
test ! -e tsconfig.base.bench.json && test ! -e packages/client-runtime/tsconfig.bench.json
node -e '
const fs = require("fs");
const base = JSON.parse(fs.readFileSync("tsconfig.base.json", "utf8"));
const plugins = base.compilerOptions.plugins;
if (!Array.isArray(plugins) || plugins.length !== 1 || plugins[0].name !== "@effect/language-service") {
  throw new Error("tsconfig.base.json: expected exactly the @effect/language-service plugin entry");
}
delete base.compilerOptions.plugins;
fs.writeFileSync("tsconfig.base.bench.json", JSON.stringify(base, null, 2) + "\n");
const own = fs.readFileSync("packages/client-runtime/tsconfig.json", "utf8");
if (JSON.stringify(JSON.parse(own)) !== JSON.stringify({ extends: "../../tsconfig.base.json", include: ["src"] })) {
  throw new Error("packages/client-runtime/tsconfig.json changed: update tsconfig.bench.json of the workload");
}
'
cp "$(dirname "$0")/tsconfig.bench.json" packages/client-runtime/tsconfig.bench.json
