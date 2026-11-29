"""Markdown for AI agents: the files `publish` writes next to the dataset, and `benchmania results`."""

import json
import os
import re
import shutil
import subprocess
import sys

import pytest

from benchcore import bundle, manifest, project, publish, report

from conftest import ROOT

LINK = re.compile(r"\]\(([^)\s]+)\)")


def five_passes(domain, rid, created, status="complete", **options):
    """Three implementations in the db scenario over five passes (so with intervals), one warning in pass 2."""
    a, b, c = (i.id for i in domain.implementations[:3])
    passes = []
    for p, f in enumerate([1.0, 1.02, 0.98, 1.01, 0.99], 1):
        passes.append({"index": p, "order": [a, b, c], "results": {
            a: {"scenarios": {"db": {"rps": 1000 * f, "latency_p99_ms": 2.0 * f, "cpu_us_per_req": 100.0}}},
            b: {"scenarios": {"db": {"rps": 2000 * f, "latency_p99_ms": 1.0 * f, "cpu_us_per_req": 50.0}}},
            c: {"scenarios": {"db": {"rps": 1500 * f, "latency_p99_ms": 1.5, "cpu_us_per_req": 70.0}}}}})
    passes[1]["results"][a]["quality"] = {"db": {"flags": ["3 errors (0.10 % of requests)"]}}
    out = {"schema": "benchcore.result/v1", "id": rid, "domain": domain.id, "created": created, "methodology": "1",
           "machine": {"id": "m", "label": "Test box"}, "implementations": {i: {"check": "ok"} for i in (a, b, c)},
           "scenarios": {"db": {}}, "passes": passes, "summary": {}, "quality": {"flags": []},
           "options": {"implementations": "all", "scenarios": "all", "quick": False, **options}}
    return bundle.finish(out, status, domain)


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    """A copy of the domains with three backend bundles: the default run, an older one and a smoke test."""
    root = tmp_path_factory.mktemp("repo")
    shutil.copytree(ROOT / "domains", root / "domains", ignore=shutil.ignore_patterns("node_modules", "target"))
    shutil.copy(ROOT / "benchmania.toml", root / "benchmania.toml")
    d = manifest.load_all(root)["backend"]
    for b in (five_passes(d, "r1", "2026-01-02T00:00:00Z"), five_passes(d, "r0", "2026-01-01T00:00:00Z"),
              five_passes(d, "q", "2026-01-03T00:00:00Z", quick=True)):
        bundle.write(b, root / "results")
    out = root / "out"
    publish.build(project.load(root), out)
    return {"root": root, "out": out, "domain": d, "ids": [i.id for i in d.implementations[:3]]}


def read(path):
    return path.read_text(encoding="utf-8")


def results(repo, *args):
    return subprocess.run([sys.executable, str(ROOT / "benchmania"), "results", *args], capture_output=True,
                          text=True, encoding="utf-8", env={**os.environ, "BENCHCORE_ROOT": str(repo["root"])})


def test_publish_writes_a_file_per_domain_and_run(repo):
    out = repo["out"]
    assert (out / "llms.txt").is_file() and (out / "backend.md").is_file()
    assert sorted(p.name for p in (out / "backend" / "runs").iterdir()) == ["r0.md", "r1.md"]  # never the smoke test
    assert "No runs have been published for this domain yet." in read(out / "ts-compilers.md")
    llms = read(out / "llms.txt")
    assert "[Backend services](backend.md) (`backend`)" in llms and "default run `r1`" in llms
    assert "## How to read the numbers" in llms and "## How to quote them" in llms


def test_values_carry_unit_direction_interval_and_flags(repo):
    a, b, c = repo["ids"]
    text = read(repo["out"] / "backend.md")
    assert "Run `r1`: the default run of this domain" in text
    assert ("| # | Implementation | Throughput (req/s, higher is better) | Not separated from (by throughput) "
            "| Latency p99 (ms, lower is better)") in text
    rows = [line for line in text.splitlines() if line.startswith("| ") and "`)" in line]
    db = [line for line in rows if re.search(r"\| \d[\d,]* \[", line)]
    assert [re.search(r"\(`([^`]+)`\)", line).group(1) for line in db] == [b, c, a]  # best first
    assert re.search(rf"\| 1 \| [^|]+\(`{b}`\) \| 2,000 \[[\d,]+–[\d,]+\] \| none \| [\d.]+ \[[\d.–]+\] · #1 \|", text)
    assert re.search(rf"\| 3 \| [^|]+\(`{a}`\) \| 1,000 \[[\d,]+–[\d,]+\] \(!\) \| none \|", text)  # the warning, on its value
    assert f"(`{a}`), Single query: 3 errors (0.10 % of requests) (pass 2)" in text
    # Six workloads are needed for the throughput index: it is withheld with the reason, never shown as zero.
    assert "no index" in text and "Throughput index: no index for" in text and "Throughput not measured in:" in text
    assert "Not measured in this run:" in text and "Cold start (`startup`)" in text


def test_website_files_link_relative_to_where_they_are_served(repo):
    out = repo["out"]
    for path, prefix in ((out / "backend.md", ""), (out / "llms.txt", ""), (out / "backend" / "runs" / "r0.md", "../../")):
        for url in LINK.findall(read(path)):
            if url.startswith("https://github.com/"):
                continue
            assert not url.startswith(("/", "http")), (path.name, url)  # works under any base path
            assert url.startswith(prefix), (path.name, url)
            target = url[len(prefix):].split("?")[0].split("#")[0]
            if target.endswith((".md", ".txt", ".json")) and not target.startswith(("install.md", "data/")):
                assert (out / target).is_file(), (path.name, url)


def test_no_missing_value_leaks_into_the_text(repo):
    for path in [repo["out"] / "llms.txt", *repo["out"].glob("*.md"), *repo["out"].glob("*/runs/*.md")]:
        text = read(path)
        assert not re.search(r"\b(None|nan|inf|NaN|Infinity|undefined)\b", text), path.name
        assert "{" not in text, path.name  # no unformatted placeholders


def test_other_runs_and_the_run_files(repo):
    default = read(repo["out"] / "backend.md")
    assert "## Other runs of this domain" in default and "[r0.md](backend/runs/r0.md)" in default
    older = read(repo["out"] / "backend" / "runs" / "r0.md")
    assert "not the default run of this domain (that is `r1`)" in older
    assert "[r1.md](../../backend/runs/r1.md)" in older and "(../../backend/runs/r0/" in older


def test_results_command_prints_the_default_run_with_absolute_links(repo):
    p = results(repo, "backend")
    assert p.returncode == 0, p.stderr
    assert p.stdout.startswith("# Benchmania results: Backend services") and "Run `r1`" in p.stdout
    site = project.load(repo["root"]).site_url
    urls = [u for u in LINK.findall(p.stdout) if not u.startswith("https://github.com/")]
    assert urls and all(u.startswith(site) for u in urls)
    assert "/runs/" not in " ".join(urls)  # a terminal may show a run the website does not have yet
    assert "`--run r0`" in p.stdout


def test_results_command_narrows_without_reranking(repo):
    a, b, c = repo["ids"]
    p = results(repo, "backend", "--impl", a, "--scenario", "db")
    assert p.returncode == 0, p.stderr
    assert "Showing 1 of 3 implementations of this run; ranks and indices are those of the whole run." in p.stdout
    assert re.search(rf"\| 3 \| [^|]+\(`{a}`\) \| 1,000", p.stdout) and f"`{b}`)" not in p.stdout.split("## Scenarios")[1]
    assert "### Single query (`db`)" in p.stdout and "### JSON (`json`)" not in p.stdout
    assert "not the default run" in results(repo, "backend", "--run", "r0").stdout


def test_results_command_reads_an_unpublished_bundle(repo):
    quick = repo["root"] / "results" / "backend" / "m" / "q.json"
    p = results(repo, str(quick))
    assert p.returncode == 0, p.stderr
    assert "read from the local file `results/backend/m/q.json`; it is not part of the published dataset" in p.stdout
    assert "This is a smoke test (`--quick`)" in p.stdout
    assert "Who measured: not published yet; once merged it would be labelled community." in p.stdout
    assert "CI checked" not in p.stdout  # nobody submitted it, so nothing was checked
    published = results(repo, str(repo["root"] / "results" / "backend" / "m" / "r1.json"))
    assert "Run `r1`: the default run of this domain" in published.stdout  # a published bundle reads as published


@pytest.mark.parametrize("args, message", [
    (["nope"], "neither a domain"),
    (["backend", "--run", "missing"], "no published run 'missing'"),
    (["backend", "--impl", "ghost"], "not in this run: ghost"),
    (["backend", "--scenario", "nope"], "unknown scenario: nope"),
    (["ts-compilers"], "no published runs in ts-compilers yet"),
])
def test_results_command_explains_what_is_wrong(repo, args, message):
    p = results(repo, *args)
    assert p.returncode != 0 and message in p.stderr


def test_numbers_round_like_the_website():
    cases = json.loads((ROOT / "tests" / "fixtures" / "number-format.json").read_text(encoding="utf-8"))["cases"]
    for value, decimals, expected in cases:
        assert report.number(value, decimals) == expected, (value, decimals)
    assert report.number(-2.5, 0) == "-3" and report.number(-0.004, 2) == "> -0.01"


def test_numbers_read_like_on_the_website():
    assert report.number(1234.5, 1) == "1,234.5"
    assert report.number(0.004, 2) == "< 0.01" and report.number(-0.004, 2) == "> -0.01"
    assert report.number(-0.0, 2) == "0.00" and report.number(-0.0001, 0) == "> -1"  # never "-0.00", as on the site
    assert report.number(float("nan")) == report.DASH and report.number(None) == report.DASH
    metric = {"unit": "ms", "decimals": 2, "better": "lower"}
    assert report.value_text({"m": 1.5, "lo": 1.4, "hi": 1.6, "n": 5}, metric) == "1.50 [1.40–1.60]"
    assert report.value_text({"m": 1.5, "lo": None, "hi": None, "n": 3}, metric) == "1.50"  # no interval below five
    assert report.heading("Latency p99", metric) == "Latency p99 (ms, lower is better)"
    assert report.heading("Throughput index", {"unit": "index", "better": "higher"}) == "Throughput index (higher is better)"
    assert report.cell("a | b\nc") == "a \\| b c"


# ---------------------------------------------------------------------------------------------------------------
# Ties and rank classes
# ---------------------------------------------------------------------------------------------------------------

INDEX_SCENARIOS = ["json", "db", "queries", "updates", "list", "orders"]


def bundle_of(domain, rps, passes=5, versions=None):
    """A bundle in which each implementation has the throughput `rps[id]` in every workload of the throughput index,
    times a per-pass factor (so five passes give an interval of width ±2 %)."""
    factors = [1.0, 1.02, 0.98, 1.01, 0.99][:passes]
    out = {"schema": "benchcore.result/v1", "id": "t1", "domain": domain.id, "created": "2026-11-30T22:00:00Z",
           "finished": "2026-12-01T03:00:00Z", "methodology": "1", "machine": {"id": "m", "label": "Test box"},
           "implementations": {i: {"check": "ok", **({"manifest": {"versions": versions[i]}} if versions and i in versions else {})}
                               for i in rps},
           "scenarios": {s: {} for s in INDEX_SCENARIOS}, "summary": {}, "quality": {"flags": []},
           "options": {"implementations": "all", "scenarios": "all", "quick": False},
           "passes": [{"index": p, "order": list(rps), "results": {
               i: {"scenarios": {s: {"rps": v * f, "error_rate": 0.0, "cpu_us_per_req": 1e6 / (v * f),
                                     "mem_pss_peak_mib": 50.0 * f} for s in INDEX_SCENARIOS}}
               for i, v in rps.items()}} for p, f in enumerate(factors, 1)]}
    finished = out["finished"]
    return {**bundle.finish(out, "complete", domain), "finished": finished}  # finish() stamps the current time


def dataset_of(domain, b):
    entry = publish._run_entry(domain, b, set())
    return {"schema": "benchcore.dataset/v1", "domain": domain.to_public(),
            "metrics": {k: m.to_public() for k, m in domain.metrics.items()}, "derived": domain.data.get("derived", []),
            "scenarios": [s.to_public() for s in domain.scenarios],
            "implementations": [i.to_public() for i in domain.implementations], "machines": {}, "runs": [entry],
            "default_run": entry["id"]}, entry


def markdown_of(repo, b):
    data, entry = dataset_of(repo["domain"], b)
    return report.run_markdown(project.load(repo["root"]), data, entry, report.Links(project.load(repo["root"])))


def row(text, iid, after):
    """The table row of `iid` in the first table after the heading `after`."""
    part = text.split(after, 1)[1]
    return next(line for line in part.splitlines() if line.startswith("| ") and f"(`{iid}`)" in line)


def test_rank_classes_match_the_cases_the_website_is_tested_against():
    cases = json.loads((ROOT / "tests" / "fixtures" / "rank-classes.json").read_text(encoding="utf-8"))["cases"]
    assert len(cases) >= 5
    for case in cases:
        got = report.rank_classes([(e["id"], e["value"]) for e in case["entries"]], case["better"])
        assert got == case["expected"], case["name"]
        assert {report.rank_text(c) for c in got.values()} <= {"1", "2", "3", "4", "1–2", "1–3", "2–3"}


def test_tables_name_who_an_implementation_is_not_separated_from(repo):
    a, b, c = repo["ids"]
    text = markdown_of(repo, bundle_of(repo["domain"], {a: 1000, b: 1010, c: 2000}))
    # a and b overlap (±2 %) in every scenario; c is separated from both.
    assert re.search(rf"^\| 1 \| [^|]+\(`{c}`\) \| [\d,]+ \[[\d,–]+\] \| none \|", row(text, c, "### Single query"))
    assert re.search(rf"^\| 2–3 \| [^|]+\(`{b}`\) \| [\d,]+ \[[\d,–]+\] \| `{a}` \|", row(text, b, "### Single query"))
    assert re.search(rf"^\| 2–3 \| [^|]+\(`{a}`\) \| [\d,]+ \[[\d,–]+\] \| `{b}` \|", row(text, a, "### Single query"))
    # The CPU column (lower is better) carries its own class: a and b overlap there as well.
    assert re.search(r"\| [\d.,]+ \[[\d.,–]+\] · #2–3 \|", row(text, a, "### Single query"))
    # The index is ranked by its per-pass indices: the same tie, and the explanation says how.
    head = row(text, a, "## Headline")
    assert head.startswith("| 2–3 |") and f"| `{b}` |" in head
    assert "Its rank class compares the index computed per pass" in text
    assert "Ranks are classes, not places." in text and "not transitive" in text


def test_per_pass_indices_are_published_but_never_printed_as_the_interval_of_the_index(repo):
    a, b, c = repo["ids"]
    data, entry = dataset_of(repo["domain"], bundle_of(repo["domain"], {a: 1000, b: 1010, c: 2000}))
    per_pass = entry["derived_per_pass"]
    assert set(per_pass) == {a, b, c} and set(per_pass[c]) == {"throughput_index", "efficiency_index"}
    assert per_pass[c]["throughput_index"]["n"] == 5 and per_pass[c]["throughput_index"]["lo"] is not None
    assert per_pass[c]["throughput_index"]["lo"] <= entry["derived"][c]["throughput_index"] <= per_pass[c]["throughput_index"]["hi"]
    head = row(markdown_of(repo, bundle_of(repo["domain"], {a: 1000, b: 1010, c: 2000})), c, "## Headline")
    assert re.search(rf"\(`{c}`\) \| 100\.0 \| none \|", head)  # no [lo–hi] after the index


def test_without_intervals_no_tie_is_claimed_and_that_is_said(repo):
    a, b, c = repo["ids"]
    text = markdown_of(repo, bundle_of(repo["domain"], {a: 1000, b: 1010, c: 2000}, passes=3))
    assert "| Not separated from" not in text
    assert "With 3 passes there is no interval" in text and "neither claim nor exclude a tie" in text
    assert row(text, b, "### Single query").startswith("| 2 |")  # by the median, not a class


def test_values_without_any_interval_in_a_ranked_column_are_named(repo):
    a, b, c = repo["ids"]
    text = markdown_of(repo, bundle_of(repo["domain"], {a: 1000, b: 1010, c: 2000}))
    # The peak memory headline is the highest median over scenarios: it never has an interval.
    assert "Memory has no interval: its ranks follow the medians only and claim no tie." in text
    assert "has no interval: its ranks follow the medians only and claim no tie." in text


# ---------------------------------------------------------------------------------------------------------------
# Versions and dates
# ---------------------------------------------------------------------------------------------------------------

def test_tables_and_the_version_list_name_the_measured_version_and_date(repo):
    a, b, c = repo["ids"]
    versions = {a: {"language": "TypeScript", "runtime": "1.4.4", "framework": "built-in"},
                b: {"language": "C# 14", "runtime": "10.0.15", "sdk": "10.0.404"}}
    text = markdown_of(repo, bundle_of(repo["domain"], {a: 1000, b: 1010, c: 2000}, versions=versions))
    assert "| Main version (measured 30 Nov – 1 Dec 2026) |" in text  # the head of every table
    assert row(text, a, "### Single query").endswith("| Bun 1.4.4 |")
    assert row(text, b, "## Headline").endswith("| .NET 10.0.15 |")
    listed = text.split("## Measured versions", 1)[1]
    assert row(listed, a, "|---") == f"| TypeScript · Bun (`{a}`) | 30 Nov – 1 Dec 2026 | Bun 1.4.4 |"
    assert f"(`{b}`) | 30 Nov – 1 Dec 2026 | C# 14, .NET 10.0.15, sdk 10.0.404 |" in listed
    # A run that recorded no versions says so; it never borrows today's manifest.
    assert f"(`{c}`) | 30 Nov – 1 Dec 2026 | not recorded in this run |" in listed
    assert row(text, c, "### Single query").endswith("| not recorded |")
    assert "Quote the version and the date with every number" in text


def test_every_manifest_reads_as_named_versions():
    for d in manifest.load_all(ROOT).values():
        for impl in d.implementations:
            pub = impl.to_public()
            entries = report.version_entries(pub, pub.get("versions"))
            assert entries, impl.id
            for e in entries:
                assert any(ch.isdigit() for ch in e) and "None" not in e and "/" not in e, (impl.id, e)
            assert report.main_version(pub, pub["versions"]) in entries, impl.id
    rust = {"language": "Rust", "framework": "axum"}
    assert report.version_entries(rust, {"language": "1.100.0", "framework": "0.8.9", "base_image": "gcr.io/x/cc-debian13"}) \
        == ["Rust 1.100.0", "axum 0.8.9"]
    assert report.main_version(rust, {"language": "1.100.0", "framework": "0.8.9"}) == "axum 0.8.9"
    assert report.version_entries({"runtime": "Node.js 24"}, {"runtime": "24.11.0"}) == ["Node.js 24.11.0"]
    assert report.main_version({"framework": "stdlib", "language": "Go"}, {"language": "1.27.4", "framework": "stdlib"}) == "Go 1.27.4"


def test_dates_are_absolute():
    assert report.dates_text("2026-11-18T02:30:18Z", "2026-11-18T07:36:53Z") == "18 Nov 2026"
    assert report.dates_text("2026-11-17T23:23:11Z", "2026-11-18T01:39:13Z") == "17–18 Nov 2026"
    assert report.dates_text("2026-11-30T22:00:00Z", "2026-12-01T03:00:00Z") == "30 Nov – 1 Dec 2026"
    assert report.dates_text("2026-12-31T22:00:00Z", "2027-01-01T03:00:00Z") == "31 Dec 2026 – 1 Jan 2027"
    assert report.dates_text("2026-11-18T02:30:18Z", None) == "18 Nov 2026"
    assert report.dates_text(None) == report.DASH


def test_llms_txt_tells_agents_to_quote_version_and_date_and_not_to_crown_a_tie(repo):
    llms = read(repo["out"] / "llms.txt")
    assert "Name the measured version and the measurement date with every number" in llms
    assert "major or minor version" in llms and "rough guide" in llms
    assert "Ranks are classes." in llms and "Never call an implementation the fastest" in llms
    for path in [repo["out"] / "llms.txt", repo["out"] / "backend.md", *repo["out"].glob("*/runs/*.md")]:
        assert not re.search(r"\b(ago|recently|yesterday|last (week|month|year))\b", read(path)), path.name
