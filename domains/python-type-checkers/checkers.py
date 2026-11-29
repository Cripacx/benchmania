"""Pure logic of the python-type-checkers domain: workload manifests, checker commands, diagnostics, the gate.

No Docker and no measurement here, so that all of it is unit tested (tests/test_python_type_checkers.py).

The checkers are independent implementations of the Python type system, not ports of one reference: on the same
project they report different diagnostics, and rightly so. The gate therefore never compares a tool with
another tool. It compares a tool with itself:

- its diagnostics on the unchanged project (the *baseline*, recorded per tool and workload, never expected),
- on a copy with errors seeded into it: every seeded error at its file and line, everything else unchanged,
- after a one-line change of a re-check scenario: exactly one more error at the changed line, and after
  reverting it exactly the baseline again.

A diagnostic is identified by file, line and severity, written as `httpx/_utils.py:15: error` (`file: error`
for one without a line). Columns, codes and messages are not compared: the tools disagree on all three for the
same mistake (mypy reports no column by default, each tool has its own codes).
"""

import re
import tomllib
from collections import Counter
from pathlib import Path

FORMATS = ("mypy", "pyright", "ty", "pyrefly")
MECHANISMS = ("cache", "daemon", "watch", "full")
SEVERITIES = ("error", "warning")  # what is counted; notes and information are not diagnostics of the project
CHANGES = ("local", "wide")
PLACEHOLDERS = ("{paths}", "{python}")
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07")

# One regular expression per output format; each line is matched on its own. `file`, `line` (may be missing)
# and `sev` are used. Paths are made relative to the working directory (pyright prints absolute ones).
_PATTERNS = {
    # mypy and zuban: `path.py:12: error: message  [code]`, also with columns (`path.py:12:5:` or with
    # --show-error-end `path.py:12:5:12:9:`) and without a line (`path.py: error: ...`). `note:` lines follow
    # an error and are not counted.
    "mypy": re.compile(r"^(?P<file>[^\s:][^:]*?\.pyi?)(?::(?P<line>\d+))?(?::\d+){0,3}: (?P<sev>error|warning|note): "),
    # pyright and basedpyright: an indented `/abs/path.py:12:5 - error: message (rule)` below a line with the
    # file name; a diagnostic of the whole file has no position (`/abs/path.py - error: ...`, `/abs/path.py: error`).
    "pyright": re.compile(r"^\s+(?P<file>\S.*?\.pyi?)(?::(?P<line>\d+):\d+)?(?: -|:) (?P<sev>error|warning|information): "),
    # ty --output-format concise: `path.py:12:5: error[rule] message`
    "ty": re.compile(r"^(?P<file>\S.*?\.pyi?):(?P<line>\d+):\d+: (?P<sev>error|warning|info)\[[\w-]+\] "),
    # pyrefly --output-format min-text: `ERROR path.py:12:5-9: message [code]` (` WARN`, the range may span lines)
    "pyrefly": re.compile(r"^\s*(?P<sev>ERROR|WARN|INFO) (?P<file>\S.*?\.pyi?):(?P<line>\d+):\d+(?:-(?:\d+:)?\d+)?: "),
}
_SEVERITY = {"error": "error", "warning": "warning", "warn": "warning", "note": "note", "information": "note",
             "info": "note"}


# --- diagnostics -------------------------------------------------------------------------------------------
def strip_ansi(text):
    return ANSI_RE.sub("", text)


def diagnostic_key(file, line, severity):
    return f"{file}:{line}: {severity}" if line is not None else f"{file}: {severity}"


def parse_diagnostics(text, fmt, cwd=""):
    """Diagnostic keys (errors and warnings) in the order printed. Everything else (summaries, notes, source
    snippets, a crash message) is skipped."""
    pattern = _PATTERNS[fmt]
    prefix = cwd.rstrip("/") + "/" if cwd else None
    keys = []
    for line in strip_ansi(text).splitlines():
        m = pattern.match(line.rstrip("\r"))
        if not m:
            continue
        severity = _SEVERITY[m["sev"].lower()]
        if severity not in SEVERITIES:
            continue
        file = m["file"]
        if prefix and file.startswith(prefix):
            file = file[len(prefix):]
        keys.append(diagnostic_key(file, int(m["line"]) if m["line"] else None, severity))
    return keys


def counts(keys):
    c = Counter(k.rsplit(": ", 1)[1] for k in keys)
    return {"errors": c.get("error", 0), "warnings": c.get("warning", 0)}


def located_at(key, file, line):
    return key.startswith(f"{file}:{line}: ")


def _differences(want, got, limit=5):
    want, got = Counter(want), Counter(got)
    problems = []
    unexpected, missing = list((got - want).elements()), list((want - got).elements())
    if unexpected:
        problems.append(f"{len(unexpected)} diagnostic(s) not in the baseline: " + "; ".join(sorted(unexpected)[:limit]))
    if missing:
        problems.append(f"{len(missing)} diagnostic(s) of the baseline missing: " + "; ".join(sorted(missing)[:limit]))
    return problems


def same_as_baseline(baseline, keys):
    """Problems (empty = the same diagnostics, each as often). Order does not matter: parallel checkers
    report files in any order."""
    return _differences(baseline, keys)


def seeded_problems(baseline, keys, seeds):
    """The run on the seeded copy: an error at every seed's file and line, and apart from those lines exactly the
    baseline (the seeds are appended at the end of their files, so no line of the baseline moves)."""
    problems = []
    lines = [(s["file"], s["line"]) for s in seeds]
    for f, n in lines:
        if not any(located_at(k, f, n) and k.endswith(": error") for k in keys):
            problems.append(f"seeded error not reported: no error at {f}:{n}")
    rest = [k for k in keys if not any(located_at(k, f, n) for f, n in lines)]
    return problems + _differences(baseline, rest)


def change_problems(baseline, keys, change):
    """The run after a re-check change: an error at the changed line, otherwise exactly the baseline. Diagnostics
    the baseline already has on that line (none, in the workloads as chosen) are kept out of the comparison."""
    f, n = change["file"], change["line"]
    problems = []
    if not any(located_at(k, f, n) and k.endswith(": error") for k in keys):
        problems.append(f"the change was not reported: no error at {f}:{n}")
    rest = [k for k in keys if not located_at(k, f, n)]
    return problems + _differences([k for k in baseline if not located_at(k, f, n)], rest)


def expected_exit(keys, checker):
    """The exit code the tool returns for these diagnostics: its error_exit if any of them has a severity it
    fails on (`fail_on`; ty and basedpyright also fail on warnings), otherwise 0."""
    fail_on = checker.get("fail_on", ["error"])
    return checker["error_exit"] if any(k.rsplit(": ", 1)[1] in fail_on for k in keys) else 0


def run_problems(run, keys, checker, expected=None):
    """Why one command run is not valid (empty = valid): a signal, an exit code that does not fit the
    diagnostics it printed, a process left behind, and with `expected` (the baseline) other diagnostics."""
    code = run["exit"]
    if code is not None and code < 0:
        return [f"killed by signal {-code}"]
    problems = []
    if expected is not None:
        problems += same_as_baseline(expected, keys)
    if code is not None and code != expected_exit(keys, checker):
        problems.append(f"exit code {code} where {expected_exit(keys, checker)} was expected for its diagnostics")
    if run.get("leftover"):
        problems.append("processes still present after the command returned: " + "; ".join(run["leftover"][:5]))
    if run.get("extra_results"):
        problems.append(f"{run['extra_results']} more complete result(s) followed within the quiet time: the one read "
                        "was not final")
    if run.get("timeout"):
        problems.append(f"no complete result within {run['timeout']} s")
    if problems and run.get("output", "").strip():
        problems.append("output ends with: " + strip_ansi(run["output"]).strip()[-300:])
    return problems


# --- commands ----------------------------------------------------------------------------------------------
def expand(args, workload, python):
    """Fill in the placeholders: {paths} becomes the workload's paths (one argument each), {python} the
    interpreter of the workload's environment."""
    out = []
    for a in args:
        if a == "{paths}":
            out += list(workload["paths"])
        else:
            out.append(a.replace("{python}", python))
    return out


def command(checker, workload, python, single=False):
    """argv and environment of a cold check, in the default mode or the one-core mode."""
    argv = expand(checker["command"], workload, python)
    env = dict(checker.get("env", {}))
    if single:
        s = checker.get("single", {})
        argv += expand(s.get("args", []), workload, python)
        env.update(s.get("env", {}))
    return argv, env


def recheck_command(checker, workload, python):
    r = checker["recheck"]
    argv = expand(r.get("command", checker["command"]), workload, python)
    return argv, dict(checker.get("env", {}))


def checker_problems(data):
    """Static checks of an implementation's [checker] table."""
    c = data.get("checker")
    if not isinstance(c, dict):
        return ["impl.toml needs a [checker] table (package, installer, command, format, error_exit, recheck)"]
    problems = []
    package = c.get("package")
    if not isinstance(package, str) or not package:
        problems.append("[checker] package must name the PyPI or npm package")
    elif not isinstance(data.get("versions", {}).get(package), str):
        problems.append(f"[versions] must give the exact version of '{package}' (it is what the image installs)")
    if c.get("installer") not in ("pip", "npm"):
        problems.append("[checker] installer must be pip or npm")
    if c.get("format") not in FORMATS:
        problems.append(f"[checker] format must be one of {', '.join(FORMATS)}")
    code = c.get("error_exit")
    if not isinstance(code, int) or isinstance(code, bool) or not 1 <= code <= 255:
        problems.append("[checker] error_exit must be the exit code (1-255) the tool returns when it reports errors")
    fail_on = c.get("fail_on", ["error"])
    if not isinstance(fail_on, list) or not fail_on or not set(fail_on) <= set(SEVERITIES) or "error" not in fail_on:
        problems.append("[checker] fail_on must list the severities the tool exits with error_exit for "
                        "(\"error\", and \"warning\" if warnings make it fail as well)")
    if not _strings(c.get("command")):
        problems.append("[checker] command must be a non-empty list of strings")
    elif "{paths}" not in c["command"]:
        problems.append("[checker] command must contain {paths} (the workload's paths, as a user passes them)")
    if not _env(c.get("env", {})):
        problems.append("[checker] env must map names to strings")
    if not isinstance(c.get("cache", []), list) or not all(isinstance(p, str) and p and not p.startswith("/")
                                                            and ".." not in p for p in c.get("cache", [])):
        problems.append("[checker] cache must list paths relative to the project (removed before every cold run)")
    single = c.get("single", {})
    if not isinstance(single, dict) or set(single) - {"args", "env", "note"} or \
            not isinstance(single.get("args", []), list) or not _env(single.get("env", {})):
        problems.append("[checker.single] may only have args (a list), env (a table) and note")
    if "stop" in c and not _strings(c["stop"]):
        problems.append("[checker] stop must be a non-empty list of strings")
    r = c.get("recheck")
    if not isinstance(r, dict):
        problems.append("[checker.recheck] is required: mechanism = cache, daemon, watch or full")
    else:
        m = r.get("mechanism")
        if m not in MECHANISMS:
            problems.append(f"[checker.recheck] mechanism must be one of {', '.join(MECHANISMS)}")
        if m == "watch":
            if not _strings(r.get("command")) or "{paths}" not in r["command"]:
                problems.append("[checker.recheck] a watch mode needs its command (with {paths})")
            try:
                re.compile(r.get("done", ""))
                if not r.get("done"):
                    raise re.error("empty")
            except (re.error, TypeError):
                problems.append("[checker.recheck] a watch mode needs `done`, a regular expression for the line "
                                "that ends one complete result")
        if m == "daemon" and "stop" not in c:
            problems.append("[checker] a daemon needs `stop`, the command that stops it")
        if "command" in r and not _strings(r["command"]):
            problems.append("[checker.recheck] command must be a non-empty list of strings")
        if not isinstance(r.get("note", ""), str):
            problems.append("[checker.recheck] note must be a string")
    args = list(c.get("command") or []) + list(single.get("args", []) if isinstance(single, dict) else []) + \
        list((r or {}).get("command", []) if isinstance(r, dict) else [])
    for a in args:
        if isinstance(a, str):
            for ph in re.findall(r"\{[^}]*\}", a):
                if ph not in PLACEHOLDERS:
                    problems.append(f"[checker] unknown placeholder {ph} (known: {', '.join(PLACEHOLDERS)})")
    return problems


def _strings(v):
    return isinstance(v, list) and bool(v) and all(isinstance(a, str) and a for a in v)


def _env(v):
    return isinstance(v, dict) and all(isinstance(k, str) and isinstance(x, str) for k, x in v.items())


# --- workloads and scenarios -------------------------------------------------------------------------------
WORKLOAD_KEYS = ("title", "repository", "commit")


def load_workloads(directory):
    """{id: manifest} for every workloads/<id>/workload.toml."""
    out = {}
    for p in sorted(Path(directory).glob("*/workload.toml")):
        with open(p, "rb") as f:
            out[p.parent.name] = {**tomllib.load(f), "id": p.parent.name, "path": p.parent}
    return out


def workload_problems(w):
    where = f"workloads/{w['id']}/workload.toml"
    problems = [f"{where}: missing '{k}'" for k in WORKLOAD_KEYS if not isinstance(w.get(k), str) or not w[k]]
    if isinstance(w.get("commit"), str) and not re.fullmatch(r"[0-9a-f]{40}", w["commit"]):
        problems.append(f"{where}: commit must be a full 40-character commit id")
    if not _strings(w.get("paths")) or any(p.startswith("/") or ".." in p for p in w.get("paths") or []):
        problems.append(f"{where}: paths must list the directories to check, relative to the repository root")
    if not (w["path"] / "requirements.txt").is_file():
        problems.append(f"{where}: requirements.txt (the pinned dependencies) not found next to it")
    problems += _seed_problems(where, w.get("seeded_errors"))
    problems += _change_problems(where, w.get("recheck"), w.get("seeded_errors") or [])
    return problems


def _position_ok(file, line):
    return isinstance(file, str) and file.endswith(".py") and not file.startswith("/") and ".." not in file and \
        isinstance(line, int) and not isinstance(line, bool) and line > 0


def _seed_problems(where, seeds):
    """[[seeded_errors]]: each one appended to a file of its own, with the line its error is reported on."""
    if not isinstance(seeds, list) or not seeds:
        return [f"{where}: [[seeded_errors]] must list the errors seeded into the workload"]
    problems, files = [], []
    for i, seed in enumerate(seeds, 1):
        at = f"{where}: seeded error {i}"
        if not isinstance(seed, dict) or not all(isinstance(seed.get(k), str) and seed[k]
                                                   for k in ("intent", "file", "append")):
            problems.append(f"{at} needs intent, file and append")
            continue
        files.append(seed["file"])
        if not _position_ok(seed["file"], seed.get("line")):
            problems.append(f"{at}: file must be a relative .py path and line the line its error is reported on")
        if not seed["append"].startswith("\n") or not seed["append"].endswith("\n"):
            problems.append(f"{at}: append must start and end with a newline")
        if "benchseed" not in seed["append"]:
            problems.append(f"{at}: append must define a name containing 'benchseed'")
    for f, n in Counter(files).items():
        if n > 1:
            problems.append(f"{where}: {n} seeded errors in {f}; each must have a file of its own")
    return problems


def _change_problems(where, recheck, seeds):
    """[recheck.local] and [recheck.wide]: one line replaced in place by another of a different length (mypy's
    cache notices a change by size and modification time, and both can happen within the same second)."""
    if not isinstance(recheck, dict) or set(recheck) != set(CHANGES):
        return [f"{where}: [recheck.local] and [recheck.wide] are required (and nothing else under [recheck])"]
    problems = []
    for kind in CHANGES:
        ch, at = recheck[kind], f"{where}: [recheck.{kind}]"
        if not isinstance(ch, dict) or not all(isinstance(ch.get(k), str) for k in ("intent", "file", "old", "new")):
            problems.append(f"{at} needs intent, file, line, old and new")
            continue
        if not _position_ok(ch["file"], ch.get("line")):
            problems.append(f"{at}: file must be a relative .py path and line a line number")
        if "\n" in ch["old"] or "\n" in ch["new"]:
            problems.append(f"{at}: old and new are single lines (without the newline)")
        if len(ch["old"]) == len(ch["new"]):
            problems.append(f"{at}: new must have another length than old")
        if "benchseed" not in ch["new"]:
            problems.append(f"{at}: new must contain a name with 'benchseed'")
        if any(s.get("file") == ch["file"] for s in seeds if isinstance(s, dict)):
            problems.append(f"{at}: {ch['file']} also has a seeded error; use another file")
    if all(isinstance(recheck.get(k), dict) for k in CHANGES) and \
            recheck["local"].get("file") == recheck["wide"].get("file"):
        problems.append(f"{where}: the local and the wide change must be in different files")
    return problems


def scenario_problems(kind, params, workloads):
    problems = []
    if params.get("workload") not in workloads:
        problems.append(f"unknown workload '{params.get('workload')}' (known: {', '.join(sorted(workloads))})")
    cpus = params.get("cpus")
    if cpus is not None and (not isinstance(cpus, int) or isinstance(cpus, bool) or cpus < 1):
        problems.append("cpus must be a positive whole number")
    if kind == "check" and params.get("mode") not in ("default", "single"):
        problems.append("mode must be default or single")
    if kind == "re-check" and params.get("change") not in CHANGES:
        problems.append(f"change must be one of {', '.join(CHANGES)}")
    return problems
