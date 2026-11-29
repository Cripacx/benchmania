#!/usr/bin/env python3
"""Report pinned versions for which a newer stable release exists upstream.

    python3 tools/check_versions.py [--output report.md]

Reads the pins of every domain: Docker Hub base images in Dockerfiles (`FROM golang:1.27.4-trixie`), exact npm
dependencies in package.json files and the npm package of each compiler (`[compiler] package` with its entry in
`[versions]`), `==` pins in requirements.in, and the latest GitHub release of a compiler's `repository`. It prints a
Markdown report and always exits 0: an outdated pin is information, not a failure. A scheduled workflow
(.github/workflows/versions.yml) turns the report into an issue.

This is the only place that asks the network about versions: `publish` and the website build never do, so the
published pages state what was measured, and this report says what has been released since.
"""

import argparse
import json
import os
import re
import sys
import tomllib
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSION = re.compile(r"^v?(\d+(?:\.\d+)+)(.*)$")


def key(version):
    """Sortable form: numbers first; a pre-release ("7.1.0-beta") sorts before its release."""
    m = VERSION.match(version)
    nums = tuple(int(x) for x in m.group(1).split(".")) if m else ()
    return nums, not (m and re.match(r"^[-.]?(alpha|beta|rc|dev|pre|preview|next|canary)", m.group(2), re.I))


def stable(version):
    m = VERSION.match(version)
    return bool(m) and not m.group(2)


def pins(root=ROOT):
    """[{kind, name, pinned, where, suffix?}] for every pin the check understands."""
    out = []
    for path in sorted((root / "domains").rglob("Dockerfile*")):
        for line in path.read_text(encoding="utf-8").splitlines():
            m = re.match(r"^FROM\s+(\S+)", line.strip(), re.I)
            ref = m.group(1).split("@")[0] if m else ""
            image, _, tag = ref.rpartition(":")
            if not m or "$" in ref or not image or ("/" in image and "." in image.split("/")[0]):
                continue  # build arguments, untagged images and other registries (mcr.microsoft.com, ghcr.io, gcr.io)
            v = VERSION.match(tag)
            if v:
                out.append({"kind": "docker", "name": image if "/" in image else f"library/{image}", "pinned": v.group(1),
                            "suffix": v.group(2), "where": str(path.relative_to(root))})
    for path in sorted((root / "domains").rglob("package.json")):
        if "node_modules" in path.parts:
            continue
        deps = json.loads(path.read_text(encoding="utf-8")).get("dependencies", {})
        out += [{"kind": "npm", "name": n, "pinned": v, "where": str(path.relative_to(root))}
                for n, v in deps.items() if re.match(r"^\d+\.\d+\.\d+", v)]
    for path in sorted((root / "domains").rglob("requirements.in")):
        for line in path.read_text(encoding="utf-8").splitlines():
            m = re.match(r"^([A-Za-z0-9_.-]+)(\[[^\]]*\])?==(\S+)", line.strip())
            if m:
                out.append({"kind": "pypi", "name": m.group(1), "pinned": m.group(3), "where": str(path.relative_to(root))})
    for path in sorted((root / "domains").glob("*/implementations/*/impl.toml")):
        impl = tomllib.loads(path.read_text(encoding="utf-8"))
        comp, versions = impl.get("compiler") or {}, impl.get("versions") or {}
        pinned = versions.get(comp.get("package"))
        if pinned:
            out.append({"kind": "npm", "name": comp["package"], "pinned": pinned, "where": str(path.relative_to(root))})
            repo = re.match(r"^https://github\.com/([^/]+/[^/]+?)/?$", comp.get("repository") or "")
            if repo:
                out.append({"kind": "github", "name": repo.group(1), "pinned": pinned, "where": str(path.relative_to(root))})
    return out


def fetch_json(url):
    headers = {"Accept": "application/json", "User-Agent": "benchmania-version-check"}
    # The token goes to the GitHub API host only, never to a URL that merely contains its name.
    if urllib.parse.urlsplit(url).hostname == "api.github.com" and os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
        return json.load(r)


def released(pin, get=fetch_json):
    """The versions released upstream (for Docker: tags of the same shape; for GitHub: the latest release)."""
    if pin["kind"] == "npm":
        return list(get(f"https://registry.npmjs.org/{pin['name']}")["versions"])
    if pin["kind"] == "pypi":
        return list(get(f"https://pypi.org/pypi/{pin['name']}/json")["releases"])
    if pin["kind"] == "github":
        return [get(f"https://api.github.com/repos/{pin['name']}/releases/latest")["tag_name"].lstrip("v")]
    parts = pin["pinned"].count(".")
    shape = re.compile(rf"^(\d+(?:\.\d+){{{parts}}}){re.escape(pin['suffix'])}$")
    url, found = (f"https://hub.docker.com/v2/repositories/{pin['name']}/tags?page_size=100"
                  f"&name={pin['suffix'].lstrip('-') or ''}&ordering=last_updated"), []
    for _ in range(3):  # the newest tags come first; three pages are plenty
        page = get(url)
        found += [m.group(1) for t in page.get("results", []) if (m := shape.match(t.get("name", "")))]
        url = page.get("next")
        if not url:
            break
    return found


def newer(pinned, versions):
    """(newest stable release of the pin's major.minor line, newest stable release), each only if newer than the pin."""
    line = key(pinned)[0][:2]
    ok = [v for v in versions if stable(v) and key(v) > key(pinned)]
    same = [v for v in ok if key(v)[0][:2] == line]
    return (max(same, key=key) if same else None), (max(ok, key=key) if ok else None)


def report(items, get=fetch_json):
    """(Markdown, number of outdated pins)."""
    rows, errors = [], []
    for pin in items:
        try:
            same, latest = newer(pin["pinned"], released(pin, get))
        except Exception as e:  # one unreachable registry must not hide the others
            errors.append(f"- {pin['kind']} `{pin['name']}` ({pin['where']}): {type(e).__name__}: {e}")
            continue
        if latest:
            sfx = pin.get("suffix", "")
            rows.append(f"| {pin['kind']} | `{pin['name']}` | {pin['pinned']}{sfx} | {same + sfx if same else '—'} | "
                        f"{latest}{sfx} | `{pin['where']}` |")
    out = ["# Newer upstream versions", "",
           f"{len(rows)} of {len(items)} pinned versions have a newer stable release. Published results stay what they "
           "are: a new version needs a new run before its numbers can be published.", ""]
    if rows:
        out += ["A newer release in the same major.minor line is usually a patch update. A newer line can change "
                "performance: it needs a new run, and sometimes a variant of its own next to the old one (like tsc 6.0 "
                "and 7.0).", "",
                "| Source | Package | Pinned | Newer in its line | Newest stable | Pinned in |", "|---|---|---|---|---|---|",
                *sorted(set(rows)), ""]
    if errors:
        out += ["Not checked:", "", *errors, ""]
    return "\n".join(out), len(set(rows))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--output", help="write the report to this file as well")
    args = ap.parse_args(argv)
    text, _ = report(pins())
    print(text)
    if args.output:
        Path(args.output).write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
