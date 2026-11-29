"""Turn result bundles into the website dataset.

Output (default `site/src/data/`):
    index.json              project identity, domain list
    <domain>.json           metrics, scenarios, implementations, machines, runs with summaries and derived metrics
    llms.txt                entry point for AI agents: where the results are and how to read them (see report.py)
    <domain>.md             the default run of a domain as Markdown
    <domain>/runs/<run>.md  every published run as Markdown

The dataset contains every summarized metric, not only the ones the website shows today, so the
visualization can change without touching collection. Example domains are excluded unless asked for.
Nothing here is committed: CI builds it from the bundles on every deployment.
"""

import datetime as dt
import json
import re
import tomllib
from pathlib import Path

from . import DATASET_SCHEMA, bundle, manifest, report, stats

RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")  # run ids become file names and URL segments


def _compact(s):
    lo, hi = s["ci95"] or (None, None)  # no interval below three passes
    return {"m": s["median"], "lo": lo, "hi": hi, "min": s["min"], "max": s["max"],
            "n": s["n"], "cv": round(s["cv"], 4)}


def derive(domain, summary, withheld=None, best=None):
    """Domain-declared derived metrics, computed from summary medians of one run.

    `geomean_relative` is an index: the geometric mean over the listed scenarios of each implementation's
    value relative to the best one (100 = best everywhere). An implementation gets an index only when it has
    a usable result in every scenario of the index: with an explicit list that is every listed scenario as
    soon as the metric was measured in any of them (a scenario nobody measured withholds the index for
    everybody), with "*" every scenario in which anybody measured it. A missing scenario, a throughput of
    zero or a failed `valid_when` condition (e.g. more than 1 % errors) withholds the index instead of
    flattering it. The reason is
    written to `withheld[implementation][derived id]` so that the website can say why a value is missing.
    The reference of each index is written to `best[derived id][scenario] = {"value", "by"}`: the value that
    counts as 100 in that scenario and the eligible implementations that measured exactly it, in
    implementation order. A scenario left out of the index has no entry, so nobody is crowned for it.
    """
    out = {}
    withheld = {} if withheld is None else withheld
    best_out = {} if best is None else best
    impls = list(summary)
    for d in domain.data.get("derived", []):
        did, kind, metric = d["id"], d["kind"], d["metric"]
        scen = d.get("scenarios", "*")

        def values(iid):
            res = {}
            for sid, metrics in summary[iid].items():
                if (scen == "*" or sid in scen) and metric in metrics:
                    res[sid] = metrics[metric]["median"]
            return res

        def valid(iid, sids):
            cond = d.get("valid_when")
            if not cond:
                return True
            observed = [summary[iid].get(s, {}).get(cond["metric"]) for s in sids]
            return all(o is None or o["median"] <= cond["max"] for o in observed)

        if kind == "max":
            for iid in impls:
                v = values(iid)
                if v:
                    out.setdefault(iid, {})[did] = max(v.values())
        elif kind == "geomean_relative":
            pick = max if domain.metrics[metric].better == "higher" else min
            have = {iid: values(iid) for iid in impls}
            measured = sorted({s for v in have.values() for s in v})
            # An explicit list is the index's definition: once the metric was measured in any of its scenarios,
            # every listed scenario is required, also one that is missing for everybody. A run that did not
            # measure the metric at all gets no index and no reason. "*" spans whatever was measured.
            sids = measured if scen == "*" or not measured else sorted(set(scen))
            complete = [i for i in impls if sids and set(have[i]) == set(sids) and valid(i, sids)]
            # A scenario whose best value is 0 carries no information (nobody did any work, or the metric
            # has a floor of zero): it is left out for everybody rather than skipped per implementation.
            usable = [s for s in sids if complete and pick(have[i][s] for i in complete) > 0]
            # Only implementations that get an index are compared with each other. When no scenario is usable
            # there is nothing to compare with: nobody gets an index, and everybody gets the reason.
            eligible = [i for i in complete if all(have[i][s] > 0 for s in usable)] if usable else []
            best = {s: pick(have[i][s] for i in eligible) for s in usable} if eligible else {}
            for iid in eligible:
                ratios = [have[iid][s] / best[s] if pick is max else best[s] / have[iid][s] for s in best]
                if ratios:
                    out.setdefault(iid, {})[did] = round(100 * stats.geomean(ratios), 2)
            if best:
                best_out[did] = {s: {"value": v, "by": [i for i in eligible if have[i][s] == v]}
                                 for s, v in best.items()}
            label = domain.metrics[metric].label
            cond = d.get("valid_when")
            for iid in impls if sids else []:
                if iid in eligible:
                    continue
                missing = [s for s in sids if s not in have[iid]]
                failing = [s for s in sids if not valid(iid, [s])]
                zero = [s for s in usable if s in have[iid] and have[iid][s] <= 0]
                if missing:
                    reason = f"{label} not measured in: {', '.join(missing)}"
                elif failing:
                    reason = f"{domain.metrics[cond['metric']].label} above {cond['max']:g} in: {', '.join(failing)}"
                elif zero:
                    reason = f"{label} of zero in: {', '.join(zero)}"
                elif not usable:
                    reason = f"Best {label.lower()} of zero in every scenario of the index"
                else:
                    continue
                withheld.setdefault(iid, {})[did] = reason
        else:
            raise ValueError(f"unknown derived kind '{kind}' in {domain.id}/domain.toml")
    return out


def derived_per_pass(domain, passes, derived, best):
    """Each `geomean_relative` index computed per pass, summarized over passes like a measured metric.

    In every pass in which an implementation that has the index measured all scenarios of the index, its values
    of that pass are taken against the run's reference (`best`, the values that count as 100), and the per-pass
    indices are summarized with `stats.summarize`. The result is written as `{implementation: {derived id: compact
    summary}}`. It is not the published index (that is computed from the medians) and is never shown as its
    interval: it only decides which indices are separated (see report.rank_classes). The reference cancels out of
    any comparison between two implementations, so a fixed one does not favour anybody.
    """
    out = {}
    for d in domain.data.get("derived", []):
        did = d["id"]
        if d["kind"] != "geomean_relative" or not best.get(did):
            continue
        ref = {s: b["value"] for s, b in best[did].items()}
        higher = domain.metrics[d["metric"]].better == "higher"
        for iid in derived:
            if did not in derived[iid]:
                continue
            per_pass = []
            for p in passes:
                scen = p.get("results", {}).get(iid, {}).get("scenarios", {})
                vals = {s: scen.get(s, {}).get(d["metric"]) for s in ref}
                if all(isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 for v in vals.values()):
                    ratios = [vals[s] / ref[s] if higher else ref[s] / vals[s] for s in ref]
                    per_pass.append(100 * stats.geomean(ratios))
            s = stats.summarize(per_pass)
            if s:
                out.setdefault(iid, {})[did] = _compact(s)
    return out


REFERENCE_FILE = "reference-runs.toml"


def reference_runs(results_dir):
    """({machine id: public info}, {run ids}) of runs that maintainers measured themselves.

    Approval is per run id, not per machine: the machine id is a hash of hardware facts that every machine
    of the same model shares, so it cannot prove who measured. The file is protected by CODEOWNERS.
    """
    path = Path(results_dir) / REFERENCE_FILE
    if not path.is_file():
        return {}, set()
    with open(path, "rb") as f:
        machines = tomllib.load(f).get("machines", {})
    info = {mid: {k: v for k, v in m.items() if k != "runs"} for mid, m in machines.items()}
    return info, {(mid, rid) for mid, m in machines.items() for rid in m.get("runs", [])}


def _run_entry(domain, b, approved):
    summary = bundle.summarize(b["passes"])  # recomputed: the stored summary is never trusted
    results = {iid: {sid: {mid: _compact(s) for mid, s in metrics.items()} for sid, metrics in scen.items()}
               for iid, scen in summary.items()}
    withheld, best = {}, {}
    derived = derive(domain, summary, withheld, best)
    return {
        "id": b["id"], "created": b["created"], "finished": b.get("finished"), "status": b.get("status"),
        "methodology": b.get("methodology"), "machine": b["machine"]["id"],
        "provenance": "reference" if (b["machine"]["id"], b["id"]) in approved else "community",
        "options": b.get("options", {}), "layout": b.get("layout", {}),
        "tool": b.get("tool", {}), "passes": len(b["passes"]),
        "implementations": {iid: {"image": e.get("image", {}), "check": e.get("check"),
                                  "manifest": e.get("manifest", {})}
                            for iid, e in b["implementations"].items()},
        "results": results,
        "derived": derived,
        "withheld": withheld,  # implementation -> derived metric -> why it has no value
        "best": best,  # derived metric -> scenario -> the value that counts as 100 and who measured it
        # implementation -> index -> the index per pass, summarized: decides which indices are separated
        "derived_per_pass": derived_per_pass(domain, b["passes"], derived, best),
        # recomputed like the summary, so every published run follows the current rules for flags
        "flags": bundle.quality_flags({**b, "summary": summary}, domain),
    }


def default_run_id(domain, runs):
    """The run the website shows first: the domain's `featured_run`, else the best by `rank`."""
    featured = domain.data.get("featured_run")

    def rank(r):  # default view: full coverage first, then reference, newest methodology, complete, passes, newest
        o = r["options"]
        full = o.get("implementations") == "all" and o.get("scenarios") == "all"
        return (full, r["provenance"] == "reference", int(r.get("methodology") or 0), r["status"] == "complete",
                r["passes"], r["created"])

    return featured if any(r["id"] == featured for r in runs) else (max(runs, key=rank)["id"] if runs else None)


def domain_dataset(project, domain, reference=None, approved=None):
    """The published data of one domain: every bundle verified and recomputed, smoke tests and checkpoints left
    out, runs newest first. `reference` and `approved` are those of `reference_runs` (read when not given)."""
    results_dir = project.root / project.run.get("results_dir", "results")
    if reference is None or approved is None:
        reference, approved = reference_runs(results_dir)
    runs, machines = [], {}
    for path, b in bundle.load_all(results_dir, domain.id):
        problems = bundle.verify(b, domain, path)
        if problems:
            raise ValueError(f"{path}: {problems[0]} (+{len(problems) - 1} more)")
        if not b["passes"] or b.get("options", {}).get("quick") or b.get("status") == "running":
            continue  # smoke tests and checkpoints of interrupted runs are never published
        if not RUN_ID_RE.match(str(b["id"])):
            raise ValueError(f"{path}: run id {b['id']!r} must be letters, digits, dots, dashes and underscores")
        runs.append(_run_entry(domain, b, approved))
        machines[b["machine"]["id"]] = {**b["machine"], "reference": reference.get(b["machine"]["id"])}
    runs.sort(key=lambda r: r["created"], reverse=True)
    return {
        "schema": DATASET_SCHEMA,
        "domain": domain.to_public(),
        "metrics": {k: m.to_public() for k, m in domain.metrics.items()},
        "derived": domain.data.get("derived", []),
        "scenarios": [s.to_public() for s in domain.scenarios],
        "implementations": [i.to_public() for i in domain.implementations],
        "machines": machines,
        "runs": runs,
        "default_run": default_run_id(domain, runs),
    }


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def build(project, out_dir, include_examples=False):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    domains = manifest.load_all(project.root)
    results_dir = project.root / project.run.get("results_dir", "results")
    index = {"schema": DATASET_SCHEMA,
             "generated": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
             "project": project.to_public(), "domains": []}
    written, agent_files, datasets = [], [], []
    reference, approved = reference_runs(results_dir)
    for did, domain in domains.items():
        if domain.status == "example" and not include_examples:
            continue
        data = domain_dataset(project, domain, reference, approved)
        written.append(_write(out_dir / f"{did}.json", json.dumps(data, indent=None, separators=(",", ":")) + "\n"))
        index["domains"].append({**domain.to_public(), "runs": len(data["runs"]),
                                 "implementations": len(domain.implementations), "scenarios": len(domain.scenarios),
                                 "machines": len(data["machines"]), "default_run": data["default_run"]})
        datasets.append(data)
        # Markdown for agents, with links relative to where the website serves each file.
        default = next((r for r in data["runs"] if r["id"] == data["default_run"]), None)
        text = (report.run_markdown(project, data, default, report.Links(project)) if default else
                f"# {project.name} results: {domain.title}\n\nNo runs have been published for this domain yet.\n")
        agent_files.append(_write(out_dir / f"{did}.md", text))
        for r in data["runs"]:
            agent_files.append(_write(out_dir / did / "runs" / f"{r['id']}.md",
                                      report.run_markdown(project, data, r, report.Links(project, depth=2))))
    (out_dir / "index.json").write_text(json.dumps(index, indent=1) + "\n", encoding="utf-8", newline="\n")
    agent_files.insert(0, _write(out_dir / "llms.txt", report.llms_txt(project, datasets, report.Links(project))))
    return [out_dir / "index.json", *written, *agent_files]
