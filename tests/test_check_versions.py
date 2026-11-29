"""tools/check_versions.py: which pins it reads and how it compares versions, without the network."""

import sys

from conftest import ROOT

sys.path.insert(0, str(ROOT / "tools"))
import check_versions as cv  # noqa: E402


def test_reads_the_pins_of_every_ecosystem():
    found = {(p["kind"], p["name"], p["pinned"]) for p in cv.pins()}
    assert ("docker", "library/golang", "1.27.4") in found  # FROM golang:1.27.4-trixie AS build
    assert ("pypi", "fastapi", "0.163.2") in found and ("npm", "fastify", "5.12.8") in found
    assert ("npm", "typescript", "7.1.0-beta") in found and ("github", "oxc-project/tsrs", "7.1.0-beta.tsrs3") in found
    names = {p["name"] for p in cv.pins()}
    assert not any(n.startswith(("mcr.microsoft.com", "gcr.io", "ghcr.io")) or "$" in n for n in names)


def test_compares_versions_and_lines():
    assert cv.key("1.10.0") > cv.key("1.9.9") and cv.key("7.1.0") > cv.key("7.1.0-beta")
    assert not cv.stable("7.1.0-beta") and cv.stable("0.165.0")
    assert cv.newer("6.0.3", ["6.0.3", "6.0.4", "7.0.2", "7.1.0-beta"]) == ("6.0.4", "7.0.2")
    assert cv.newer("7.1.0-beta", ["7.0.2", "7.1.0-rc"]) == (None, None)  # pre-releases never count
    assert cv.newer("2.14.4", ["2.14.3", "2.14.4"]) == (None, None)


def test_report_lists_newer_releases_and_what_could_not_be_checked():
    answers = {
        "https://registry.npmjs.org/typescript": {"versions": {"6.0.3": {}, "6.0.5": {}, "7.0.2": {}}},
        "https://pypi.org/pypi/fastapi/json": {"releases": {"0.163.2": [], "0.165.0": []}},
    }

    def get(url):
        if url.startswith("https://hub.docker.com/"):
            return {"results": [{"name": "1.27.5-trixie"}, {"name": "1.28.0-trixie"}, {"name": "1.28.0-alpine"},
                                {"name": "1.29rc1-trixie"}], "next": None}
        if url not in answers:
            raise OSError("offline")
        return answers[url]

    items = [{"kind": "npm", "name": "typescript", "pinned": "6.0.3", "where": "a"},
             {"kind": "pypi", "name": "fastapi", "pinned": "0.163.2", "where": "b"},
             {"kind": "docker", "name": "library/golang", "pinned": "1.27.4", "suffix": "-trixie", "where": "c"},
             {"kind": "npm", "name": "express", "pinned": "5.3.0", "where": "d"}]
    text, outdated = cv.report(items, get)
    assert outdated == 3
    assert "| npm | `typescript` | 6.0.3 | 6.0.5 | 7.0.2 | `a` |" in text
    assert "| pypi | `fastapi` | 0.163.2 | — | 0.165.0 | `b` |" in text
    assert "| docker | `library/golang` | 1.27.4-trixie | 1.27.5-trixie | 1.28.0-trixie | `c` |" in text
    assert "Not checked:" in text and "`express` (d): OSError: offline" in text


def test_sends_the_github_token_to_the_github_api_only(monkeypatch):
    sent = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b"{}"

    def urlopen(request, timeout):
        sent.append((request.full_url, request.get_header("Authorization")))
        return Response()

    monkeypatch.setenv("GITHUB_TOKEN", "secret")
    monkeypatch.setattr(cv.urllib.request, "urlopen", urlopen)
    cv.fetch_json("https://api.github.com/repos/a/b/releases/latest")
    cv.fetch_json("https://evil.example/api.github.com/x")
    cv.fetch_json("https://api.github.com.evil.example/x")
    assert sent[0][1] == "Bearer secret" and sent[1][1] is None and sent[2][1] is None
