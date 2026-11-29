"""Runs a type checker inside the measurement container and reports every run as JSON.

usage: python3 timer.py '<json spec>'

Two kinds of spec, both with "argv", "cwd", "env" and "runs":

**cold** (`"kind": "cold"`): the command `runs` times. Before every run the paths in `clean` (caches such as
`.mypy_cache`) are removed, outside the timed window, so every run checks from scratch. The clock starts right
before the command is spawned and stops when wait4 returns: it covers the whole command and nothing of
`docker exec`. wait4 also returns the resource usage of the command and of every descendant it waited for:
CPU time is their user + system time, max RSS the largest resident set of any single one of them.

A command that leaves a server behind (dmypy starts its daemon on the first `dmypy run`) names it with
`"persistent": true` and `"stop"`: after the run the timer adds the CPU time of every new process to the run's
CPU time and takes the largest peak resident set (VmHWM) of them into max RSS, then runs `stop` (untimed) and
kills what is still there.

**re-check** (`"kind": "recheck"`): the command checks the project once (untimed: it fills the cache, starts
the daemon or the watch process), then `runs` times: one line of a file is replaced (`edit`), the time until the
complete result of the re-check is taken, and the line is put back, after which the result is waited for again
(untimed). How the result of a re-check is obtained depends on `mechanism`:

- `cache`: the command is run again (it reads its cache from the first run, for example `.mypy_cache`),
- `daemon`: the command is a client of a daemon, which it started on its first run (`dmypy run`),
- `watch`: the command keeps running and prints a result after every change; a result is complete when a
  line matches `done` (for example `^Found \\d+ diagnostics`),
- `full`: the tool has no incremental mode: the command is run again and checks everything.

For `cache`, `daemon` and `full` the clock starts right before the command is spawned and the run's CPU time is
that of the command plus, for `daemon`, what the daemon used meanwhile. For `watch` the clock starts right
before the changed file is written and stops when the `done` line has been read; the CPU time is what the
processes in the container used meanwhile. The file is overwritten in place in one write (see
write_in_place). After a result the timer reads on until the tool is quiet for `quiet` seconds; a second
complete result within that time is reported (`extra_results`), since the first one was then not final.
Max RSS covers the command and, for a daemon or watch process, its peak
resident set (VmHWM) over its whole life, the first full check included.

After every command, and after a watch process was stopped, the timer lists the process ids visible in the
container that were not there before (`leftover`). The container's PID 1 is `sleep infinity`, which reaps
nobody, so a process that exited without being waited for stays visible.
"""

import json
import os
import re
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

TICK = os.sysconf("SC_CLK_TCK")
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07")


# --- processes ---------------------------------------------------------------------------------------------
def processes(proc="/proc"):
    """{pid: "pid comm state"} of every process visible in `proc`. A process that exits while it is read
    is skipped."""
    out = {}
    for entry in os.listdir(proc):
        if not entry.isdigit():
            continue
        try:
            with open(os.path.join(proc, entry, "stat"), encoding="utf-8", errors="replace") as f:
                stat = f.read()
        except OSError:
            continue
        comm = stat[stat.index("(") + 1:stat.rindex(")")]
        state = stat[stat.rindex(")") + 2:].split(" ", 1)[0]
        out[int(entry)] = f"{entry} {comm} {state}"
    return out


def leftover(before, after, me):
    """Processes in `after` that are neither in `before` nor the timer itself."""
    return [desc for pid, desc in sorted(after.items()) if pid not in before and pid != me]


def cpu_ms(pid, proc="/proc"):
    """User + system time of a process (all its threads) and of the children it reaped, in ms (0 if gone)."""
    try:
        with open(os.path.join(proc, str(pid), "stat"), encoding="utf-8", errors="replace") as f:
            fields = f.read().rsplit(")", 1)[1].split()
    except OSError:
        return 0.0
    # after the command name: state is field 3 of stat(5); utime, stime, cutime, cstime are fields 14-17
    return sum(int(v) for v in fields[11:15]) * 1000 / TICK


def hwm_kib(pid, proc="/proc"):
    """Peak resident set (VmHWM) of a process in KiB (0 if gone or a zombie)."""
    try:
        with open(os.path.join(proc, str(pid), "status"), encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("VmHWM:"):
                    return int(line.split()[1])
    except OSError:
        pass
    return 0


def others(before, me):
    """Pids of processes that were not there when the timer started (the daemon, the watch process)."""
    return [pid for pid in processes() if pid not in before and pid != me]


# --- files -------------------------------------------------------------------------------------------------
def remove(paths):
    for p in paths:
        if os.path.isdir(p) and not os.path.islink(p):
            shutil.rmtree(p)
        elif os.path.lexists(p):
            os.unlink(p)


def write_in_place(path, text):
    """Overwrite the file in place, in one write after truncating it, as editors such as VS Code and the edit
    tools of coding agents save. Not by renaming a temporary file over it: Pyrefly's watch mode (1.5.0) loads the
    temporary file as a module and keeps reporting it after it is gone."""
    data = text.encode("utf-8")
    fd = os.open(path, os.O_WRONLY | os.O_TRUNC)
    try:
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view):]
    finally:
        os.close(fd)


def replace_line(text, line, old, new):
    lines = text.split("\n")
    if lines[line - 1] != old:
        raise SystemExit(f"line {line} is {lines[line - 1]!r}, expected {old!r}")
    lines[line - 1] = new
    return "\n".join(lines)


# --- one command -------------------------------------------------------------------------------------------
def run_command(argv, env, persistent=False, stop=None, timeout=None):
    me = os.getpid()
    with tempfile.TemporaryFile() as out:
        actions = [(os.POSIX_SPAWN_DUP2, out.fileno(), 1), (os.POSIX_SPAWN_DUP2, out.fileno(), 2)]
        before = processes()
        t0 = time.perf_counter_ns()
        pid = os.posix_spawn(executable(argv[0], env), argv, env, file_actions=actions, setsid=True)
        status, ru, timed_out = wait(pid, timeout)
        t1 = time.perf_counter_ns()
        out.seek(0)
        text = out.read().decode("utf-8", "replace")
    run = {"wall_ms": (t1 - t0) / 1e6, "cpu_ms": (ru.ru_utime + ru.ru_stime) * 1000, "maxrss_kib": ru.ru_maxrss,
           "exit": None if timed_out else os.waitstatus_to_exitcode(status), "output": text}
    if timed_out:
        run["timeout"] = timeout
    stopped = set()
    if persistent:
        new = others(before, me)
        run["cpu_ms"] += sum(cpu_ms(p) for p in new)
        run["maxrss_kib"] = max([run["maxrss_kib"]] + [hwm_kib(p) for p in new])
        stopped = shut_down(new, stop, env)
    run["leftover"] = [d for d in leftover(before, processes(), me) if int(d.split()[0]) not in stopped]
    return run


def shut_down(pids, stop, env):
    """Stop the server processes the command left on purpose (`stop`, then SIGKILL) and wait until each one has
    ended. Returns the pids that ended: they stay visible as zombies (PID 1 reaps nobody) and are no leftover. A
    process that is still running after that is not in the set, so it is reported."""
    if stop:
        run_command(stop, env, timeout=60)
    kill(pids)
    end = time.monotonic() + 10
    ended = set()
    while time.monotonic() < end:
        ended = {p for p in pids if processes().get(p, f"{p} gone Z").split()[-1] in ("Z", "X")}
        if len(ended) == len(pids):
            break
        time.sleep(0.05)
    return ended


def executable(name, env):
    """The program as execvp would find it in the command's own PATH (posix_spawnp would use the timer's)."""
    found = shutil.which(name, path=env.get("PATH"))
    if not found:
        raise SystemExit(f"{name} not found in PATH={env.get('PATH')}")
    return found


def wait(pid, timeout):
    """A blocking wait4 (no polling delay in the measured time); after `timeout` seconds a timer thread kills the
    command's process group. Returns (status, rusage, timed out)."""
    expired = threading.Event()

    def expire():
        expired.set()
        try:
            os.killpg(pid, signal.SIGKILL)
        except OSError:
            pass

    timer = threading.Timer(timeout, expire) if timeout else None
    if timer:
        timer.daemon = True
        timer.start()
    _, status, ru = os.wait4(pid, 0)
    if timer:
        timer.cancel()
    return status, ru, expired.is_set()


def kill(pids):
    for p in pids:
        try:
            os.kill(p, signal.SIGKILL)
        except OSError:
            pass
    for p in pids:  # reap the ones that are our children; the others are reaped by nobody (PID 1 sleeps)
        try:
            os.waitpid(p, os.WNOHANG)
        except OSError:
            pass


# --- cold --------------------------------------------------------------------------------------------------
def cold(spec, env):
    runs = []
    for _ in range(int(spec["runs"])):
        remove(spec.get("clean", []))
        runs.append(run_command(spec["argv"], env, spec.get("persistent", False), spec.get("stop"),
                                spec.get("timeout")))
    return runs


# --- re-check ----------------------------------------------------------------------------------------------
class Watch:
    """A watch process whose merged stdout and stderr is read up to the next line that matches `done`."""

    def __init__(self, argv, env, done, timeout):
        self.done, self.timeout, self.buf = re.compile(done, re.M), timeout, ""
        self.p = subprocess.Popen(argv, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  start_new_session=True)

    def result(self):
        """Text up to and including the next `done` line, and whether it came in time."""
        end = time.monotonic() + self.timeout
        while True:
            m = self.done.search(ANSI_RE.sub("", self.buf))
            if m:
                clean = ANSI_RE.sub("", self.buf)
                cut = clean.find("\n", m.end())
                cut = len(clean) if cut < 0 else cut + 1
                block, self.buf = clean[:cut], clean[cut:]
                return block, True
            left = end - time.monotonic()
            if left <= 0:
                return ANSI_RE.sub("", self.buf), False
            r, _, _ = select.select([self.p.stdout], [], [], min(left, 0.5))
            if r:
                chunk = os.read(self.p.stdout.fileno(), 1 << 16)
                if not chunk:  # the process ended
                    return ANSI_RE.sub("", self.buf), False
                self.buf += chunk.decode("utf-8", "replace")

    def settle(self, quiet):
        """Read until nothing came for `quiet` seconds (the end of a result, a "watching" banner) and drop it, so
        that the next result starts after it. Returns how many complete results came meanwhile."""
        while True:
            r, _, _ = select.select([self.p.stdout], [], [], quiet)
            if not r:
                break
            chunk = os.read(self.p.stdout.fileno(), 1 << 16)
            if not chunk:
                break
            self.buf += chunk.decode("utf-8", "replace")
        extra = len(self.done.findall(ANSI_RE.sub("", self.buf)))
        self.buf = ""
        return extra

    def stop(self):
        try:
            os.killpg(self.p.pid, signal.SIGKILL)
        except OSError:
            pass
        self.p.wait()


def recheck(spec, env):
    me = os.getpid()
    before = processes()
    mech, timeout = spec["mechanism"], spec.get("timeout")
    edit = spec["edit"]
    path = os.path.join(spec["cwd"], edit["file"])
    with open(path, encoding="utf-8", newline="") as f:
        original = f.read()
    changed = replace_line(original, edit["line"], edit["old"], edit["new"])
    remove(spec.get("clean", []))
    quiet = float(spec.get("quiet", 0.5))
    out = {"runs": []}
    watch = None
    try:
        if mech == "watch":
            watch = Watch(spec["argv"], env, spec["done"], timeout)
            t0 = time.perf_counter_ns()
            block, ok = watch.result()
            out["prime"] = {"wall_ms": (time.perf_counter_ns() - t0) / 1e6, "output": block, "exit": None,
                            **({} if ok else {"timeout": timeout})}
            extra = watch.settle(quiet)
            if extra:
                out["prime"]["extra_results"] = extra
        else:
            out["prime"] = run_command(spec["argv"], env, timeout=timeout) if mech != "daemon" else \
                strip_leftover(run_command(spec["argv"], env, timeout=timeout))
        for _ in range(int(spec["runs"])):
            out["runs"].append({"edit": step(spec, env, mech, watch, path, changed, timeout, quiet, before, me),
                                "revert": step(spec, env, mech, watch, path, original, timeout, quiet, before, me)})
        pids = others(before, me)
        out["persistent_hwm_kib"] = max([hwm_kib(p) for p in pids] or [0])
        out["persistent"] = [processes().get(p, str(p)) for p in pids]
    finally:
        write_in_place(path, original)
        pids = others(before, me)
        if watch:
            watch.stop()
        stopped = shut_down(pids, spec.get("stop"), env)
    out["leftover"] = [d for d in leftover(before, processes(), me) if int(d.split()[0]) not in stopped]
    return out


def strip_leftover(run):
    """The daemon is meant to outlive its client: it is not a leftover of a `dmypy run`."""
    run["leftover"] = []
    return run


def step(spec, env, mech, watch, path, text, timeout, quiet, before, me):
    if mech == "watch":
        busy0 = sum(cpu_ms(p) for p in others(before, me))
        t0 = time.perf_counter_ns()
        write_in_place(path, text)
        block, ok = watch.result()
        t1 = time.perf_counter_ns()
        busy1 = sum(cpu_ms(p) for p in others(before, me))
        extra = watch.settle(quiet)
        run = {"wall_ms": (t1 - t0) / 1e6, "cpu_ms": busy1 - busy0, "maxrss_kib": 0, "exit": None, "output": block}
        if extra:
            run["extra_results"] = extra
        if not ok:
            run["timeout"] = timeout
        return run
    write_in_place(path, text)
    if mech == "daemon":
        daemon = others(before, me)
        busy0 = sum(cpu_ms(p) for p in daemon)
        run = strip_leftover(run_command(spec["argv"], env, timeout=timeout))
        run["cpu_ms"] += sum(cpu_ms(p) for p in daemon) - busy0
        return run
    return run_command(spec["argv"], env, timeout=timeout)


def main():
    spec = json.loads(sys.argv[1])
    os.chdir(spec["cwd"])
    env = {**os.environ, **spec.get("env", {})}
    result = cold(spec, env) if spec["kind"] == "cold" else recheck(spec, env)
    json.dump(result, sys.stdout)


if __name__ == "__main__":
    main()
