"""Pure logic of the python-type-checkers domain: output parsers, the gate, commands from manifests, the timer."""

import copy
import importlib.util
import os
import re
import sys
import time

import pytest

from benchcore import manifest

from conftest import ROOT

DOMAIN = ROOT / "domains" / "python-type-checkers"


def _load(name):
    spec = importlib.util.spec_from_file_location(f"test_python_type_checkers_{name.replace('/', '_')}",
                                                  DOMAIN / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


C = _load("checkers")

# Excerpts of real output on httpx at e347fb5e (from the feasibility runs), one per format.
MYPY = ('rich/pretty.py:19: error: Cannot find implementation or library stub for module named "attr"  [import-not-found]\n'
        'rich/pretty.py:19: note: Did you mean "attrs"?\n'
        "rich/pretty.py:19: note: See https://mypy.readthedocs.io/en/stable/running_mypy.html#missing-imports\n"
        "httpx/_config.py:101:5: error: Cannot determine type of \"connect\"  [has-type]\n"
        "httpx/_config.py:102:5:102:9: error: Cannot determine type of \"read\"  [has-type]\n"
        "httpx/__init__.py: error: Duplicate module named \"httpx\"\n"
        "Found 1 error in 1 file (checked 100 source files)\n")
PYRIGHT = ("/w/httpx/httpx/__init__.py\n"
           "  /w/httpx/httpx/__init__.py: error: Cycle detected in import chain\n"
           "    /w/httpx/httpx/__init__.py\n"
           "    /w/httpx/httpx/_transports/default.py (reportImportCycles)\n"
           "  /w/httpx/httpx/__init__.py:22:13 - warning: Implicit string concatenation not allowed (reportImplicitStringConcatenation)\n"
           "/w/httpx/httpx/_content.py\n"
           '  /w/httpx/httpx/_content.py:57:34 - error: Cannot access attribute "read" for class "Iterable[bytes]"\n'
           '    Attribute "read" is unknown (reportAttributeAccessIssue)\n'
           "  /w/httpx/httpx/_content.py:60:38 - information: Import is not accessed\n"
           "71 errors, 736 warnings, 0 notes\n")
TY = ("httpx/__init__.py:18:26: warning[unused-type-ignore-comment] Unused blanket `type: ignore` directive\n"
      "httpx/_content.py:57:21: error[not-callable] Object of type `object` is not callable\n"
      "httpx/_utils.py:88:12: info[revealed-type] Revealed type: `int`\n"
      "\x1b[H\x1b[2J\x1b[3Jhttpx/_utils.py:15:67: error[invalid-parameter-default] Default value of type `Literal[\"x\"]` is not assignable to annotated parameter type `int`\n"
      "Found 32 diagnostics\n")
PYREFLY = (" WARN httpx/_api.py:123:1-16: Call to deprecated overload `contextlib.contextmanager` [deprecated]\n"
           "ERROR httpx/_decoders.py:142:16-28: Object of class `NoneType` has no attribute `error` [missing-attribute]\n"
           "ERROR httpx/_models.py:12:5-13:7: Spans two lines [bad-argument-type]\n"
           " INFO 14 errors (10 warnings, 12 suppressed)\n"
           "No `pyrefly.toml` found — using settings imported from `[tool.mypy]` in your `pyproject.toml` (preset: legacy).\n")


@pytest.fixture(scope="module")
def domain():
    return manifest.load_all(ROOT)["python-type-checkers"]


def run(output="", exit=0, **kw):
    return {"output": output, "exit": exit, **kw}


# --- parsing -----------------------------------------------------------------------------------------------
def test_parse_mypy_skips_notes_and_summary_and_keeps_lines_without_a_position():
    assert C.parse_diagnostics(MYPY, "mypy") == [
        "rich/pretty.py:19: error", "httpx/_config.py:101: error", "httpx/_config.py:102: error",
        "httpx/__init__.py: error"]


def test_parse_pyright_relativizes_paths_and_skips_continuations_and_information():
    assert C.parse_diagnostics(PYRIGHT, "pyright", "/w/httpx") == [
        "httpx/__init__.py: error", "httpx/__init__.py:22: warning", "httpx/_content.py:57: error"]


def test_parse_ty_concise_strips_the_clear_screen_of_its_watch_mode():
    assert C.parse_diagnostics(TY, "ty") == ["httpx/__init__.py:18: warning", "httpx/_content.py:57: error",
                                             "httpx/_utils.py:15: error"]


def test_parse_pyrefly_min_text_with_ranges():
    assert C.parse_diagnostics(PYREFLY, "pyrefly") == [
        "httpx/_api.py:123: warning", "httpx/_decoders.py:142: error", "httpx/_models.py:12: error"]


def test_counts():
    assert C.counts(C.parse_diagnostics(PYRIGHT, "pyright", "/w/httpx")) == {"errors": 2, "warnings": 1}


# --- the gate ----------------------------------------------------------------------------------------------
BASE = ["a.py:3: error", "a.py:3: error", "b.py:9: warning", "c.py: error"]
SEEDS = [{"file": "a.py", "line": 20}, {"file": "d/e.py", "line": 7}]


def test_same_as_baseline_ignores_order_but_counts_duplicates():
    assert C.same_as_baseline(BASE, list(reversed(BASE))) == []
    assert C.same_as_baseline(BASE, BASE[1:]) == ["1 diagnostic(s) of the baseline missing: a.py:3: error"]
    assert C.same_as_baseline(BASE, BASE + ["x.py:1: warning"]) == ["1 diagnostic(s) not in the baseline: x.py:1: warning"]


def test_every_seed_must_be_reported_as_an_error_at_its_line():
    good = BASE + ["a.py:20: error", "a.py:20: warning", "d/e.py:7: error"]
    assert C.seeded_problems(BASE, good, SEEDS) == []
    missing = BASE + ["a.py:20: error"]
    assert C.seeded_problems(BASE, missing, SEEDS) == ["seeded error not reported: no error at d/e.py:7"]
    off_by_one = BASE + ["a.py:20: error", "d/e.py:8: error"]
    problems = C.seeded_problems(BASE, off_by_one, SEEDS)
    assert problems[0] == "seeded error not reported: no error at d/e.py:7"
    assert "1 diagnostic(s) not in the baseline: d/e.py:8: error" in problems
    only_a_warning = BASE + ["a.py:20: error", "d/e.py:7: warning"]
    assert C.seeded_problems(BASE, only_a_warning, SEEDS) == ["seeded error not reported: no error at d/e.py:7"]


def test_a_seed_that_changes_diagnostics_elsewhere_fails():
    """A tool that stops checking after the first error, or one whose seeds cascade, does not pass."""
    cascade = BASE[1:] + ["a.py:20: error", "d/e.py:7: error"]
    assert C.seeded_problems(BASE, cascade, SEEDS) == ["1 diagnostic(s) of the baseline missing: a.py:3: error"]


CHANGE = {"file": "u.py", "line": 15}


def test_a_change_must_add_an_error_at_its_line_and_nothing_else():
    assert C.change_problems(BASE, BASE + ["u.py:15: error"], CHANGE) == []
    assert C.change_problems(BASE, BASE, CHANGE) == ["the change was not reported: no error at u.py:15"]


def test_a_stale_cache_fails_the_change_gate():
    """dmypy, observed on httpx: after the change it reported the new error but dropped an unchanged one."""
    stale = [k for k in BASE if k != "c.py: error"] + ["u.py:15: error"]
    assert C.change_problems(BASE, stale, CHANGE) == ["1 diagnostic(s) of the baseline missing: c.py: error"]


def test_exit_code_must_fit_the_diagnostics():
    mypy = {"error_exit": 1, "fail_on": ["error"]}
    ty = {"error_exit": 1, "fail_on": ["error", "warning"]}
    warnings = ["b.py:9: warning"]
    assert C.expected_exit(warnings, mypy) == 0 and C.expected_exit(warnings, ty) == 1
    assert C.expected_exit([], ty) == 0 and C.expected_exit(BASE, mypy) == 1
    assert C.run_problems(run(exit=1), [], ty, []) == ["exit code 1 where 0 was expected for its diagnostics"]
    assert C.run_problems(run(exit=0), warnings, mypy, warnings) == []


def test_crashes_timeouts_and_leftovers_are_never_valid():
    mypy = {"error_exit": 1}
    assert C.run_problems(run(exit=-9), [], mypy) == ["killed by signal 9"]
    crash = C.run_problems(run("thread 'main' panicked at src/lib.rs:1:1", 101), [], mypy)
    assert crash[0].startswith("exit code 101") and "panicked" in crash[-1]
    assert C.run_problems(run(exit=None, timeout=900), [], mypy)[0] == "no complete result within 900 s"
    assert C.run_problems(run(leftover=["17 dmypy S"]), [], mypy) == [
        "processes still present after the command returned: 17 dmypy S"]


def test_the_gate_catches_a_tool_that_does_not_see_the_environment():
    """ty without the workload's environment (observed on httpx): `httpcore` is unresolved, so the seed that
    assigns an httpcore.ConnectionPool to an int is not reported."""
    w = C.load_workloads(DOMAIN / "workloads")["httpx"]
    seed = next(s for s in w["seeded_errors"] if "httpcore" in s["append"])
    others = [f"{s['file']}:{s['line']}: error" for s in w["seeded_errors"] if s is not seed]
    problems = C.seeded_problems([], others, w["seeded_errors"])
    assert problems == [f"seeded error not reported: no error at {seed['file']}:{seed['line']}"]


# --- commands and manifests --------------------------------------------------------------------------------
def test_commands_are_built_from_the_manifests(domain):
    w = C.load_workloads(DOMAIN / "workloads")["trio"]
    py = "/workloads/trio/.venv/bin/python"
    mypy = domain.implementation("mypy").data["checker"]
    assert C.command(mypy, w, py) == (["mypy", "--python-executable", py, "src/trio"], {})
    assert C.command(mypy, w, py, single=True) == C.command(mypy, w, py)
    ty = domain.implementation("ty").data["checker"]
    assert C.command(ty, w, py, single=True) == (["ty", "check", "--output-format", "concise", "src/trio"],
                                                 {"TY_MAX_PARALLELISM": "1"})
    pyrefly = domain.implementation("pyrefly").data["checker"]
    assert C.command(pyrefly, w, py, single=True)[0][-2:] == ["--threads", "1"]
    assert C.recheck_command(domain.implementation("pyright").data["checker"], w, py)[0] == [
        "pyright", "--watch", "src/trio"]


def test_every_implementation_is_valid_and_published_with_its_commands(domain):
    for impl in domain.implementations:
        assert C.checker_problems(impl.data) == [], impl.id
        public = impl.to_public()
        assert public["checker"]["command"] and public["checker"]["recheck"]["mechanism"] in C.MECHANISMS
        assert public["versions"][public["checker"]["package"]], impl.id
        assert "build" not in public


def test_the_watch_markers_match_the_summary_lines_the_tools_print(domain):
    lines = {"pyright": ["15 errors, 0 warnings, 0 informations ", "1 error, 1 warning, 0 informations"],
             "basedpyright": ["71 errors, 736 warnings, 0 notes", "0 errors, 0 warnings, 0 notes "],
             "ty": ["Found 32 diagnostics", "Found 1 diagnostic", "All checks passed!"],
             "pyrefly": [" INFO 14 errors (10 warnings, 12 suppressed)", " INFO 0 errors", " INFO 1 error",
                         " INFO 1,872 errors (55 warnings, 342 suppressed)"]}  # pip: with a thousands separator
    for iid, examples in lines.items():
        done = re.compile(domain.implementation(iid).data["checker"]["recheck"]["done"], re.M)
        for line in examples:
            assert done.search(line), (iid, line)
        assert not done.search(" INFO Watching for files in /w/httpx/httpx"), iid
        assert not done.search("Watching for file changes..."), iid


def test_mechanisms_and_variants_say_what_they_are(domain):
    mech = {i.id: i.data["checker"]["recheck"]["mechanism"] for i in domain.implementations}
    assert mech == {"mypy": "cache", "dmypy": "daemon", "pyright": "watch", "basedpyright": "watch", "ty": "watch",
                    "pyrefly": "watch", "zuban": "full", "zuban-mypy": "full"}
    assert domain.implementation("ty").data["variant"] == "pre-release" and "beta" in domain.implementation("ty").name
    assert "experimental" in domain.implementation("pyrefly").data["description"]
    for iid in ("zuban", "zuban-mypy"):
        assert any("full check" in n for n in domain.implementation(iid).data["notes"]), iid


def test_checker_problems():
    good = {"versions": {"ty": "1.0"}, "checker": {
        "package": "ty", "installer": "pip", "format": "ty", "command": ["ty", "check", "{paths}"], "error_exit": 1,
        "recheck": {"mechanism": "watch", "command": ["ty", "check", "--watch", "{paths}"], "done": "^Found"}}}
    assert C.checker_problems(good) == []
    bad = copy.deepcopy(good)
    bad["checker"].update(installer="conda", format="json", command=["ty", "{project}"], error_exit=0,
                          fail_on=["warning"], cache=["/abs"], env={"A": 1})
    bad["checker"]["recheck"] = {"mechanism": "lsp"}
    del bad["versions"]["ty"]
    text = "\n".join(C.checker_problems(bad))
    for part in ("exact version of 'ty'", "installer must be", "format must be", "error_exit must be", "fail_on",
                 "must contain {paths}", "env must map", "cache must list", "mechanism must be",
                 "unknown placeholder {project}"):
        assert part in text, part
    watch = copy.deepcopy(good)
    del watch["checker"]["recheck"]["done"]
    assert any("needs `done`" in p for p in C.checker_problems(watch))
    daemon = copy.deepcopy(good)
    daemon["checker"]["recheck"] = {"mechanism": "daemon"}
    assert any("needs `stop`" in p for p in C.checker_problems(daemon))
    assert C.checker_problems({}) == [
        "impl.toml needs a [checker] table (package, installer, command, format, error_exit, recheck)"]


# --- workloads and scenarios -------------------------------------------------------------------------------
def test_workloads_are_complete():
    workloads = C.load_workloads(DOMAIN / "workloads")
    assert set(workloads) == {"httpx", "trio", "pip"}
    for w in workloads.values():
        assert C.workload_problems(w) == [], w["id"]
        seeds = w["seeded_errors"]
        assert len(seeds) == 5, w["id"]
        assert len({s["file"] for s in seeds}) == len(seeds), w["id"]
        names = [re.search(r"(?:^|\n)(?:def )?(benchseed_\w+)", s["append"])[1] for s in seeds]
        assert len(set(names)) == len(names), names
        for s in seeds:
            # one statement on one line, so that every tool reports it on the same line
            assert s["append"].count("\n") == 2 and s["append"].startswith("\n"), s["file"]
        for kind in C.CHANGES:
            ch = w["recheck"][kind]
            assert ch["file"] not in {s["file"] for s in seeds}
            assert len(ch["old"]) != len(ch["new"]) and "\n" not in ch["new"]
    for wid in ("trio", "pip"):  # spread over the package: every seed in a directory of its own
        seeds = workloads[wid]["seeded_errors"]
        assert len({s["file"].rsplit("/", 1)[0] for s in seeds}) == len(seeds), wid
    # pip: nothing seeded where the project's mypy configuration ignores errors
    assert not any("_vendor" in s["file"] or "_jaraco_text" in s["file"] for s in workloads["pip"]["seeded_errors"])


def _seed(**kw):
    return {"intent": "x", "file": "src/a.py", "line": 3, "append": "\nbenchseed_a: int = ''\n", **kw}


def _changes(**kw):
    return {"local": {"intent": "x", "file": "l.py", "line": 4, "old": "", "new": "    benchseed: int = ''"},
            "wide": {"intent": "x", "file": "w.py", "line": 1, "old": "def f() -> int:",
                     "new": "def f(benchseed: int = '') -> int:"}, **kw}


def test_workload_problems(tmp_path):
    w = {"id": "x", "path": tmp_path, "title": "X", "repository": "r", "commit": "abc", "paths": [],
         "seeded_errors": [{"file": "a.py"}], "recheck": {"local": {}}}
    text = "\n".join(C.workload_problems(w))
    for part in ("full 40-character commit", "paths must list", "requirements.txt", "needs intent, file and append",
                 "[recheck.local] and [recheck.wide] are required"):
        assert part in text, part


def test_seed_and_change_problems():
    assert C._seed_problems("w", [_seed()]) == []
    cases = {"append must start and end with a newline": _seed(append="benchseed = 1"),
             "relative .py path": _seed(line=0),
             "a name containing 'benchseed'": _seed(append="\nx: int = ''\n")}
    for part, seed in cases.items():
        assert any(part in p for p in C._seed_problems("w", [seed])), part
    assert C._seed_problems("w", [_seed(), _seed()]) == ["w: 2 seeded errors in src/a.py; each must have a file of its own"]
    assert C._change_problems("w", _changes(), [_seed()]) == []
    same_length = _changes(local={**_changes()["local"], "new": ""})
    assert any("another length" in p for p in C._change_problems("w", same_length, []))
    in_seed_file = _changes(local={**_changes()["local"], "file": "src/a.py"})
    assert any("also has a seeded error" in p for p in C._change_problems("w", in_seed_file, [_seed()]))
    one_file = _changes(wide={**_changes()["wide"], "file": "l.py"})
    assert any("different files" in p for p in C._change_problems("w", one_file, []))


def test_scenario_problems():
    workloads = {"httpx": {}}
    assert C.scenario_problems("check", {"workload": "httpx", "mode": "default", "cpus": 4}, workloads) == []
    assert C.scenario_problems("re-check", {"workload": "httpx", "change": "wide"}, workloads) == []
    text = "\n".join(C.scenario_problems("check", {"workload": "nope", "mode": "fast", "cpus": 0}, workloads) +
                     C.scenario_problems("re-check", {"workload": "httpx", "change": "huge"}, workloads))
    for part in ("unknown workload 'nope'", "mode must be", "cpus must be", "change must be one of"):
        assert part in text, part


def test_the_two_indexes_cover_their_own_scenarios_and_never_overlap(domain):
    """Cold checks and re-checks are different numbers; an agent must not get one inside the other."""
    derived = {d["id"]: d for d in domain.data["derived"]}
    cold = {s.id for s in domain.scenarios if s.kind == "check"}
    re_checks = {s.id for s in domain.scenarios if s.kind == "re-check"}
    assert set(derived["check_index"]["scenarios"]) == cold and derived["check_index"]["metric"] == "wall_ms"
    assert set(derived["recheck_index"]["scenarios"]) == re_checks and derived["recheck_index"]["metric"] == "recheck_ms"
    assert not cold & re_checks
    assert set(derived["peak_rss_max_mib"]["scenarios"]) == cold
    assert set(derived["recheck_peak_rss_max_mib"]["scenarios"]) == re_checks
    workloads = C.load_workloads(DOMAIN / "workloads")
    assert {(s.params["workload"], s.params["mode"]) for s in domain.scenarios if s.id in cold} == {
        (w, m) for w in workloads for m in ("default", "single")}
    assert {(s.params["workload"], s.params["change"]) for s in domain.scenarios if s.id in re_checks} == {
        (w, c) for w in workloads for c in C.CHANGES}
    for s in domain.scenarios:
        if s.kind == "re-check":
            assert "Not part of the cold check speed index" in s.description, s.id


def test_the_domain_stays_an_example_until_it_has_a_run(domain):
    assert domain.status == "example"
    assert "not doing the same work" in domain.data["ranking_note"]


def test_workloads_dockerfile_has_one_stage_per_workload():
    H = _load("harness")
    h = H.CheckerHarness.__new__(H.CheckerHarness)
    h.base_tag = "bench-python-type-checkers-base"
    h.workloads = C.load_workloads(DOMAIN / "workloads")
    text = h._workloads_dockerfile()
    for wid, w in h.workloads.items():
        assert f"FROM bench-python-type-checkers-base AS {wid}\n" in text
        assert f"sh /bench/fetch.sh {w['repository']} {w['commit']} /workloads/{wid} " in text
        assert f"sh /bench/venv.sh /workloads/{wid} /bench/workloads/{wid}/requirements.txt" in text
        assert f"COPY --from={wid} /workloads/{wid} /workloads/{wid}\n" in text


# --- the harness with a fake container ---------------------------------------------------------------------
class _Docker:
    def __init__(self):
        self.execs = []

    def remove(self, name):
        pass

    def exec(self, name, *cmd, **kw):
        self.execs.append(cmd)


def _harness(domain, steal=0.0):
    H = _load("harness")
    h = H.CheckerHarness.__new__(H.CheckerHarness)
    h.ctx = type("Ctx", (), {"docker": _Docker(), "domain": domain, "log": staticmethod(lambda msg: None)})()
    h.name, h.max_steal, h.max_retries = "c", 2.0, 2
    h.defaults = {"warmup": 1, "repetitions": 2, "timeout": 60}
    h.workloads = C.load_workloads(DOMAIN / "workloads")
    h.baselines, h.recheck_gate, h.cpu_seen = {}, {}, {}
    h._cpus = lambda s: (["0"], 1)
    h._start = lambda impl, cpus: None
    h._environment_problems = lambda: []

    class Window:
        def __init__(self, *a, **kw):
            self.steal, self.load, self.mhz = steal, None, []

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    return H, h, Window


def _mypy_output(keys):
    return "".join(f"{k}: message  [code]\n" for k in keys)


def test_check_appends_every_seed_and_keeps_rechecks_that_fail_out_of_the_measurement(domain):
    impl = domain.implementation("dmypy")
    H, h, _ = _harness(domain)
    appended, total = [], []
    h._start = lambda impl, cpus: appended.clear()  # a fresh container: the seeds of the last one are gone
    h.ctx.docker.exec = lambda name, *cmd, **kw: (appended.append(cmd[-1]), total.append(cmd[-1]))
    base = {"httpx": ["httpx/_content.py:127: error"], "trio": [], "pip": ["src/pip/x.py:1: error"]}

    def fake_time(spec):
        w = spec["cwd"].rsplit("/", 1)[1]
        if spec["kind"] == "cold":
            seeded = [f"{s['file']}:{s['line']}: error" for s in h.workloads[w]["seeded_errors"]
                      if f"/workloads/{w}/{s['file']}" in appended]
            keys = base[w] + seeded
            return [run(_mypy_output(keys), 1 if keys else 0, leftover=[])]
        change = f"{spec['edit']['file']}:{spec['edit']['line']}: error"
        after = [change] if w == "httpx" else base[w] + [change]  # the stale daemon of httpx drops one
        out = lambda keys: run(_mypy_output(keys), 1 if keys else 0)
        return {"prime": out(base[w]), "runs": [{"edit": out(after), "revert": out(base[w])}], "leftover": []}

    h._time = fake_time
    assert h.check(impl) == []
    assert len(total) == 2 * sum(len(w["seeded_errors"]) for w in h.workloads.values())
    assert set(h.recheck_gate) == {("dmypy", "httpx-recheck-local"), ("dmypy", "httpx-recheck-wide")}
    assert "1 diagnostic(s) of the baseline missing: httpx/_content.py:127: error" in h.recheck_gate[
        ("dmypy", "httpx-recheck-wide")][0]
    h._measure_cold = lambda impl, s: ({"wall_ms": 1.0}, {"flags": []})
    h._measure_recheck = lambda impl, s: ({"recheck_ms": 1.0}, {"flags": []})
    res = h.measure(impl, domain.scenarios, 1)
    assert "httpx-recheck-wide" not in res["scenarios"] and "trio-recheck-wide" in res["scenarios"]
    assert res["quality"]["httpx-recheck-wide"]["flags"][0].startswith("not measured: failed the re-check gate: ")


def test_a_tool_that_misses_a_seed_is_excluded(domain):
    impl = domain.implementation("mypy")
    H, h, _ = _harness(domain)
    h._time = lambda spec: [run("", 0, leftover=[])]  # never reports anything
    problems = h.check(impl)
    assert problems and all(" with seeded errors: " in p for p in problems)
    assert any("seeded error not reported: no error at httpx/_api.py:440" in p for p in problems)


def test_an_attempt_repeated_for_steal_is_verified_first(domain, monkeypatch):
    H, h, Window = _harness(domain, steal=9.0)
    monkeypatch.setattr(H.collectors, "Window", Window)
    impl = domain.implementation("mypy")
    h.baselines[("mypy", "httpx")] = []
    s = next(s for s in domain.scenarios if s.id == "httpx-check")
    calls = []

    def bad(spec):
        calls.append(spec)
        return [run("", 0, wall_ms=1.0, cpu_ms=1.0, maxrss_kib=1024, leftover=[])] * 2 + [run("", 134, wall_ms=1.0)]

    h._time = bad
    with pytest.raises(RuntimeError, match=r"^attempt 1: timed run 3: exit code 134"):
        h._measure_cold(impl, s)
    assert len(calls) == 1
    good = [run("", 0, wall_ms=2.0, cpu_ms=3.0, maxrss_kib=2048, leftover=[])] * 3
    h._time = lambda spec: calls.append(spec) or good
    m, q = h._measure_cold(impl, s)
    assert len(calls) == 1 + 3 and q["attempts"] == 3 and m["wall_ms"] == 2.0
    assert m["baseline_errors"] == 0 and any("hypervisor steal" in f for f in q["flags"])
    assert q["removed_before_every_run"][0] == ".mypy_cache"


def test_a_full_recheck_is_flagged_and_the_daemons_memory_counts(domain, monkeypatch):
    H, h, Window = _harness(domain)
    monkeypatch.setattr(H.collectors, "Window", Window)
    s = next(s for s in domain.scenarios if s.id == "trio-recheck-local")
    change = h.workloads["trio"]["recheck"]["local"]
    edit = run(_mypy_output([f"{change['file']}:{change['line']}: error"]), 1, wall_ms=5.0, cpu_ms=4.0,
               maxrss_kib=10 * 1024)
    revert = run("", 0, wall_ms=6.0, cpu_ms=4.0, maxrss_kib=10 * 1024)
    result = {"prime": run("", 0, wall_ms=50.0), "runs": [{"edit": edit, "revert": revert}] * 3,
              "persistent_hwm_kib": 300 * 1024, "persistent": ["9 dmypy S"], "leftover": []}
    h._time = lambda spec: result
    for iid in ("zuban", "dmypy"):
        h.baselines[(iid, "trio")] = []
        m, q = h._measure_recheck(domain.implementation(iid), s)
        assert m["recheck_ms"] == 5.0 and m["first_check_ms"] == 50.0
        assert ("no incremental mode, full re-check" in q["flags"]) == (iid == "zuban")
    assert m["peak_rss_mib"] == 300.0 and q["mechanism"] == "daemon"


# --- the timer ---------------------------------------------------------------------------------------------
def test_timer_replaces_one_line_and_lists_processes_left_behind(tmp_path):
    T = _load("images/tool/timer")
    assert T.replace_line("a\nb\nc\n", 2, "b", "bb") == "a\nbb\nc\n"
    with pytest.raises(SystemExit):
        T.replace_line("a\nb\n", 1, "b", "x")
    f = tmp_path / "m.py"
    f.write_text("x\n", encoding="utf-8")
    T.write_in_place(str(f), "y\n")
    assert f.read_text(encoding="utf-8") == "y\n" and [p.name for p in tmp_path.iterdir()] == ["m.py"]
    for pid, stat in ((1, "1 (sleep) S 0 1"), (41, "41 (dmypy) S 1 41")):
        (tmp_path / str(pid)).mkdir()
        (tmp_path / str(pid) / "stat").write_text(stat, encoding="utf-8")
    after = T.processes(str(tmp_path))
    assert T.leftover({1: "1 sleep S"}, after, 40) == ["41 dmypy S"]


@pytest.mark.skipif(sys.platform != "linux", reason="the timer reads /proc")
def test_timer_watch_mode_reads_one_result_per_change(tmp_path, monkeypatch):
    """A fake watch tool that prints a result after every change of the file: the timer times each one and
    hands back exactly the lines of that result."""
    T = _load("images/tool/timer")
    every = T.processes

    def ours(proc="/proc"):  # in a container the timer sees only its own processes; on a host, everyone's
        out = {}
        for pid, desc in every(proc).items():
            try:
                with open(f"{proc}/{pid}/cmdline", "rb") as f:
                    if str(tmp_path).encode() in f.read():
                        out[pid] = desc
            except OSError:
                pass
        return out

    monkeypatch.setattr(T, "processes", ours)
    (tmp_path / "m.py").write_text("ok = 1\n", encoding="utf-8")
    tool = tmp_path / "watch.py"
    tool.write_text(
        "import os, sys, time\n"
        "def report():\n"
        "    text = open('m.py').read()\n"
        "    if 'bad' in text: print('m.py:1: error: bad')\n"
        "    print('Found', text.count('bad'), 'errors', flush=True)\n"
        "report(); seen = os.stat('m.py').st_mtime_ns\n"
        "while True:\n"
        "    time.sleep(0.01)\n"
        "    now = os.stat('m.py').st_mtime_ns\n"
        "    if now != seen: seen = now; report()\n", encoding="utf-8")
    spec = {"kind": "recheck", "mechanism": "watch", "argv": [sys.executable, str(tool)], "cwd": str(tmp_path),
            "env": {}, "runs": 2, "timeout": 10, "done": r"^Found \d+ errors", "quiet": 0.1,
            "edit": {"file": "m.py", "line": 1, "old": "ok = 1", "new": "bad = 1"}}
    cwd = os.getcwd()
    try:
        os.chdir(tmp_path)
        t0 = time.monotonic()
        out = T.recheck(spec, {**os.environ})
    finally:
        os.chdir(cwd)
    assert time.monotonic() - t0 < 10
    assert out["prime"]["output"] == "Found 0 errors\n"
    assert len(out["runs"]) == 2
    for r in out["runs"]:
        assert r["edit"]["output"] == "m.py:1: error: bad\nFound 1 errors\n" and r["edit"]["wall_ms"] > 0
        assert r["revert"]["output"] == "Found 0 errors\n"
    assert (tmp_path / "m.py").read_text(encoding="utf-8") == "ok = 1\n"
    assert out["leftover"] == []
