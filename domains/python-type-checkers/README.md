# Python type checkers

Python type checkers on three open-source projects: a cold check of the whole project, and a re-check after a
one-line change, which is what an agent's edit-check loop runs.

The domain is an `example` (`status` in `domain.toml`) until its first result bundle is published; set its real
status in that pull request. The note shown above its rankings (`ranking_note`), its suggested comparisons
(`[[compare]]`) and its part of the website's methodology page (`[methodology]`) are declared in `domain.toml`.

| Implementation | Package | Written in | Re-check mechanism | One-core setting | Status |
|---|---|---|---|---|---|
| `mypy` | `mypy==2.4.1` (PyPI) | Python, compiled with mypyc | its cache (`.mypy_cache`) | none (one process by default) | stable |
| `dmypy` | `mypy==2.4.1` (PyPI), `dmypy run` | Python, compiled with mypyc | its daemon | none | stable |
| `pyright` | `pyright@1.1.414` (npm) | TypeScript on Node.js | `--watch` | none (one thread by default) | stable |
| `basedpyright` | `basedpyright==1.40.2` (PyPI) | TypeScript on Node.js (bundled) | `--watch` | none (one thread by default) | stable, a fork of Pyright 1.1.414 |
| `ty` | `ty==0.0.112` (PyPI) | Rust | `check --watch` | `TY_MAX_PARALLELISM=1` | beta |
| `pyrefly` | `pyrefly==1.5.0` (PyPI) | Rust | `check --watch` (experimental) | `--threads 1` | stable (1.x) |
| `zuban` | `zuban==0.11.1` (PyPI), `zuban check` | Rust | none: a full re-check | none | 0.x |
| `zuban-mypy` | `zuban==0.11.1` (PyPI), `zuban mypy` | Rust | none: a full re-check | none | 0.x |

**Read every comparison as time, not as equal work.** The checkers are independent implementations of the
Python type system, not ports of a reference implementation, and each has its own rules and defaults. On the
same project, with the same configuration files, they report very different numbers of diagnostics (each tool's
count is published with every cold result as `baseline_errors` and `baseline_warnings`). basedpyright, for
example, checks many more rules by default than Pyright, the engine it is built on; mypy does not check the
bodies of functions without annotations unless configured to, Pyright and ty do. A faster checker is therefore
not doing the same work as a slower one, and fewer diagnostics mean neither better code nor a better checker.
What the correctness gate establishes is narrower (see below): every tool finds the same fifteen seeded mistakes
at the right place and is consistent with itself.

**Two numbers that answer different questions.** The *cold check* scenarios time a whole check with no cache
from an earlier run: what a CI job or a first run costs. The *re-check* scenarios time the result after a
one-line change, once the tool has checked the project before, with the tool's own incremental mechanism: what
every iteration of an edit-check loop costs. The website shows a **cold check speed index** and a separate
**re-check speed index**; neither contains the other's scenarios, and one does not predict the other (a tool with a cache
or a daemon can be slow cold and fast on the second run; a tool without an incremental mode is as slow on the
second run as on the first).

## What is measured

Three open-source projects, fetched at pinned commits when the image is built. Each has its own virtual
environment `.venv` in the checkout with exactly the pinned packages of `workloads/<id>/requirements.txt`,
installed from wheels without their dependencies (`pip check` verifies that the list is complete) and without
pip; the project itself is not installed: every checker gets its directories as arguments and finds them in the
checkout. The image build fails if an environment contains a type checker, so that the command on `PATH` is
always the tool under test.

| Workload | Repository and commit | Checked | Size | Environment |
|---|---|---|---|---|
| `httpx` | `encode/httpx` `e347fb5e` | `httpx` | 23 files, about 9,000 lines | its dependencies with every extra (httpcore, anyio, h2, brotli, rich and more), resolved for Python 3.13 |
| `trio` | `python-trio/trio` `bd665af6` | `src/trio` (tests inside the package) | 144 files, about 49,000 lines | its own pinned `test-requirements.txt` without mypy and pyright |
| `pip` | `pypa/pip` `5b4d4510` | `src/pip` | 441 files, about 153,000 lines, about three quarters of them in the vendored libraries of `pip._vendor` | none (pip vendors its dependencies) |

Nothing of the projects is changed, and nothing of them is committed here. Every tool reads the project's own
configuration where it reads one: httpx and pip have a `[tool.mypy]` section in `pyproject.toml`, Trio a
`[tool.mypy]` and a `[tool.pyright]` (`typeCheckingMode = "strict"`). Pyrefly has no configuration of its own in
any of them, so it imports the mypy settings (it says so on every run). The projects' mypy configurations
ignore errors in some modules (pip: `pip._vendor.*`); the other tools have no such setting and report them.

The three differ in shape: httpx is a small library with a sync and an async API that depends on httpcore and
anyio; Trio a strictly annotated async library whose tests live inside the package and use pytest, attrs and
outcome; pip a large application with many vendored libraries, some of them unannotated, which the checkers
analyse from source.

Twelve scenarios, four per workload:

| Scenario | What runs | CPUs |
|---|---|---|
| `<workload>-check` | a cold check with default settings: no cache from an earlier run | 4 |
| `<workload>-check-1cpu` | the same with the tool's single-threaded setting where it has one (ty: `TY_MAX_PARALLELISM=1`, pyrefly: `--threads 1`); the others run unchanged | 1 |
| `<workload>-recheck-local` | after a first, untimed check: one line in the body of a function in a module that hardly any other module imports, signature unchanged; time until the complete new result | 4 |
| `<workload>-recheck-wide` | the same for a one-line change of the signature of a function in a module that many modules import | 4 |

**How each tool runs.** Through the command its package installs, as a user runs it, with the workload's
environment activated (`VIRTUAL_ENV` set, its `bin` first on `PATH`, as `source .venv/bin/activate` leaves it)
and the checker in an environment of its own (`/opt/tool`). The exact command and environment of every mode are
in the `[checker]` table of each `impl.toml` and are published with every result, and so is the command line of
every measured scenario (in the quality data). Deviations from the bare command, each because otherwise the
result could not be read or the tool would not see the project's dependencies:

- mypy and dmypy run with `--python-executable <workload>/.venv/bin/python`. mypy, installed in its own
  environment, does not use an activated virtual environment by itself; without the flag it reports the
  project's dependencies as missing. The other tools find the environment through `VIRTUAL_ENV` or the `python`
  on `PATH`.
- ty runs with `--output-format concise` and Pyrefly with `--output-format min-text`: one line per diagnostic
  instead of their default output with source snippets. What they check does not change.
- Pyright comes from npm, its primary distribution: the PyPI package of the same name downloads the npm package
  on its first run, which a container without network cannot do. basedpyright's PyPI package brings its own
  Node.js (`nodejs-wheel-binaries`).

Thread settings: mypy checks in one process unless `--num-workers` is given, Pyright and basedpyright on one
thread unless `--threads` is given; both are opt-in and not used, so these tools run the same command on one
core and on four (Node.js still runs garbage collection on helper threads, so one core can be slower for
Pyright, too). ty and Pyrefly are parallel by default and get their documented single-threaded setting on one
core. Zuban has no thread setting.

**How a cold scenario is measured.** Every scenario of every pass gets a fresh container: no network
(`--network none`; the functional check verifies that such a container has nothing but loopback), pinned to the
service CPUs with `--cpuset-cpus` (four, or the first one of them; no CPU quota on top), 8 GiB of memory, a
fresh writable copy of the workloads and an empty `HOME` on a tmpfs. Inside the container a small timer
(`images/tool/timer.py`) runs the command: one untimed warm-up run (page cache), then five timed runs
(`--quick`: no warm-up and one timed run). Before every run, outside the timed window, it removes the tool's
caches (`.mypy_cache`, dmypy's `.dmypy.json`, `~/.cache`), so that every run checks from scratch; writing the
cache is part of mypy's cold time, as it is for a user. The clock starts right before the command is spawned and
stops when `wait4` returns, so `docker exec` is not part of any time. dmypy's `dmypy run` starts a daemon that
outlives the command: its CPU time and its peak resident set are added to the run, and the timer stops it
(`dmypy stop`) after every run, outside the timed window.

**How a re-check scenario is measured.** In a fresh container, as above, the timer runs the tool once on the
unchanged project (untimed: this fills mypy's cache, starts dmypy's daemon or the watch process), then six times
(one warm-up, five timed): it replaces one line of a file (the workload's `[recheck.local]` or
`[recheck.wide]`), takes the time until the tool's complete new result, puts the line back and waits for that
result as well (untimed). Each repetition therefore starts from the same state. The file is overwritten in place, in
one write after truncating it, as VS Code and the edit tools of coding agents save; after a result the timer
reads on until the tool has been quiet for half a second, and a second complete result in that time makes the
run invalid (the first one was then not final). How the result is obtained depends
on the tool's mechanism (`[checker.recheck]`):

| Mechanism | Tools | The re-check | Time | CPU time |
|---|---|---|---|---|
| `cache` | mypy | the command again; it reads the cache the previous run wrote | spawning the command until `wait4` returns | the command's |
| `daemon` | dmypy | `dmypy run` again; the running daemon re-checks | spawning the client until it exits | the client's plus the daemon's meanwhile |
| `watch` | pyright, basedpyright, ty, pyrefly | the watch process notices the change and prints a new result | writing the file until the line that ends the result (`done` in `impl.toml`, the tool's summary line) was read | what the processes in the container used meanwhile (from `/proc`, in ticks of 10 ms) |
| `full` | zuban, zuban-mypy | no incremental mode: the command again, a full check | spawning the command until `wait4` returns | the command's |

A watch-mode time includes the tool's own delay before it reacts to a file event: that delay is part of what a
user of the watch mode waits for. Every measurement of a tool without an incremental mode carries the quality
flag "no incremental mode, full re-check": it is a valid measurement of what that tool costs in an edit-check
loop, not a missing one. Language servers, which editors use and which keep state as well, are not measured
(see the end of this document).

Every run, warm-up included, is verified: its diagnostics must be exactly the tool's baseline (cold, revert) or
the baseline plus an error at the changed line (change); the exit code must fit the diagnostics (0 when there is
no diagnostic of a severity the tool fails on, otherwise its `error_exit`); a result must arrive within
`[defaults] timeout` (600 s); and no process that was not there before may be left in the container (still
running, or exited and never reaped: PID 1 of the container reaps nobody, so a zombie stays visible), apart from
the daemon or watch process the timer stops itself. A run that fails verification is not a measurement: the
scenario stays unmeasured in that pass, with the reason in its quality flags, and the other scenarios still run.
If the hypervisor took more than the configured steal time during a scenario, the scenario is repeated in a new
container, but only after the runs of the first attempt were verified: a failure is never hidden by the
repetition.

**Metrics** (median of the timed runs of a pass; every run's value is kept in the quality data):

- Cold check scenarios: `wall_ms` (cold check time), `cpu_ms` (user plus system time of the command and every
  process it waited for, all threads; for dmypy also its daemon's), `peak_rss_mib` (the largest resident set of
  any single process of the command, `ru_maxrss` from `wait4`; for dmypy the daemon's `VmHWM` too; a maximum
  over processes, not a sum), `parallelism` (diagnostic: CPU time divided by wall time), `baseline_errors` and
  `baseline_warnings` (diagnostic: the tool's diagnostics on the unchanged project; not a quality ranking).
- Re-check scenarios: `recheck_ms` (re-check time, as in the table above), `recheck_cpu_ms`, `peak_rss_mib`
  (the larger of the command's peak and the daemon's or watch process's `VmHWM` over its whole life, its first
  full check included: that memory stays occupied while the loop runs), `first_check_ms` (diagnostic: the
  untimed first check of that procedure, one value per pass).
- `steal_pct`, `host_load`, `cpu_mhz` (diagnostic, from the engine): hypervisor steal, load average and CPU
  clock around the scenario's runs.
- Derived: `check_index` (cold check speed index) over the six cold check scenarios: a tool only gets it with a
  valid measurement in all six; for each, the fastest median wall time among those tools divided by this tool's;
  the geometric mean of the six ratios, times 100 (100 = fastest in all six). `recheck_index` (re-check speed
  index): the same over the six re-check scenarios from `recheck_ms`. `peak_rss_max_mib` and
  `recheck_peak_rss_max_mib`: the highest `peak_rss_mib` in any cold and in any re-check scenario.

## The correctness gate

`check` runs before anything is measured, per tool and workload. There is no list of expected diagnostics: the
tools rightly disagree on them. Instead each tool is compared with itself.

Cold steps, for both cold scenarios of every workload (a tool that fails one is excluded from the run):

1. On the unchanged project the tool exits without crashing, with an exit code that fits the diagnostics it
   printed (`error_exit` when it reports a diagnostic of a severity in its `fail_on`, otherwise 0; ty and
   basedpyright also fail on warnings, the others on errors only). Its diagnostics are its **baseline** for this
   workload, recorded as `baseline_errors` and `baseline_warnings` with every cold result.
2. The one-core mode reports exactly the baseline: a single-threaded setting that changed the result would fail.
3. On a copy with the workload's five seeded errors (`[[seeded_errors]]` in `workloads/<id>/workload.toml`, each
   appended to the end of a file of its own) it reports an error at the file and line of every seed, and apart
   from those lines exactly its baseline: a tool that stops early, skips a file, or whose seeds disturb other
   results fails.

Re-check steps, for every re-check scenario: the first check reports the baseline; after the change there is an
error at the changed line and otherwise exactly the baseline; after the revert exactly the baseline again. This
is what keeps a stale cache from being rewarded as fast. A tool that fails a re-check step is still measured in
every other scenario; that scenario stays unmeasured, and the finding is published as its reason (an agent that
chooses a tool needs exactly that information), so the tool gets no re-check index.

Diagnostics are compared by file, line and severity, not by column, code or message: mypy prints no column by
default, and every tool has its own codes and wording.

**The seeded errors.** Five per workload, fifteen in all, each a mistake that every checker that follows the
typing specification has to report, each depending on a type declared in another module: too many arguments
(a keyword-only constructor, a function without parameters), an attribute that does not exist on a project
class, a returned value of another type than the declared return type, an argument of the wrong type, and an
assignment to an annotated variable of a value of another type, in each workload with a type from outside the
project (httpx: `httpcore.ConnectionPool`, Trio: `outcome.Value`, pip: `requests.Session` from its vendored
copy). That last seed is the check that a tool resolves the environment: run without it (observed with ty on
httpx), the dependency's type is unknown and the seed is not reported. Every seed is one line with a unique name
containing `benchseed`, appended with a blank line before it, so no line above it moves; the `intent` of each
seed names the feature. The files: httpx `_api.py`, `_models.py`, `_config.py`, `_auth.py`,
`_transports/default.py`; Trio `_channel.py`, `_core/_parking_lot.py`, `testing/_memory_streams.py`,
`_tests/test_sync.py`, `_core/_tests/test_local.py`; pip `models/link.py`, `req/req_file.py`,
`network/session.py`, `resolution/resolvelib/factory.py`, `cli/base_command.py` (below `src/pip/_internal`).
None is in a module the project's mypy configuration ignores, or in a module that only one platform reaches (the
checkers treat the rest of a file after `assert sys.platform == "win32"` as unreachable).

**The re-check changes.** One line replaced in place, of another length than the original (mypy's cache notices
a change by size and modification time, and both can fall within the same second), in a file without a seed:

| Workload | `local` | `wide` |
|---|---|---|
| httpx | an assignment in `WSGITransport.handle_request` (`_transports/wsgi.py`, imported by `httpx._transports` only) | a new optional parameter of `primitive_value_to_str` in `_utils.py`, which six modules import |
| Trio | an assignment in `open_ssl_over_tcp_stream` (`_highlevel_ssl_helpers.py`, imported by the package's `__init__` only) | a new optional parameter of `is_main_thread` in `_util.py`, which 32 modules import |
| pip | an assignment in `InspectCommand._dist_to_dict` (`commands/inspect.py`, loaded by name, imported by no module), in place of a comment | a new optional parameter of `display_path` in `utils/misc.py`, which 57 modules import |

Each change introduces one error on its own line (a value of the wrong type assigned to an annotated local, or a
parameter default that does not match its annotation); the local change leaves every signature as it is, the
wide one changes the signature of a function in a widely imported module (compatibly: every existing call
stays valid), which a tool that tracks dependencies has to propagate to its importers.

**What the gate found** (with the versions above, while the domain was built, on a machine with rootless Docker; not a
rule of the gate, and to be confirmed by every run):

- All eight tools pass every cold step on all three workloads, and every tool reports all fifteen seeds on the
  expected line.
- dmypy fails both re-check gates of httpx: after the change it reports the new error but no longer reports
  `httpx/_content.py:127: error: Unused "type: ignore" comment [unused-ignore]`, which mypy and a fresh
  `dmypy run` report on the unchanged project (mypy with its cache keeps it). Those two scenarios are therefore
  not measured for dmypy, with that finding as the reason, and dmypy gets no re-check index. Its other
  scenarios are measured.
- The watch modes of Pyright, basedpyright, ty and Pyrefly report exactly the change and its revert on all
  three workloads.

**What passing is evidence of.** On these three projects, in both CPU modes, the tool runs to completion, exits
as documented, reports fifteen errors that it can only find by resolving imports, the project's environment and
types across modules, reports nothing else that it would not report on the unchanged project, and, with its
incremental mechanism, reports exactly the difference that a change and its revert make.

**What it cannot show.** That the tools check the same code or the same rules, or that a diagnostic of a
baseline is right. That a tool checked every file (a tool that skipped files without seeds would pass). That its
incremental mechanism is correct for changes other than these six. That a tool's result on other projects is
consistent.

## Adding things

- **A version** of an existing tool: change its version in `[versions]` of its `impl.toml`. The image installs
  exactly that version (the harness passes `[checker] installer`, `package` and the `[versions]` entry to the
  shared `images/tool/Dockerfile`). Run `check`: a new version may change an exit code, a summary line (the
  `done` pattern of a watch mode) or the diagnostics of a seed.
- **A tool**: a new `implementations/<id>/impl.toml` (copy one) with `[versions]`, `[checker]` (package,
  installer, `format` of its output, `command` with `{paths}`, `error_exit` and `fail_on` as observed, `cache`
  paths to remove before a cold run, `[checker.single]` for its one-core setting, `[checker.recheck]` with its
  mechanism) and the same `[build]`. If its output is in none of the four formats of `checkers.py`, add a
  parser there, with a test on real output. A tool that is neither on PyPI nor on npm needs its own Dockerfile
  that starts `FROM` the `WORKLOADS` build argument.
- **A workload**: a directory `workloads/<id>/` with `workload.toml` (repository, full commit, `paths`, five
  `[[seeded_errors]]` with the line their error is reported on, `[recheck.local]` and `[recheck.wide]`) and
  `requirements.txt` with every package of its environment pinned (`pip freeze` of an environment the project's
  own instructions set up, without type checkers). Then four scenarios that name it, and their ids in both
  indexes of `[[derived]]` in `domain.toml` (a test fails otherwise). Adding a workload changes both indexes, so
  bump `methodology_version` and describe the new version in `[methodology.versions]`. Write the seeds first,
  then confirm that every tool reports each one on the same line; a seed whose result the tools disagree on is
  replaced, not adjusted per tool.

## Limits

- **CPU pinning needs rootful Docker.** The one-core scenarios rely on `--cpuset-cpus`. Rootless Docker does not
  delegate the cpuset controller to its containers: the flag is then dropped and the container sees every CPU
  of the machine. The harness compares `nproc` in the container with the CPUs it asked for and flags every
  measurement where they differ; such numbers are not one-core numbers. `benchmania doctor` refuses rootless
  Docker for the same reason.
- The Python and Node.js base images are referenced by tag, and their Debian packages (git) come from the live
  package repositories. The checkers are installed at exact versions, but their own transitive dependencies (for
  example mypy's `typing_extensions`, basedpyright's Node.js wheel) are not locked; the workloads' environments
  are. Every result bundle records the id of the image that was measured.
- The indexes are relative to the tools that have them in a run: adding or removing a tool can change every
  other tool's index. A measurement that carries a quality flag still counts in the medians; the flag is
  published next to it.
- Watch-mode CPU time is read from `/proc` in clock ticks (10 ms), so it is coarse for re-checks of a few
  tens of milliseconds.
- The check for leftover processes compares the process ids visible in the container before and after a
  command. It does not follow ancestry: a second `docker exec` into the container during a run would be reported
  (the harness starts none).

## Not compared, and deferred

- **SQLAlchemy** (`lib/sqlalchemy`, about 250,000 lines) was the first choice for a large workload: Zuban 0.11.1
  aborts on its mypy configuration (exit 101, "Setting "strict" not supported in inline configuration"; the
  configuration sets `strict` in a `[[tool.mypy.overrides]]` entry), in both of its modes, so it would fail the
  gate before anything is checked. Observed while the workloads were chosen, not part of any gate rule.
- **Textual** (about 82,000 lines of first-party code, with rich as a dependency) is a candidate for a fourth
  workload of a later methodology version.
- **Language servers** (LSP: Pylance/Pyright, basedpyright, ty, Pyrefly and Zuban all have one, mypy has none):
  what an editor uses, and the other kind of incremental checking. A measurement would open the project, send a
  `didChange` for the same one-line change and time the `publishDiagnostics` of the changed file and its
  dependents; it needs a small LSP client in the timer and its own design for when a result is complete.
- **Saving by rename.** Some editors save by writing a temporary file and renaming it over the original. In
  the one variant tried (a temporary file named `.<name>.<random>.bench-tmp` next to the source, then
  `os.replace`), Pyrefly 1.5.0's watch mode loaded the temporary file as a module and kept reporting it ("Failed
  to load") after it was gone, so its results after the change and after the revert were wrong; with an in-place
  write they are right. Other naming schemes and other tools were not tried this way. Observed while the timer
  was built (that is why it writes in place); not part of any gate rule.
- **Opt-in parallelism**: `mypy --num-workers`, `pyright --threads` and `basedpyright --threads`. They are not
  the default, and this domain measures defaults; they would be implementations of their own (`pyright-threads`),
  so that their numbers are never mistaken for the default's.
- **dmypy with a fine-grained cache** (`--cache-fine-grained`, then starting the daemon from that cache): a
  faster daemon start for repeated sessions; the cold scenarios here start it from nothing.
- Incremental runs after more than one change, or after a change in a file that does not exist yet, and changes
  that remove an error instead of adding one (the revert of each change covers the direction from error to no
  error, but untimed).
