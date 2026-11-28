"""Markdown for AI agents and terminals: the results of one run, and the entry point `llms.txt`.

`publish` writes these files next to the dataset (`site/src/data/`) and the website serves them byte for byte:

    llms.txt                  what the project is, where the results are, how to read and quote them
    <domain>.md               the default run of a domain
    <domain>/runs/<run>.md    every published run

`benchmania results` prints the same text from a checkout, also for a bundle that is not published. Everything is
rendered from the run entries `publish` builds (summaries recomputed from the passes, derived indices, withheld
reasons, quality flags), so a number here is the number on the website.

The text is written to be quoted correctly: every column names its unit and direction, a value with a quality
note is marked where it stands, and the domain's caveats (ranking note, declared comparisons, limitations) sit
next to the numbers instead of on another page. Like the dataset it is generated, never committed, so result
contributions never conflict over it.
"""

import datetime as dt
import math

DASH = "—"
SILENT_UNITS = {"", "index", "ratio"}  # the label already names them
MIN_CI_PASSES = 5  # below five passes the engine stores no interval (see stats.bootstrap_ci)
FLAG_RANK = {"info": 1, "warning": 2, "error": 3}
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
CATEGORIES = {
    "bare": "no framework: the runtime or server with hand-written routing",
    "micro": "a minimal framework or the standard library HTTP server",
    "framework": "a mainstream web framework used the way its documentation recommends",
    "fullstack": "a full application framework with dependency injection, data access and more",
    "tool": "a tool rather than an application framework",
}


class Links:
    """Where links point.

    `base` "" writes links relative to the file, so the website can serve it under any base path (GitHub Pages
    project sites); `depth` is how many directories below the site root the file is served. An absolute site URL
    as `base` writes absolute links (terminal output); None writes no site links. Pages of a single run are linked
    only with `runs`: a terminal can show a run that the website does not have yet.
    """

    def __init__(self, project, base="", depth=0, runs=True):
        self.project = project
        self.base = base
        self.depth = depth
        self.runs = runs

    def site(self, path=""):
        """Link to a site path such as "backend/" or "data/backend.json"; None when there is no site."""
        if self.base is None:
            return None
        if self.base == "":
            return ("../" * self.depth + path) or "./"
        return f"{self.base.rstrip('/')}/{path}"

    def repo(self, path, kind="blob"):
        repo = (self.project.repository or "").rstrip("/")
        return f"{repo}/{kind}/main/{path}" if repo else None


def link(text, url):
    return f"[{text}]({url})" if url else text


# ---------------------------------------------------------------------------------------------------------------
# Numbers
# ---------------------------------------------------------------------------------------------------------------

def _finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def number(v, decimals=0):
    """Thousands separators and exactly the registry's decimals; a non-zero value that would round to zero reads
    "< 0.01", never "0.00". Non-finite values read as a dash. The same rules as the website."""
    if not _finite(v):
        return DASH
    d = max(0, min(6, int(decimals or 0)))
    smallest = 10 ** -d
    if v != 0 and abs(v) < smallest / 2:
        return f"< {smallest:,.{d}f}" if v > 0 else f"> -{smallest:,.{d}f}"
    text = f"{v:,.{d}f}"
    return f"{0:.{d}f}" if text == f"-{0:.{d}f}" else text


def unit(metric):
    u = metric.get("unit") or ""
    return "" if u in SILENT_UNITS else u


def better_text(better):
    return {"higher": "higher is better", "lower": "lower is better"}.get(better, "neither higher nor lower is better")


def heading(label, metric):
    """Column head: label, unit and direction, e.g. "Throughput (req/s, higher is better)"."""
    return f"{label} ({', '.join(p for p in (unit(metric), better_text(metric.get('better'))) if p)})"


def has_interval(v):
    return (isinstance(v, dict) and _finite(v.get("lo")) and _finite(v.get("hi"))
            and (v.get("n") or 0) >= MIN_CI_PASSES and v["hi"] > v["lo"])


def value_text(v, metric):
    """A summary as "12,345 [12,100–12,510]" (median and its 95 % interval) or a derived value as "91.6"."""
    d = metric.get("decimals", 0)
    if v is None:
        return DASH
    if not isinstance(v, dict):
        return number(v, d)
    text = number(v.get("m"), d)
    if has_interval(v):
        text += f" [{number(v['lo'], d)}–{number(v['hi'], d)}]"
    return text


def cell(text):
    """Table cell text: no line breaks, no column separators."""
    return " ".join(str(text).split()).replace("|", "\\|")


def table(head, rows):
    lines = ["| " + " | ".join(cell(h) for h in head) + " |", "|" + "|".join("---" for _ in head) + "|"]
    lines += ["| " + " | ".join(cell(c) for c in r) + " |" for r in rows]
    return lines


def names(items):
    items = list(items)
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}" if items else ""


def _time(iso):
    try:
        return dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00")).astimezone(dt.timezone.utc)
    except (TypeError, ValueError):
        return None


def date_text(iso, with_time=False):
    t = _time(iso)
    if t is None:
        return DASH
    text = f"{t.day} {MONTHS[t.month - 1]} {t.year}"
    return f"{text}, {t:%H:%M} UTC" if with_time else text


def duration_text(start, end):
    a, b = _time(start), _time(end)
    if a is None or b is None or b < a:
        return None
    minutes = round((b - a).total_seconds() / 60)
    h, m = divmod(minutes, 60)
    return f"{minutes} min" if not h else f"{h} h {m} min" if m else f"{h} h"


# ---------------------------------------------------------------------------------------------------------------
# One run of one domain
# ---------------------------------------------------------------------------------------------------------------

class _Run:
    """The lookups every section needs, with the website's rules (see site/src/lib/model.ts)."""

    def __init__(self, data, run):
        self.data, self.run = data, run
        self.metrics = data["metrics"]
        self.scenarios = sorted(data["scenarios"], key=lambda s: (s.get("order", 0), s["id"]))
        self.derived = {d["id"]: d for d in data.get("derived", [])}
        self.flags = run.get("flags", [])
        in_run = list(run.get("results", {})) + [i for i in run.get("implementations", {}) if i not in run.get("results", {})]
        declared = [i["id"] for i in data["implementations"]]
        self.ids = [i for i in declared if i in in_run] + [i for i in in_run if i not in declared]

    def metric(self, mid):
        return self.metrics.get(mid) or {"id": mid, "label": mid, "unit": "", "better": "neutral", "decimals": 2}

    def scenario_title(self, sid):
        return next((s["title"] for s in self.scenarios if s["id"] == sid), sid)

    def impl(self, iid):
        """The domain's current manifest; the run's snapshot for an implementation removed since."""
        current = next((i for i in self.data["implementations"] if i["id"] == iid), None)
        if current:
            return current
        snap = self.run.get("implementations", {}).get(iid, {}).get("manifest", {})
        return {**snap, "id": iid, "name": snap.get("name", iid)}

    def label(self, iid):
        i = self.impl(iid)
        name = f"{i['name']} · {i['variant']}" if i.get("variant") else i["name"]
        return f"{name} (`{iid}`)"

    def value(self, scenario, mid, iid):
        if not scenario:
            v = self.run.get("derived", {}).get(iid, {}).get(mid)
            return v if _finite(v) else None
        s = self.run.get("results", {}).get(iid, {}).get(scenario, {}).get(mid)
        return s if isinstance(s, dict) and _finite(s.get("m")) else None

    @staticmethod
    def median(v):
        return v if not isinstance(v, dict) else v.get("m")

    def ranks(self, scenario, mid):
        """Competition ranking over every implementation of the run ("1224"); neutral metrics are not ranked."""
        better = self.metric(mid).get("better")
        if better not in ("higher", "lower"):
            return {}
        vals = {i: self.median(self.value(scenario, mid, i)) for i in self.ids}
        vals = {i: v for i, v in vals.items() if _finite(v)}
        ahead = (lambda o, v: o > v) if better == "higher" else (lambda o, v: o < v)
        return {i: 1 + sum(ahead(o, v) for o in vals.values()) for i, v in vals.items()}

    def best_first(self, ids, scenario, mid):
        better = self.metric(mid).get("better")
        sign = 1 if better == "lower" else -1

        def key(pair):
            n, i = pair
            v = self.median(self.value(scenario, mid, i))
            return (0, sign * v, n) if _finite(v) else (1, 0, n)
        return [i for _, i in sorted(enumerate(ids), key=key)]

    def measured(self, scenario):
        """Metric ids with a value in a scenario (None: derived, also when withheld with a reason), registry order."""
        found = set()
        if scenario:
            for scen in self.run.get("results", {}).values():
                found |= {k for k, v in scen.get(scenario, {}).items() if isinstance(v, dict) and _finite(v.get("m"))}
        else:
            for vals in self.run.get("derived", {}).values():
                found |= {k for k, v in vals.items() if _finite(v)}
            for reasons in self.run.get("withheld", {}).values():
                found |= {k for k, why in reasons.items() if why}
        return [m for m in self.metrics if m in found] + sorted(found - set(self.metrics))

    def measured_scenarios(self):
        present = {sid for scen in self.run.get("results", {}).values() for sid in scen}
        return [s for s in self.scenarios if s["id"] in present], [s for s in self.scenarios if s["id"] not in present]

    # Flags ---------------------------------------------------------------------------------------------------

    @staticmethod
    def flag_impl(f):
        scope = f.get("scope")
        return None if not scope or scope == "run" else scope.split("/")[0]

    @staticmethod
    def flag_scenario(f):
        parts = (f.get("scope") or "run").split("/")
        return "/".join(parts[1:]) if len(parts) > 1 and parts[0] != "run" else None

    def value_flags(self, iid, scenario, mid):
        """The flags behind one value, as on the website: those of the implementation as a whole and of the
        scenario, or of every scenario a derived metric is computed from. A flag that names a metric is about that
        metric only (or a derived value computed from it)."""
        if scenario:
            sources, basis = {scenario}, mid
        else:
            d = self.derived.get(mid)
            sources = "*" if not d or d.get("scenarios", "*") == "*" else set(d["scenarios"])
            basis = d.get("metric") if d else None
        out = []
        for f in self.flags:
            s = self.flag_scenario(f)
            if self.flag_impl(f) == iid and (not f.get("metric") or f["metric"] == basis) \
                    and (s is None or sources == "*" or s in sources):
                out.append(f)
        return out

    @staticmethod
    def marker(flags):
        level = max((FLAG_RANK.get(f.get("level"), FLAG_RANK["warning"]) for f in flags), default=0)
        return " (!)" if level >= 2 else " (i)" if level == 1 else ""

    def flag_line(self, f, who=True):
        level = "(!)" if FLAG_RANK.get(f.get("level"), 2) >= 2 else "(i)"
        where = self.scenario_title(self.flag_scenario(f)) if self.flag_scenario(f) else "whole measurement"
        subject = f"{self.label(self.flag_impl(f))}, {where}" if who and self.flag_impl(f) else where
        return f"- {level} {subject}: {f.get('message', '')}" + (f" (pass {f['pass']})" if f.get("pass") else "")

    def cells(self, ids, scenario, mids):
        rows = []
        rank_by = mids[0]
        ranks = self.ranks(scenario, rank_by)
        for iid in self.best_first(ids, scenario, rank_by):
            row = [str(ranks.get(iid, DASH)), self.label(iid)]
            for mid in mids:
                v = self.value(scenario, mid, iid)
                if v is None and not scenario and self.run.get("withheld", {}).get(iid, {}).get(mid):
                    row.append("no index")
                else:
                    row.append(value_text(v, self.metric(mid)) + (self.marker(self.value_flags(iid, scenario, mid)) if v is not None else ""))
            rows.append(row)
        return rows


def derived_explanation(data, did):
    """How a derived metric is computed, in the words of the website (see derivedExplanation in model.ts)."""
    d = next((x for x in data.get("derived", []) if x["id"] == did), None)
    if not d:
        return None
    source = data["metrics"].get(d["metric"], {}).get("label", d["metric"])
    titles = {s["id"]: s["title"] for s in data["scenarios"]}
    scen = d.get("scenarios", "*")
    listed = "every scenario" if scen == "*" else names([f"{titles.get(s, s)} (`{s}`)" for s in scen])
    if d["kind"] == "geomean_relative":
        higher = data["metrics"].get(d["metric"], {}).get("better") == "higher"
        ratio = (f"this implementation's “{source}” divided by the best (highest)" if higher
                 else f"the best (lowest) “{source}” divided by this implementation's")
        return (f"Computed over {listed}: in each, {ratio}; the index is the geometric mean of those ratios times "
                f"100. Only implementations with a usable result in every one of them get an index, and the best is "
                f"taken among them, so the index depends on the set of implementations and is not comparable between "
                f"runs.")
    if d["kind"] == "max":
        return f"Highest median “{source}” in {listed}."
    return f"{d['kind'].replace('_', ' ').capitalize()} of “{source}” over {listed}."


def run_entry_scope(run):
    o = run.get("options", {})

    def part(key, what):
        v = o.get(key)
        if v in (None, "all"):
            return f"every {what}" if v == "all" else None
        return f"{what}s {', '.join(v)}" if isinstance(v, list) else None
    parts = [p for p in (part("implementations", "implementation"), part("scenarios", "scenario")) if p]
    return ", ".join(parts) if parts else None


def machine_text(machine, mid):
    if not machine:
        return f"`{mid}`"
    name = (machine.get("reference") or {}).get("label") or machine.get("label") or mid
    cpu = machine.get("cpu", {})
    details = [cpu.get("model")]
    if cpu.get("physical_cores"):
        details.append(f"{cpu['physical_cores']} cores / {cpu.get('logical', '?')} threads")
    if machine.get("memory_gib"):
        details.append(f"{number(machine['memory_gib'], 1)} GiB memory")
    details.append((machine.get("os") or {}).get("name"))
    details.append(f"kernel {machine['kernel']}" if machine.get("kernel") else None)
    virt = machine.get("virtualization")
    details.append("bare metal" if virt == "none" else f"virtual machine ({virt})" if virt else None)
    docker = machine.get("docker") or {}
    details.append(f"Docker {docker['version']}" if docker.get("version") else None)
    return f"{name} (machine `{mid}`: {', '.join(d for d in details if d)})"


def provenance_text(p):
    if p == "reference":
        return "reference, measured by the maintainers themselves (the run id is listed in results/reference-runs.toml)"
    if p == "community":
        return ("community, submitted as a result bundle; CI checked that its summary matches its per-pass data, "
                "but nobody reproduced it")
    return "unlabelled, the dataset does not say who measured this run"


def methodology_text(data, version):
    text = (data["domain"].get("methodology", {}).get("versions", {}) or {}).get(str(version))
    if version in (None, ""):
        return "unknown (the run does not record it)."
    prefix = "version 0 (preliminary)" if str(version) == "0" else f"version {version}"
    return f"{prefix}. {text}" if text else f"{prefix}."


def scenario_params(s):
    p = s.get("params", {})
    out = []
    if isinstance(p.get("path"), str):
        out.append(f"{p.get('method', 'GET')} {p['path']}")
    if _finite(p.get("rate")):
        out.append(f"{number(p['rate'])} req/s fixed")
    if _finite(p.get("connections")):
        out.append(f"{number(p['connections'])} connections")
    if _finite(p.get("cpus")):
        out.append("one core" if p["cpus"] == 1 else f"{number(p['cpus'])} cores")
    if _finite(p.get("slices")) and isinstance(p.get("slice_duration"), str):
        out.append(f"{number(p['slices'])} × {p['slice_duration']}")
    elif isinstance(p.get("duration"), str):
        out.append(f"{p['duration']} measured")
    return out


def run_markdown(project, data, run, links, only_impls=None, only_scenarios=None, source=None):
    """The results of one run as Markdown. `only_impls` and `only_scenarios` narrow what is shown, never what is
    ranked or indexed: ranks and indices stay those of the whole run. `source` names a local bundle file that is not
    part of the published dataset."""
    r = _Run(data, run)
    dom = data["domain"]
    did = dom["id"]
    default = data.get("default_run")
    is_default = run["id"] == default
    published = any(x["id"] == run["id"] for x in data.get("runs", [])) and source is None
    show = [i for i in r.ids if not only_impls or i in only_impls]
    measured, unmeasured = r.measured_scenarios()
    out = [f"# {project.name} results: {dom['title']}", "", f"> {dom.get('summary', '')}", ""]
    if dom.get("description"):
        out += [dom["description"], ""]
    status = {"experimental": "This domain is experimental: it is published, but its methodology may still change.",
              "example": "This is an example domain that shows how a domain is built; its results are not published."}
    if dom.get("status") in status:
        out += [f"**{status[dom['status']]}**", ""]

    # The run ------------------------------------------------------------------------------------------------
    out += ["## This run", ""]
    which = ("the default run of this domain, the one the website shows first" if is_default
             else "not the default run of this domain" + (f" (that is `{default}`)" if default else ""))
    if source:
        which = f"read from the local file `{source}`" + ("" if published else "; it is not part of the published dataset")
    out.append(f"- Run `{run['id']}`: {which}.")
    took = duration_text(run.get("created"), run.get("finished"))
    out.append(f"- Measured {date_text(run.get('created'), True)}" + (f", for {took}" if took else "")
               + f"; {run.get('passes', 0)} passes; status {run.get('status') or 'unknown'}.")
    if published:
        out.append(f"- Who measured: {provenance_text(run.get('provenance'))}.")
    else:  # nobody submitted it yet: say what the label would be once it is merged
        out.append(f"- Who measured: not published yet; once merged it would be labelled "
                   f"{provenance_text(run.get('provenance')).split(',')[0]}.")
    out.append(f"- Methodology: {methodology_text(data, run.get('methodology'))}")
    out.append(f"- Machine: {machine_text(data.get('machines', {}).get(run.get('machine')), run.get('machine'))}.")
    scope = run_entry_scope(run)
    if scope:
        out.append(f"- Scope: {scope}.")
    tool = run.get("tool", {})
    git = tool.get("git") or {}
    if tool.get("engine_version"):
        out.append(f"- Engine {tool['engine_version']}" + (f", commit `{git['commit'][:12]}`" if git.get("commit") else "")
                   + (" with uncommitted changes" if git.get("dirty") else "") + ".")
    bundle_path = f"results/{did}/{run.get('machine')}/{run['id']}.json"
    raw = [link(f"`{bundle_path}`", links.repo(bundle_path) if published else None)]
    if published and links.runs:
        raw.append(link("run page", links.site(f"{did}/runs/{run['id']}/")))
    out += [f"- Raw data: {' · '.join(raw)}.", ""]

    # Caveats -------------------------------------------------------------------------------------------------
    out += ["## Read this first", ""]
    caveats = []
    if dom.get("ranking_note"):
        caveats.append(dom["ranking_note"])
    if run.get("options", {}).get("quick"):
        caveats.append("This is a smoke test (`--quick`): short durations, never published. Its numbers are not "
                       "comparable with real runs.")
    if run.get("status") == "running":
        caveats.append("This bundle is a checkpoint of a run that did not finish.")
    if str(run.get("methodology")) == "0":
        caveats.append("This run used the preliminary methodology (version 0); compare it only with runs of the same version.")
    passes = run.get("passes", 0)
    if passes < MIN_CI_PASSES:
        caveats.append(f"With {passes} {'pass' if passes == 1 else 'passes'} there is no interval: a 95 % interval "
                       f"needs at least {MIN_CI_PASSES} passes.")
    caveats += [
        "Every value is the median over the passes of this run. `[lo–hi]` after it is the 95 % bootstrap interval "
        "of that median. Ranks (#) follow the medians; where two intervals overlap, the order between them is not "
        "established.",
        "(!) marks a value with a quality warning, (i) one with an informational note (for example spread between "
        "passes). The notes are listed below each table. A marked value still counts.",
        "Compare values within this run only: other machines and other methodology versions are not comparable. "
        "Quote the run id and the machine with every number.",
    ]
    if only_impls:
        caveats.append(f"Showing {len(show)} of {len(r.ids)} implementations of this run; ranks and indices are those "
                       f"of the whole run.")
    out += [f"- {c}" for c in caveats]
    out += [r.flag_line(f) for f in r.flags if r.flag_impl(f) is None]
    out.append("")

    # Headline ------------------------------------------------------------------------------------------------
    headline = [h for h in dom.get("headline", []) if r.measured(h.get("scenario")) and h["metric"] in r.measured(h.get("scenario"))]
    extra = [m for m in r.measured(None) if r.metric(m).get("visibility") == "primary"
             and not any(h["metric"] == m and not h.get("scenario") for h in headline)]
    columns = [(h.get("scenario"), h["metric"], h.get("label") or r.metric(h["metric"])["label"], h.get("hint")) for h in headline]
    columns += [(None, m, r.metric(m)["label"], None) for m in extra]
    if columns and show:
        out += ["## Headline", ""]
        ranks = r.ranks(columns[0][0], columns[0][1])
        rows = []
        for iid in r.best_first(show, columns[0][0], columns[0][1]):
            row = [str(ranks.get(iid, DASH)), r.label(iid)]
            for scen, mid, _, _ in columns:
                v = r.value(scen, mid, iid)
                if v is None and not scen and run.get("withheld", {}).get(iid, {}).get(mid):
                    row.append("no index")
                else:
                    row.append(value_text(v, r.metric(mid)) + (r.marker(r.value_flags(iid, scen, mid)) if v is not None else ""))
            rows.append(row)
        out += table(["#", "Implementation", *(heading(label, r.metric(mid)) for _, mid, label, _ in columns)], rows)
        out += ["", f"Ranked by {columns[0][2].lower()}. {DASH} means not measured in this run.", ""]
        for scen, mid, label, hint in columns:
            text = hint or ""
            if scen:
                text = f"{text} Scenario: {r.scenario_title(scen)} (`{scen}`).".strip()
            else:
                explanation = derived_explanation(data, mid)
                if explanation and explanation not in text:
                    text = f"{text} {explanation}".strip()
                best = run.get("best", {}).get(mid)
                if best:
                    n = len(best)
                    src = r.metric(r.derived[mid]["metric"]) if mid in r.derived else r.metric(mid)
                    order = [s["id"] for s in r.scenarios if s["id"] in best] + [s for s in best if s not in {x["id"] for x in r.scenarios}]
                    refs = "; ".join(f"{r.scenario_title(s)} {number(best[s]['value'], src.get('decimals', 0))}"
                                     f"{(' ' + unit(src)) if unit(src) else ''} by {names(f'`{i}`' for i in best[s]['by'])}"
                                     for s in order)
                    text += f" In this run 100 = best in {'its one scenario' if n == 1 else f'all {n} scenarios'}: {refs}."
            out.append(f"- **{label}** (`{mid}`): {text}")
        withheld = {}
        for scen, mid, label, _ in columns:
            if scen:
                continue
            for iid in show:
                why = run.get("withheld", {}).get(iid, {}).get(mid)
                if why:
                    withheld.setdefault((label, why), []).append(r.label(iid))
        out += [f"- {label}: no index for {names(who)}. {why}." for (label, why), who in withheld.items()]
        whole = [f for f in r.flags if r.flag_impl(f) in show and r.flag_scenario(f) is None]
        if whole:
            out += ["", "Notes on whole implementations:", ""] + [r.flag_line(f) for f in whole]
        out.append("")

    # Declared comparisons -------------------------------------------------------------------------------------
    compare = [c for c in dom.get("compare", []) if not only_impls or set(c["ids"]) & set(show)]
    if compare:
        out += ["## Declared comparisons", "",
                "The domain names these comparisons and says what they can and cannot show. Quote the note with any "
                "comparison of these implementations.", ""]
        for c in compare:
            where = f"{did}/runs/{run['id']}/compare/" if not is_default else f"{did}/compare/"
            url = links.site(f"{where}?ids={','.join(c['ids'])}") if (published and (is_default or links.runs)) else None
            out.append(f"- **{c['title']}** ({', '.join(f'`{i}`' for i in c['ids'])}): {c.get('note', '')} "
                       f"{link('Compare on the website', url) if url else ''}".rstrip())
        out.append("")

    # Scenarios -------------------------------------------------------------------------------------------------
    scenarios = [s for s in measured if not only_scenarios or s["id"] in only_scenarios]
    if scenarios and show:
        out += ["## Scenarios", "",
                "Each table shows the main metrics measured in the scenario; the full set is in the dataset.", ""]
    for s in scenarios if show else []:
        sid = s["id"]
        mids = r.measured(sid)
        primary = [m for m in mids if r.metric(m).get("visibility") == "primary"]
        mids = primary or [m for m in mids if r.metric(m).get("visibility", "secondary") == "secondary"] or mids
        lead = next((h["metric"] for h in dom.get("headline", []) if h.get("scenario") == sid and h["metric"] in mids), None)
        if lead:
            mids = [lead] + [m for m in mids if m != lead]
        params = scenario_params(s)
        out += [f"### {s['title']} (`{sid}`)", ""]
        out += [s.get("description", "") + (f" Setup: {', '.join(params)}." if params else ""), ""]
        rows = r.cells([i for i in show if any(r.value(sid, m, i) is not None for m in mids)], sid, mids)
        out += table(["#", "Implementation", *(heading(r.metric(m)["label"], r.metric(m)) for m in mids)], rows)
        missing = [r.label(i) for i in show if not any(r.value(sid, m, i) is not None for m in mids)]
        notes = [r.flag_line(f) for f in r.flags if r.flag_impl(f) in show and r.flag_scenario(f) == sid]
        if missing:
            out += ["", f"Not measured: {names(missing)}."]
        if notes:
            out += ["", *notes]
        out.append("")
    skipped = [f"{s['title']} (`{s['id']}`)" for s in unmeasured if not only_scenarios or s["id"] in only_scenarios]
    if skipped:
        out += [f"Not measured in this run: {names(skipped)}.", ""]

    # Implementations ------------------------------------------------------------------------------------------
    if show:
        out += ["## Implementations", ""]
        cats = sorted({r.impl(i).get("category") for i in show} & set(CATEGORIES), key=list(CATEGORIES).index)
        if len(cats) > 1:
            out += ["Categories: " + "; ".join(f"{c}: {CATEGORIES[c]}" for c in cats)
                    + ". Compare like with like.", ""]
        for iid in show:
            i = r.impl(iid)
            snap = run.get("implementations", {}).get(iid, {})
            stack = ", ".join(x for x in (i.get("language"), i.get("runtime"), i.get("framework")) if x)
            line = f"- **{r.label(iid)}**: {stack}" + (f"; category {i['category']}" if i.get("category") else "") + "."
            if i.get("description"):
                line += f" {i['description']}"
            versions = (snap.get("manifest") or {}).get("versions") or i.get("versions") or {}
            if versions:
                line += " Measured versions: " + ", ".join(f"{k} {v}" for k, v in versions.items()) + "."
            if snap.get("check") and snap["check"] != "ok":
                line += f" Functional check: {snap['check']}."
            page = f"{did}/{iid}/" if is_default else f"{did}/runs/{run['id']}/{iid}/"
            refs = [link("page", links.site(page)) if published and (is_default or links.runs) else None,
                    link("source", links.repo(f"domains/{did}/implementations/{iid}", "tree"))]
            refs = [x for x in refs if x and x.startswith("[")]
            if refs:
                line += f" ({' · '.join(refs)})"
            out.append(line)
            out += [f"  - {n}" for n in i.get("notes", []) if isinstance(n, str)]
        out.append("")

    # Methodology ---------------------------------------------------------------------------------------------
    method = dom.get("methodology", {})
    out += ["## Methodology", ""]
    if method.get("checks"):
        out += ["Checks and what they do:", ""] + [f"- {c['check']}. Effect: {c['effect']}." for c in method["checks"]] + [""]
    if method.get("limitations"):
        out += ["Limitations:", ""] + [f"- {x}" for x in method["limitations"]] + [""]
    refs = [link("Methodology on the website", links.site(f"methodology/#domain-{did}")),
            link("domain document", links.repo(method["document"]) if method.get("document") else None)]
    out += [" · ".join(x for x in refs if x.startswith("[")) or "See docs/methodology.md in the repository.", ""]

    # Other runs ----------------------------------------------------------------------------------------------
    others = [x for x in data.get("runs", []) if x["id"] != run["id"]]
    if others:
        out += ["## Other runs of this domain", ""]
        rows = []
        for x in others:
            md = link(f"{x['id']}.md", links.site(f"{did}/runs/{x['id']}.md")) if links.runs else f"`--run {x['id']}`"
            rows.append([f"`{x['id']}`" + (" (default)" if x["id"] == default else ""), date_text(x.get("created")),
                         machine_text(data.get("machines", {}).get(x.get("machine")), x.get("machine")).split(" (machine")[0],
                         x.get("provenance") or "unlabelled", str(x.get("methodology") or DASH), str(x.get("passes", 0)),
                         run_entry_scope(x) or DASH, md])
        out += table(["Run", "Measured", "Machine", "Who", "Methodology", "Passes", "Scope", "Markdown"], rows) + [""]

    # Data ----------------------------------------------------------------------------------------------------
    out += ["## Data and tools", ""]
    lines = [
        f"- Every metric of every run, as JSON: {link(f'data/{did}.json', links.site(f'data/{did}.json'))} "
        f"(field reference: {link('data page', links.site('data/'))})." if links.site() else None,
        f"- Command line, in a checkout or after installing: `{project.slug} results {did}` prints this page for the "
        f"default run, `--run <id>` another run, `--impl <ids>` and `--scenario <ids>` narrow it, and "
        f"`{project.slug} results <bundle.json>` reads a bundle you measured yourself.",
        f"- How to read and quote these results, for every domain: {link('llms.txt', links.site('llms.txt'))}." if links.site() else None,
        f"- Data license: {project.data_license}." if project.data_license else None,
    ]
    out += [x for x in lines if x]
    return "\n".join(out).rstrip() + "\n"


# ---------------------------------------------------------------------------------------------------------------
# The entry point
# ---------------------------------------------------------------------------------------------------------------

def _data_file_line(links, dom):
    name = f"data/{dom['id']}.json"
    return (f"- {link(name, links.site(name))}: every metric of every run in {dom['title']} (`{dom['id']}`), with "
            f"the metric registry, scenarios, implementations and machines.")


def llms_txt(project, datasets, links):
    """`llms.txt` (https://llmstxt.org): what the project is, where each domain's results are and how to read and
    quote them. It names the default run of each domain but carries no numbers, so it changes only with the
    domains and their default runs."""
    out = [f"# {project.name}", "", f"> {project.tagline}. {project.description}", "",
           "This file is for AI agents (and people) who use the results. Every domain has a Markdown file with the "
           "results of its default run, and every run has one of its own. They are generated from the result bundles "
           "in the repository, like the website, and give each value with its unit, direction, interval and quality "
           "notes, next to the caveats that apply. Read the domain file before quoting a number.", "",
           "## Results", ""]
    for data in datasets:
        dom = data["domain"]
        runs = data.get("runs", [])
        default = next((x for x in runs if x["id"] == data.get("default_run")), None)
        text = f"- {link(dom['title'], links.site(dom['id'] + '.md'))} (`{dom['id']}`): {dom.get('summary', '')}"
        text += f" {len(data['implementations'])} implementations, {len(data['scenarios'])} scenarios"
        if default:
            machine = data.get("machines", {}).get(default.get("machine"))
            text += (f"; default run `{default['id']}` of {date_text(default.get('created'))} on "
                     f"{machine_text(machine, default.get('machine')).split(' (machine')[0]} ({default.get('provenance')})")
        text += f"; {len(runs)} {'run' if len(runs) == 1 else 'runs'} in total."
        if dom.get("status") == "experimental":
            text += " Experimental domain."
        out.append(text)
    out += ["", "## How to read the numbers", "",
            "- Every value is the median over the passes of one run (five by default); each pass measures every "
            "implementation, in a different order. `[lo–hi]` after a value is the 95 % bootstrap interval of that "
            "median, given only with five or more passes.",
            "- Every column names its unit and whether higher or lower is better.",
            "- An index (for example a throughput index) is relative to the implementations of the same run: per "
            "scenario, each value against the best one, as a geometric mean times 100. 100 means best in every scenario "
            "of the index. It changes when the set of implementations changes and is not comparable between runs. "
            "\"no index\" means the index was withheld for the stated reason, never that it is zero.",
            "- Ranks (#) follow the medians. Where two intervals overlap, the order between them is not established.",
            "- (!) marks a value with a quality warning, (i) one with an informational note; the notes are listed "
            "below the table. A marked value still counts.",
            "- Compare values within one run. Runs on other machines or with another methodology version are not "
            "comparable; methodology version 0 is preliminary.",
            "- Who measured: \"reference\" runs were measured by the maintainers; \"community\" runs were submitted, "
            "and CI checked that their summaries match their per-pass data, but nobody reproduced them.",
            "", "## How to quote them", "",
            "- Name the domain, the run id (or its date) and the machine with every number.",
            "- Quote the domain's caveats with the numbers: the first section of each domain file, and the note of a "
            "declared comparison when you compare its implementations.",
            "- Do not generalize beyond the setup the domain file describes (for example a service limited to two "
            "CPU cores and 1 GiB of memory), and compare like with like (the categories say which implementations do "
            "comparable work).",
            "- Link the domain file or the page on the website you took the numbers from.",
            "", "## Command line", "",
            f"In a checkout of the repository or after installing the command ({link('install guide', links.site('install.md'))}); "
            f"none of these needs Docker:", "",
            f"- `{project.slug} results <domain>` prints the domain file for the default run; `--run <id>` shows another "
            f"run, `--impl <ids>` and `--scenario <ids>` narrow it.",
            f"- `{project.slug} results <path/to/bundle.json>` reads a bundle, also one you measured yourself and a "
            f"`--quick` smoke test, which is never published.",
            f"- `{project.slug} list` lists domains, scenarios and implementations.",
            "", "## Data for programs", "",
            f"- {link('data/index.json', links.site('data/index.json'))}: the project and its domains.",
            *[_data_file_line(links, d["domain"]) for d in datasets],
            f"- {link('Data page', links.site('data/'))}: the field reference of these files and the license"
            + (f" ({project.data_license})" if project.data_license else "") + ".",
            f"- {link('Result bundles', links.repo('results', 'tree'))}: the raw per-pass data of every run.",
            "", "## Optional", "",
            f"- {link('Methodology', links.site('methodology/'))}: how every domain is measured.",
            f"- {link('Submitting results', links.repo('docs/guides/submitting-results.md'))}: measure on your own "
            f"hardware and contribute the bundle.",
            f"- {link('Repository', project.repository or None)}: engine, domains, implementations and results."]
    return "\n".join(out).rstrip() + "\n"
