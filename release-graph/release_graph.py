#!/usr/bin/env python3
"""Checks that the newest releases of the platform packages fit together.

    release_graph.py check [DIRECTORY]          one package: its Package.swift against the newest releases
    release_graph.py platform                   every package: the newest tags against each other
    release_graph.py plan NAME=VERSION ...      which packages would shut out these planned releases
    release_graph.py heads                      what the default branches would get wrong in their next release
    release_graph.py order                      the release order, dependencies first
    release_graph.py probe DIRECTORY            writes a package that requires all newest releases at once

Only Python and git are needed. The script reads public repositories without credentials. It reads
manifests as text, so requirements inside #if os(macOS) count on every machine. It never runs them.
"""
import argparse
import json
import re
import subprocess
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

OWNER = "ThorFuchs"
PACKAGES = Path(__file__).with_name("packages.json")
VERSION = r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?"
URL = re.compile(rf'url:\s*"https://github\.com/{OWNER}/([^/"]+?)(?:\.git)?/?"', re.I)
FORMS = [
    ("range", re.compile(rf'"({VERSION})"\s*\.\.<\s*"({VERSION})"')),
    ("minor", re.compile(rf'\.upToNextMinor\(\s*from:\s*"({VERSION})"')),
    ("major", re.compile(rf'(?:\.upToNextMajor\(\s*)?from:\s*"({VERSION})"')),
    ("exact", re.compile(rf'exact(?::\s*|\(\s*)"({VERSION})"')),
    ("revision", re.compile(r'revision(?::\s*|\(\s*)"([^"]+)"')),
    ("branch", re.compile(r'branch(?::\s*|\(\s*)"([^"]+)"')),
]


class GraphError(Exception):
    """Something that keeps the check from giving an answer. Never treated as a pass."""


def number(text):
    """A stable version as a tuple, or None. A leading v counts, as it does for SwiftPM."""
    match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", text)
    return tuple(map(int, match.groups())) if match else None


def canonical(name):
    """The spelling in packages.json. SwiftPM ignores case in the name of a package."""
    if not hasattr(canonical, "names"):
        data = json.loads(PACKAGES.read_text()) if PACKAGES.is_file() else {"packages": [], "retired": {}}
        canonical.names = {known.lower(): known for known in [*data["packages"], *data["retired"]]}
    return canonical.names.get(name.lower(), name)


def lower(text):
    return tuple(map(int, text.split("-")[0].split(".")))


def requirements(manifest):
    """{package: (form, text, lower bound, upper bound)} of the platform dependencies in a manifest."""
    source = re.sub(r"/\*.*?\*/", "", manifest, flags=re.S)
    source = re.sub(r"(?m)(^|\s)//.*$", "", source)
    found, urls = {}, list(URL.finditer(source))
    for index, url in enumerate(urls):
        stop = urls[index + 1].start() if index + 1 < len(urls) else len(source)
        # The requirement ends where the next dependency begins, in whatever way that one is written.
        rest = re.split(r"\.package\(|Dependency\.package\(|\btargets:", source[url.end():stop])[0]
        hits = [(match.start(), form, match) for form, pattern in FORMS if (match := pattern.search(rest))]
        if not hits:
            raise GraphError(f"The requirement of {url[1]} could not be read")
        _, form, match = min(hits, key=lambda hit: hit[0])
        name, low, high = canonical(url[1]), None, None
        if form == "range":
            text, low, high = f"{match[1]} ..< {match[2]}", lower(match[1]), lower(match[2])
        elif form in ("minor", "major"):
            low = lower(match[1])
            high = (low[0], low[1] + 1, 0) if form == "minor" else (low[0] + 1, 0, 0)
            text = f"{match[1]} ..< {'.'.join(map(str, high))}"
        else:
            text = f"{form} {match[1][:12]}"
            low = lower(match[1]) if form == "exact" else None
        if name in found and found[name] != (form, text, low, high):
            raise GraphError(f"{name} is required in two different ways")
        found[name] = (form, text, low, high)
    return found


def admits(requirement, version):
    form, _, low, high = requirement
    if form == "exact":
        return version == low
    return high is not None and low <= version < high


def judge(name, manifest, newest, released):
    """(errors, warnings) for one manifest. newest maps a package to its newest tag or None."""
    errors, warnings = [], []
    for dependency, requirement in requirements(manifest).items():
        form, text = requirement[:2]
        tag = newest.get(dependency)
        if form in ("exact", "revision", "branch"):
            line = f"{name} pins {dependency} ({text}); a release needs a version range"
            (errors if released else warnings).append(line)
        if tag is None:
            if form not in ("revision", "branch"):
                errors.append(f"{name} requires {dependency} {text}, which has no release")
        elif form not in ("revision", "branch") and not admits(requirement, number(tag)):
            errors.append(f"{name} requires {dependency} {text}; the newest release is {tag}")
    return errors, warnings


def newest_tag(name):
    """The newest stable tag, or None for a repository without one."""
    result = subprocess.run(["git", "ls-remote", "--tags", "--refs", f"https://github.com/{OWNER}/{name}.git"],
                            capture_output=True, text=True, timeout=60)
    if result.returncode:
        raise GraphError(f"The tags of {name} could not be read: {result.stderr.strip()[-200:]}")
    tags = [line.rsplit("/", 1)[1] for line in result.stdout.splitlines()]
    return max(filter(number, tags), key=number, default=None)


def manifest_at(name, ref):
    url = f"https://raw.githubusercontent.com/{OWNER}/{name}/{ref}/Package.swift"
    try:
        with urllib.request.urlopen(url, timeout=60) as answer:
            return answer.read().decode()
    except OSError as error:
        raise GraphError(f"The manifest of {name} at {ref} could not be read: {error}") from error


def load_packages():
    data = json.loads(PACKAGES.read_text())
    listed = [*data["packages"], *data["retired"]]
    twice = sorted({name for name in listed if listed.count(name) > 1})
    if twice:
        raise GraphError(f"Listed more than once: {', '.join(twice)}")
    return data


def read_platform(data):
    """The newest tags and their manifests, for all active packages."""
    with ThreadPoolExecutor(8) as pool:
        newest = dict(zip(data["packages"], pool.map(newest_tag, data["packages"])))
        tagged = [name for name, tag in newest.items() if tag]
        manifests = dict(zip(tagged, pool.map(lambda name: manifest_at(name, newest[name]), tagged)))
    return newest, manifests


def judge_platform(data, newest, manifests):
    errors = []
    for name, manifest in sorted(manifests.items()):
        errors += judge(name, manifest, newest, released=True)[0]
        for dependency in requirements(manifest):
            if dependency in data["retired"]:
                errors.append(f"{name} still depends on {dependency}, replaced by {data['retired'][dependency]}")
    return errors


def levels(manifests):
    """Release order: every package after the packages it depends on."""
    left = {name: set(requirements(text)) & set(manifests) for name, text in manifests.items()}
    order = []
    while left:
        ready = sorted(name for name, needs in left.items() if not needs & set(left))
        if not ready:
            raise GraphError(f"Dependency cycle among {', '.join(sorted(left))}")
        order.append(ready)
        for name in ready:
            del left[name]
    return order


def traits(manifest):
    """The names of all traits, so optional dependencies are part of the probe as well."""
    names = re.findall(r'\.trait\(\s*name:\s*"([^"]+)"', manifest)
    for group in re.findall(r'traits:\s*\[((?:\s*"\w+",?)+)\s*\]\s*,\s*dependencies:', manifest):
        names += re.findall(r'"(\w+)"', group)
    return sorted(set(names))


def write_probe(directory, versions, manifests):
    """A package that requires the given releases exactly, with every trait and all library products."""
    root = Path(directory)
    (root / "Sources/Probe").mkdir(parents=True, exist_ok=True)
    (root / "Sources/Probe/Probe.swift").write_text("")
    packages, products = [], []
    for name, tag in sorted(versions.items()):
        # Products and traits that exist only on Apple platforms can't be used in a probe on Linux.
        manifest = re.sub(r"#if os\(macOS\).*?(?:#else(.*?))?#endif", lambda match: match[1] or "",
                          manifests[name], flags=re.S)
        enabled = "".join(f'"{trait}", ' for trait in traits(manifest)).rstrip(", ")
        packages.append(f'        .package(url: "https://github.com/{OWNER}/{name}.git", '
                        f'exact: "{tag.removeprefix("v")}"' + (f", traits: [{enabled}]" if enabled else "") + "),")
        for product in sorted(set(re.findall(r'\.library\(\s*name:\s*"([^"]+)"', manifest))):
            products.append(f'            .product(name: "{product}", package: "{name}"),')
    (root / "Package.swift").write_text("\n".join([
        "// swift-tools-version: 6.2", "import PackageDescription", "",
        'let package = Package(name: "Probe", platforms: [.macOS("26.0")], dependencies: [', *packages,
        "    ], targets: [", '        .target(name: "Probe", dependencies: [', *products, "        ]),", "    ])", ""]))


def report(errors, warnings, fine):
    for line in warnings:
        print(f"warning: {line}")
    for line in errors:
        print(f"error: {line}")
    if not errors:
        print(fine)
    return 1 if errors else 0


def pairs(values):
    result = {}
    for value in values:
        name, _, version = value.partition("=")
        if not number(version):
            raise GraphError(f"{value} is not NAME=MAJOR.MINOR.PATCH")
        result[name] = version
    return result


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("check")
    one.add_argument("directory", nargs="?", default=".")
    commands.add_parser("platform")
    commands.add_parser("heads")
    commands.add_parser("order")
    commands.add_parser("plan").add_argument("releases", nargs="+")
    probe = commands.add_parser("probe")
    probe.add_argument("directory")
    options = parser.parse_args(arguments)

    if options.command == "check":
        root = Path(options.directory).resolve()
        manifest = (root / "Package.swift").read_text()
        needed = sorted(requirements(manifest))
        with ThreadPoolExecutor(8) as pool:
            newest = dict(zip(needed, pool.map(newest_tag, needed)))
        errors, _ = judge(root.name, manifest, newest, released=True)
        return report(errors, [], f"All {len(needed)} platform dependencies accept the newest releases.")

    data = load_packages()
    newest, manifests = read_platform(data)
    if options.command == "platform":
        errors = judge_platform(data, newest, manifests)
        without = sorted(name for name, tag in newest.items() if not tag)
        if without:
            print(f"Without a release: {', '.join(without)}")
        return report(errors, [], f"The newest releases of {len(manifests)} packages fit together.")
    if options.command == "plan":
        planned = pairs(options.releases)
        unknown = set(planned) - set(newest)
        if unknown:
            raise GraphError(f"Not in packages.json: {', '.join(sorted(unknown))}")
        before = set(judge_platform(data, newest, manifests))
        after = [line for line in judge_platform(data, newest | planned, manifests) if line not in before]
        return report(after, [], "No released package shuts out these versions.")
    if options.command == "heads":
        with ThreadPoolExecutor(8) as pool:
            heads = dict(zip(data["packages"], pool.map(lambda name: manifest_at(name, "HEAD"), data["packages"])))
        lines = judge_platform(data, newest, heads)
        for line in lines:
            print(f"warning: {line}")
        return 0
    if options.command == "order":
        for step, names in enumerate(levels(manifests), start=1):
            print(f"{step}. " + ", ".join(f"{name} {newest[name]}" for name in names))
        return 0
    write_probe(options.directory, {name: newest[name] for name in manifests}, manifests)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except GraphError as error:
        print(f"error: {error}")
        sys.exit(2)
