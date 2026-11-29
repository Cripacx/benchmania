"""python-type-checkers harness: type-check pinned Python projects with several checkers, cold and after a change.

Images: `prepare` builds a base image (Python, Node.js for pyright, git) and from it one workloads image with
every workloads/<id>/ fetched at its commit and its pinned dependencies installed into a virtual environment
`.venv` in the checkout. Each checker image is built FROM the workloads image (images/tool/Dockerfile), so all
of them share its layers and every container gets its own writable copy.

Every scenario of every pass runs in a fresh container without network, pinned to the service CPUs (four, or
the first one for the one-core scenarios), with the workload's environment activated (`VIRTUAL_ENV`, its
`bin` first on `PATH`) as a user would have it. Inside, images/tool/timer.py runs the checker: cold scenarios
are whole checks without a cache, re-check scenarios change one line after a first check and time the
complete result of the check that follows. Every run is verified against the tool's own baseline (see
checkers.py). A scenario that fails is left unmeasured with the reason in its quality flags.

`check` is the correctness gate, per tool and workload: the baseline on the unchanged project (no crash, an
exit code that fits the diagnostics), the same diagnostics in the one-core mode, every seeded error on a copy,
and for each re-check scenario the change and its revert. A tool that fails a cold step is excluded from the
run. A tool that fails the gate of a re-check scenario is measured in everything else; that scenario stays
unmeasured, with the gate's finding as the reason, because the finding (a stale cache, a result that never
comes) is what an agent choosing a tool needs to know.
"""

import importlib.util
import json
import statistics
from pathlib import Path

from benchcore import collectors
from benchcore.harness import Harness
from benchcore.layout import cpuset

WORKLOADS_DIR = "/workloads"
TIMER = "/bench/timer.py"
HOME = "/tmp/home"  # on the container's tmpfs: no cache survives a container
EXEC_TIMEOUT_S = 4 * 3600
NO_INCREMENTAL = "no incremental mode, full re-check"


def _checkers():
    """Load checkers.py from this directory (domains are not packages, so no plain import)."""
    spec = importlib.util.spec_from_file_location("benchcore_python_type_checkers",
                                                  Path(__file__).with_name("checkers.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


C = _checkers()


def _workloads_of(path):
    return C.load_workloads(Path(path) / "workloads")


class CheckerHarness(Harness):
    scenario_kinds = {"check": ["workload", "mode"], "re-check": ["workload", "change"]}

    def __init__(self, ctx):
        super().__init__(ctx)
        d = ctx.domain
        self.defaults = dict(d.defaults)
        if ctx.quick:
            self.defaults.update(d.data.get("quick", {}))
        self.workloads = _workloads_of(d.path)
        self.name = ctx.project.container(d.id)
        self.base_tag = ctx.project.container(f"{d.id}-base")
        self.workloads_tag = ctx.project.container(f"{d.id}-workloads")
        self.max_steal = float(ctx.project.run.get("max_steal_percent", 2.0))
        self.max_retries = int(ctx.project.run.get("max_retries", 2))
        self.baselines = {}    # (impl id, workload id) -> diagnostic keys of the unchanged project
        self.recheck_gate = {}  # (impl id, scenario id) -> problems of its re-check gate
        self.cpu_seen = {}     # cpus wanted -> cpus the container saw

    # --- static validation ---------------------------------------------------------------------------
    def validate_scenario(self, scenario):
        problems = super().validate_scenario(scenario)
        workloads = _workloads_of(scenario.path.parent.parent)
        problems += [f"{scenario.path}: {p}" for p in C.scenario_problems(scenario.kind, scenario.params, workloads)]
        if scenario.params.get("workload") in workloads:
            problems += C.workload_problems(workloads[scenario.params["workload"]])
        return problems

    def validate_implementation(self, impl):
        return C.checker_problems(impl.data)

    # --- images --------------------------------------------------------------------------------------
    def prepare(self):
        d = self.ctx.docker
        self.ctx.log("building the base and workloads images")
        d.build(self.base_tag, self.ctx.domain.path / "images" / "base", None,
                {"PYTHON": self.defaults["python"], "NODE": self.defaults["node"]})
        dockerfile = self.ctx.workdir / "Dockerfile.workloads"
        dockerfile.write_text(self._workloads_dockerfile(), encoding="utf-8")
        seconds = d.build(self.workloads_tag, self.ctx.domain.path / "workloads", dockerfile)
        self.ctx.log(f"workloads image ready ({', '.join(self.workloads)}; {seconds:.0f} s)")

    def _workloads_dockerfile(self):
        """One stage per workload (each is cached on its own), copied side by side into the final image."""
        lines = []
        for wid, w in self.workloads.items():
            lines += [f"FROM {self.base_tag} AS {wid}",
                      f"COPY {wid}/ /bench/workloads/{wid}/",
                      f"RUN sh /bench/fetch.sh {w['repository']} {w['commit']} {WORKLOADS_DIR}/{wid} "
                      f"&& sh /bench/venv.sh {WORKLOADS_DIR}/{wid} /bench/workloads/{wid}/requirements.txt", ""]
        lines.append(f"FROM {self.base_tag}")
        lines += [f"COPY --from={wid} {WORKLOADS_DIR}/{wid} {WORKLOADS_DIR}/{wid}" for wid in self.workloads]
        return "\n".join(lines) + "\n"

    def build(self, impl):
        tag = self.image_tag(impl)
        c = impl.data["checker"]
        args = {"WORKLOADS": self.workloads_tag, "INSTALLER": c["installer"], "PACKAGE": c["package"],
                "VERSION": impl.data["versions"][c["package"]]}
        seconds = self.ctx.docker.build(tag, impl.path / impl.build.get("context", "."),
                                        impl.path / impl.build.get("dockerfile", "Dockerfile"), args)
        info = self.ctx.docker.image(tag)
        info["build_seconds_cached"] = round(seconds, 2)
        info["python"] = self.defaults["python"]  # `check` verifies that the image really has it
        info["node"] = self.defaults["node"]
        info["workloads"] = {wid: {k: w[k] for k in (*C.WORKLOAD_KEYS, "paths")} for wid, w in self.workloads.items()}
        return info

    # --- containers and runs -------------------------------------------------------------------------
    def _cpus(self, s):
        service = self.ctx.layout["service"]
        want = int(s.params.get("cpus", self.ctx.domain.service.get("cpus", len(service))))
        return service[:want], want

    def _start(self, impl, cpus):
        # The cpuset alone limits the container to exactly these CPUs, no CPU quota on top (see ts-compilers).
        svc = self.ctx.domain.service
        self.ctx.docker.run(self.name, self.image_tag(impl), network="none", cpuset=cpuset(cpus),
                            memory=svc.get("memory"), command=["sleep", "infinity"],
                            extra=["--entrypoint", "", "--tmpfs", "/tmp:rw,exec"], untrusted=True)
        if len(cpus) not in self.cpu_seen:
            seen = self.ctx.docker.exec(self.name, "nproc").stdout.strip()
            self.cpu_seen[len(cpus)] = int(seen) if seen.isdigit() else None

    def _cpu_flags(self, cpus, wanted):
        flags = []
        if len(cpus) < wanted:
            flags.append(f"ran on {len(cpus)} CPUs instead of {wanted}: the layout has only {len(cpus)} service CPUs")
        seen = self.cpu_seen.get(len(cpus))
        if seen is not None and seen != len(cpus):
            flags.append(f"the container saw {seen} CPUs instead of {len(cpus)}: --cpuset-cpus did not take effect "
                         "(no cpuset controller, as with rootless Docker), so the CPU limit of this scenario was not applied")
        return flags

    def _root(self, w):
        return f"{WORKLOADS_DIR}/{w['id']}"

    def _env(self, w, extra):
        root = self._root(w)
        return {"VIRTUAL_ENV": f"{root}/.venv", "HOME": HOME, "XDG_CACHE_HOME": f"{HOME}/.cache",
                "PATH": f"{root}/.venv/bin:/opt/tool/bin:/opt/tool/node_modules/.bin:/usr/local/bin:/usr/bin:/bin",
                **extra}

    def _cold_spec(self, impl, s, runs):
        c, w = impl.data["checker"], self.workloads[s.params["workload"]]
        argv, env = C.command(c, w, f"{self._root(w)}/.venv/bin/python", single=s.params["mode"] == "single")
        spec = {"kind": "cold", "argv": argv, "cwd": self._root(w), "env": self._env(w, env), "runs": runs,
                "clean": list(c.get("cache", [])) + [f"{HOME}/.cache"], "timeout": int(self.defaults["timeout"])}
        if c.get("stop"):
            spec.update(persistent=True, stop=list(c["stop"]))
        return spec

    def _recheck_spec(self, impl, s, runs):
        c, w = impl.data["checker"], self.workloads[s.params["workload"]]
        r = c["recheck"]
        argv, env = C.recheck_command(c, w, f"{self._root(w)}/.venv/bin/python")
        change = w["recheck"][s.params["change"]]
        spec = {"kind": "recheck", "mechanism": r["mechanism"], "argv": argv, "cwd": self._root(w),
                "env": self._env(w, env), "runs": runs, "timeout": int(self.defaults["timeout"]),
                "edit": {k: change[k] for k in ("file", "line", "old", "new")},
                "clean": list(c.get("cache", [])) + [f"{HOME}/.cache"]}
        if r["mechanism"] == "watch":
            spec["done"] = r["done"]
        if c.get("stop"):
            spec["stop"] = list(c["stop"])
        return spec

    def _time(self, spec):
        out = self.ctx.docker.exec(self.name, "python3", TIMER, json.dumps(spec), timeout=EXEC_TIMEOUT_S).stdout
        return json.loads(out)

    def _keys(self, impl, w, run):
        return C.parse_diagnostics(run.get("output", ""), impl.data["checker"]["format"], self._root(w))

    def _environment_problems(self):
        """The container must have nothing but loopback (`--network none`) and the declared Python."""
        problems = []
        ifaces = self.ctx.docker.exec(self.name, "ls", "/sys/class/net").stdout.split()
        if ifaces != ["lo"]:
            problems.append(f"measurement container has network interfaces {ifaces}")
        py = self.ctx.docker.exec(self.name, "python3", "-c", "import platform; print(platform.python_version())")
        if py.stdout.strip() != self.defaults["python"]:
            problems.append(f"the image has Python {py.stdout.strip()}, domain.toml declares {self.defaults['python']}")
        return problems

    # --- functional check ----------------------------------------------------------------------------
    def check(self, impl):
        """The gate (see the module docstring). Returns the problems that exclude the tool; the problems of a
        re-check gate are kept for `measure` instead."""
        problems = []
        c = impl.data["checker"]
        cold = [s for s in self.ctx.domain.scenarios if s.kind == "check"]
        rechecks = [s for s in self.ctx.domain.scenarios if s.kind == "re-check"]
        try:
            for i, s in enumerate(sorted(cold, key=lambda s: s.params["mode"] != "default")):
                w = self.workloads[s.params["workload"]]
                self._start(impl, self._cpus(s)[0])
                if i == 0:
                    problems += self._environment_problems()
                run = self._time(self._cold_spec(impl, s, 1))[0]
                keys = self._keys(impl, w, run)
                baseline = self.baselines.setdefault((impl.id, w["id"]), keys)
                problems += [f"{s.id}: {p}" for p in C.run_problems(run, keys, c, baseline)]
                root = self._root(w)
                for seed in w["seeded_errors"]:  # the edits are thrown away with this container
                    self.ctx.docker.exec(self.name, "sh", "-c", 'test -f "$2" && printf "%s" "$1" >> "$2"', "sh",
                                         seed["append"], f"{root}/{seed['file']}")
                run = self._time(self._cold_spec(impl, s, 1))[0]
                keys = self._keys(impl, w, run)
                problems += [f"{s.id} with seeded errors: {p}"
                             for p in C.seeded_problems(baseline, keys, w["seeded_errors"]) + C.run_problems(run, keys, c)]
                self.ctx.docker.remove(self.name)
            if problems:
                return problems
            for s in rechecks:
                found = self._recheck_problems(impl, s)
                if found:
                    self.recheck_gate[(impl.id, s.id)] = found
                    self.ctx.log(f"  {impl.id}: {s.id} fails its gate and will not be measured: {found[0][:300]}")
            return problems
        except Exception as e:
            return problems + [f"{type(e).__name__}: {e}"]
        finally:
            self.ctx.docker.remove(self.name)

    def _recheck_problems(self, impl, s):
        try:
            self._start(impl, self._cpus(s)[0])
            result = self._time(self._recheck_spec(impl, s, 1))
            return self._verify_recheck(impl, s, result, warmup=0)
        except Exception as e:
            return [f"{type(e).__name__}: {e}"]
        finally:
            self.ctx.docker.remove(self.name)

    def _verify_recheck(self, impl, s, result, warmup):
        """Problems of one re-check result: the first check, and every change and revert."""
        c, w = impl.data["checker"], self.workloads[s.params["workload"]]
        change = w["recheck"][s.params["change"]]
        baseline = self.baselines.get((impl.id, w["id"]))
        prime = result["prime"]
        keys = self._keys(impl, w, prime)
        if baseline is None:  # measured without `check` in this process: the tool's first result is the reference
            baseline = self.baselines.setdefault((impl.id, w["id"]), keys)
        problems = [f"first check: {p}" for p in C.run_problems(prime, keys, c, baseline)]
        for i, r in enumerate(result["runs"]):
            kind = "warm-up" if i < warmup else "timed"
            keys = self._keys(impl, w, r["edit"])
            problems += [f"{kind} change {i + 1}: {p}" for p in C.change_problems(baseline, keys, change) +
                         C.run_problems(r["edit"], keys, c)]
            keys = self._keys(impl, w, r["revert"])
            problems += [f"{kind} revert {i + 1}: {p}" for p in C.run_problems(r["revert"], keys, c, baseline)]
        if result.get("leftover"):
            problems.append("processes left after the tool was stopped: " + "; ".join(result["leftover"][:5]))
        return problems

    # --- measurement ---------------------------------------------------------------------------------
    def measure(self, impl, scenarios, pass_index):
        res = {"scenarios": {}, "quality": {}, "notes": []}
        for s in scenarios:
            gate = self.recheck_gate.get((impl.id, s.id))
            if gate:
                res["quality"][s.id] = {"flags": [("not measured: failed the re-check gate: " + "; ".join(gate))[:1500]]}
                continue
            try:
                measured = self._measure_cold(impl, s) if s.kind == "check" else self._measure_recheck(impl, s)
                res["scenarios"][s.id], res["quality"][s.id] = measured
            except Exception as e:  # this scenario stays unmeasured; the others still run
                reason = f"not measured: {type(e).__name__}: {e}"
                self.ctx.log(f"  {s.id}: {reason[:300]}")
                res["quality"][s.id] = {"flags": [reason[:1500]]}
            finally:
                self.ctx.docker.remove(self.name)
        return res

    def _attempts(self, impl, s, spec, verify):
        """Fresh container per attempt; every attempt is verified, also one that is about to be repeated for
        steal: a failure is never hidden by a retry."""
        cpus, _ = self._cpus(s)
        attempts = 1 + self.max_retries
        for attempt in range(1, attempts + 1):
            self._start(impl, cpus)
            with collectors.Window({}, freq_cpus=cpus) as win:
                result = self._time(spec)
            self.ctx.docker.remove(self.name)
            problems = verify(result)
            if problems:
                raise RuntimeError(f"attempt {attempt}: " + "; ".join(problems))
            if win.steal is None or win.steal <= self.max_steal or attempt == attempts:
                return result, win, attempt
            self.ctx.log(f"  {s.id}: steal {win.steal:.1f} %, repeating ({attempt}/{attempts - 1})")

    def _machine(self, m, flags, win):
        if win.steal is not None:
            m["steal_pct"] = win.steal
            if win.steal > self.max_steal:
                flags.append(f"hypervisor steal {win.steal:.1f} % (limit {self.max_steal} %)")
        if win.load is not None:
            m["host_load"] = win.load
        if win.mhz:
            m["cpu_mhz"] = statistics.fmean(win.mhz)

    def _measure_cold(self, impl, s):
        warmup, reps = int(self.defaults["warmup"]), int(self.defaults["repetitions"])
        c, w = impl.data["checker"], self.workloads[s.params["workload"]]
        cpus, wanted = self._cpus(s)
        spec = self._cold_spec(impl, s, warmup + reps)

        def verify(runs):
            problems = []
            for i, run in enumerate(runs):
                keys = self._keys(impl, w, run)
                baseline = self.baselines.setdefault((impl.id, w["id"]), keys)
                found = C.run_problems(run, keys, c, baseline)
                if found:
                    problems.append(f"{'warm-up' if i < warmup else 'timed'} run {i + 1}: " + "; ".join(found))
            return problems

        runs, win, attempt = self._attempts(impl, s, spec, verify)
        timed = runs[warmup:]
        walls = [round(r["wall_ms"], 3) for r in timed]
        cpu = [round(r["cpu_ms"], 3) for r in timed]
        rss = [round(r["maxrss_kib"] / 1024, 3) for r in timed]
        found = C.counts(self.baselines[(impl.id, w["id"])])
        m = {"wall_ms": statistics.median(walls), "cpu_ms": statistics.median(cpu),
             "peak_rss_mib": statistics.median(rss),
             "parallelism": statistics.median(r["cpu_ms"] / r["wall_ms"] for r in timed),
             "baseline_errors": found["errors"], "baseline_warnings": found["warnings"]}
        flags = self._cpu_flags(cpus, wanted)
        self._machine(m, flags, win)
        q = {"command": spec["argv"], "cwd": spec["cwd"], "env": spec["env"], "cpuset": cpuset(cpus),
             "removed_before_every_run": spec["clean"], "attempts": attempt, "warmup_runs": warmup,
             "wall_ms_runs": walls, "cpu_ms_runs": cpu, "peak_rss_mib_runs": rss,
             "warmup_wall_ms": [round(r["wall_ms"], 3) for r in runs[:warmup]], "flags": flags}
        return m, q

    def _measure_recheck(self, impl, s):
        warmup, reps = int(self.defaults["warmup"]), int(self.defaults["repetitions"])
        c = impl.data["checker"]
        cpus, wanted = self._cpus(s)
        spec = self._recheck_spec(impl, s, warmup + reps)
        result, win, attempt = self._attempts(impl, s, spec, lambda r: self._verify_recheck(impl, s, r, warmup))
        timed = [r["edit"] for r in result["runs"][warmup:]]
        walls = [round(r["wall_ms"], 3) for r in timed]
        cpu = [round(r["cpu_ms"], 3) for r in timed]
        rss = [round(r["maxrss_kib"] / 1024, 3) for r in timed]
        persistent = round(result.get("persistent_hwm_kib", 0) / 1024, 3)
        m = {"recheck_ms": statistics.median(walls), "recheck_cpu_ms": statistics.median(cpu),
             "peak_rss_mib": max(statistics.median(rss), persistent),
             "first_check_ms": round(result["prime"]["wall_ms"], 3)}
        flags = self._cpu_flags(cpus, wanted)
        mechanism = c["recheck"]["mechanism"]
        if mechanism == "full":
            flags.append(NO_INCREMENTAL)
        self._machine(m, flags, win)
        q = {"command": spec["argv"], "mechanism": mechanism, "cwd": spec["cwd"], "env": spec["env"],
             "change": spec["edit"], "cpuset": cpuset(cpus), "attempts": attempt, "warmup_runs": warmup,
             "recheck_ms_runs": walls, "recheck_cpu_ms_runs": cpu, "peak_rss_mib_runs": rss,
             "persistent_process_peak_mib": persistent, "persistent_processes": result.get("persistent", []),
             "revert_ms_runs": [round(r["revert"]["wall_ms"], 3) for r in result["runs"][warmup:]], "flags": flags}
        if c.get("stop"):
            q["stop"] = list(c["stop"])
        return m, q
