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
    assert "| # | Implementation | Throughput (req/s, higher is better) | Latency p99 (ms, lower is better)" in text
    rows = [line for line in text.splitlines() if line.startswith("| ") and "`)" in line]
    db = [line for line in rows if re.search(r"\| \d[\d,]* \[", line)]
    assert [re.search(r"\(`([^`]+)`\)", line).group(1) for line in db] == [b, c, a]  # best first
    assert re.search(rf"\| 1 \| [^|]+\(`{b}`\) \| 2,000 \[[\d,]+–[\d,]+\] \|", text)
    assert re.search(rf"\| 3 \| [^|]+\(`{a}`\) \| 1,000 \[[\d,]+–[\d,]+\] \(!\) \|", text)  # the warning, on its value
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
