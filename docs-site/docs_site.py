#!/usr/bin/env python3
"""Builds the documentation website of a Swift package. See the README.

    python3 docs_site.py PACKAGE [--design Documentation/Site] [--serve]

The guides, the API reference and the program output come from the newest stable
release, or from the newest prerelease if site.json asks for it. The landing page and its examples come from the checkout.
"""
import argparse
import functools
import html
import http.server
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.parse

TOOL = Path(__file__).resolve().parent
TEMPLATE = TOOL / "template"
OWNER = "https://github.com/ThorFuchs"
PLATFORM = "https://thorfuchs.github.io/"
KEYS = {"repository", "name", "title", "description", "family", "mark", "nav", "docs", "outputs"}
OPTIONAL = {"prereleases": False, "former_root": None}


class SiteError(Exception):
    pass


def run(*command, cwd):
    print("$", *command, file=sys.stderr, flush=True)
    result = subprocess.run(command, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if result.returncode:
        raise SiteError(f"{' '.join(command)}\n{result.stdout}{result.stderr}")
    return result.stdout


# Colors: a family has one color for light and one for dark. Everything else is
# a tint with the same hue. The numbers are lightness and the highest chroma.

TINTS = [
    {"ink": (.24, .02), "muted": (.46, .03), "accent-soft": (.94, .018), "wash": (.985, .004),
     "line": (.885, .014), "code-bg": (.96, .007)},
    {"ink": (.945, .012), "muted": (.77, .025), "accent-soft": (.32, .035), "wash": (.205, .015),
     "surface": (.245, .018), "line": (.36, .03), "code-bg": (.175, .012)},
]


def linear(color):
    channels = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    return [c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4 for c in channels]


def oklch(color):
    r, g, b = linear(color)
    l, m, s = (x ** (1 / 3) for x in (.4122214708 * r + .5363325363 * g + .0514459929 * b,
                                     .2119034982 * r + .6806995451 * g + .1073969566 * b,
                                     .0883024619 * r + .2817188376 * g + .6299787005 * b))
    a = 1.9779984951 * l - 2.428592205 * m + .4505937099 * s
    b = .0259040371 * l + .7827717662 * m - .808675766 * s
    return .2104542553 * l + .793617785 * m - .0040720468 * s, math.hypot(a, b), math.atan2(b, a)


def from_oklch(lightness, chroma, hue):
    a, b = chroma * math.cos(hue), chroma * math.sin(hue)
    l = (lightness + .3963377774 * a + .2158037573 * b) ** 3
    m = (lightness - .1055613458 * a - .0638541728 * b) ** 3
    s = (lightness - .0894841775 * a - 1.291485548 * b) ** 3
    channels = (4.0767416621 * l - 3.3077115913 * m + .2309699292 * s,
                -1.2684380046 * l + 2.6097574011 * m - .3413193965 * s,
                -.0041960863 * l - .7034186147 * m + 1.707614701 * s)
    srgb = (12.92 * c if c <= .0031308 else 1.055 * c ** (1 / 2.4) - .055 for c in channels)
    return "#" + "".join(f"{round(255 * min(1, max(0, c))):02x}" for c in srgb)


def palette(family):
    """The light and the dark variables of a family."""
    families = json.loads((TOOL / "colors.json").read_text())
    if family not in families:
        raise SiteError(f"colors.json has no family {family!r}")
    modes = []
    for accent, tints, step in zip(families[family], TINTS, (-.07, .04)):
        lightness, chroma, hue = oklch(accent)
        colors = {"surface": "#ffffff", "accent": accent.lower(),
                  "accent-strong": from_oklch(lightness + step, chroma, hue)}
        colors.update((name, from_oklch(l, min(c, chroma), hue)) for name, (l, c) in tints.items())
        modes.append(colors)
    return modes


def color_css(modes):
    light, dark = ("".join(f"--{name}: {value}; " for name, value in mode.items()) for mode in modes)
    return f":root {{ {light}}}\n@media (prefers-color-scheme: dark) {{ :root {{ {dark}}} }}\n"


def docc_theme(modes):
    def both(name):
        return {"light": modes[0][name], "dark": modes[1][name]}
    return {"meta": {}, "theme": {"color": {
        "documentation-intro-fill": both("accent-soft"), "documentation-intro-accent": both("accent"),
        "documentation-intro-title": both("ink"), "documentation-intro-eyebrow": both("muted"),
        "documentation-intro-figure": both("ink"), "link": both("accent"), "nav-link-color": both("accent"),
        "nav-dark-link-color": modes[1]["accent"], "fill-light-blue-secondary": both("accent-soft"),
    }}, "features": {"docs": {"quickNavigation": {"enable": True}}}}


def icon(mark, modes):
    light, dark = modes
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><style>'
        f'rect{{fill:{light["accent"]}}}path{{stroke:{light["wash"]}}}'
        f'@media(prefers-color-scheme:dark){{rect{{fill:{dark["accent"]}}}path{{stroke:{dark["wash"]}}}}}'
        '</style><rect width="32" height="32" rx="9"/>'
        f'<path d="{html.escape(mark)}" fill="none" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg>\n')


# Pages

def panel(identifier, title, body, copy=True):
    label = html.escape(title)
    button = (f'<button class="copy" type="button" data-copy="{identifier}" aria-label="Copy: {label}" hidden>Copy</button>'
              if copy else "")
    return (f'<div class="panel"><header><span>{label}</span>{button}</header><pre id="{identifier}" tabindex="0" '
            f'role="region" aria-label="{label}"><code>{body}</code></pre></div>')


def render(text, values, outputs, design):
    """Fills {{name}} first, then {{code|…}}, {{file|…}}, {{output|…}} and {{html|…}}."""
    def value(match):
        if match[1] not in values:
            raise SiteError(f"unknown placeholder {match[0]}")
        return values[match[1]]

    def block(match):
        kind, *fields = match[1].split("|", 3)
        if kind in {"output", "html"} and fields[-1] not in outputs:
            raise SiteError(f"site.json has no output {fields[-1]!r}")
        if kind == "html" and len(fields) == 1:
            return outputs[fields[0]]
        if kind not in {"code", "file", "output"} or len(fields) != 3:
            raise SiteError(f"unknown placeholder {match[0]}")
        identifier, title, content = fields
        if kind == "file":
            content = (design / content).read_text(encoding="utf-8")
        elif kind == "output":
            content = outputs[content]
        return panel(identifier, title, html.escape(content.strip("\n")), copy=kind != "output")

    text = re.sub(r"\{\{(\w+)\}\}", value, text)
    return re.sub(r"\{\{(\w+\|.+?)\}\}", block, text, flags=re.S)


def frame(site, main, values):
    nav = [*site["nav"], [values["repo_url"], "GitHub"], [PLATFORM, "All packages"]]
    values = {**values, "main": main,
              "nav": "\n      ".join(f'<a href="{html.escape(link)}">{html.escape(text)}</a>' for link, text in nav)}
    page = (TEMPLATE / "page.html").read_text(encoding="utf-8")
    return re.sub(r"\{\{(\w+)\}\}", lambda match: values[match[1]], page)


def check(folder, modules, base):
    """Every local link and anchor of the landing page works, and it links every module."""
    page = (folder / "index.html").read_text(encoding="utf-8")
    markup = re.sub(r"<pre\b.*?</pre>", "", page, flags=re.S)
    identifiers = re.findall(r'\sid="([^"]+)"', page)
    problems = [f"the id {name} is used twice" for name in sorted({n for n in identifiers if identifiers.count(n) > 1})]
    links = [html.unescape(link) for link in re.findall(r'\b(?:href|src)="([^"]+)"', markup)]
    for link in links:
        if link.startswith("#"):
            if link[1:] not in identifiers:
                problems.append(f"no element for {link}")
        elif not urllib.parse.urlsplit(link).scheme:
            target = folder / urllib.parse.unquote(link.split("#")[0].removeprefix(base))
            if not (target / "index.html" if link.split("#")[0].endswith("/") else target).is_file():
                problems.append(f"no file for {link}")
    for module in modules:
        if f"{module}/documentation/{module.lower()}/" not in links:
            problems.append(f"the landing page does not link the reference of {module}")
    if problems:
        raise SiteError("The website has errors:\n  " + "\n  ".join(problems))


# Building

def newest_release(package, prereleases=False):
    """The newest X.Y.Z, or with prereleases also X.Y.Z-beta.N, which comes before X.Y.Z."""
    def order(match):
        numbers, stage = match[1], match[2]
        parts = [(0, int(part), "") if part.isdigit() else (1, 0, part) for part in (stage or "").split(".")]
        return [int(number) for number in numbers.split(".")], stage is None, parts

    tags = (re.fullmatch(r"(\d+\.\d+\.\d+)(?:-([0-9A-Za-z.-]+))?", tag)
            for tag in run("git", "tag", "--list", cwd=package).split())
    newest = max((tag for tag in tags if tag and (prereleases or not tag[2])), key=order, default=None)
    return newest and newest[0]


def redirects(target, module):
    """The reference was at the root of the website before it moved to its module. Old links lead to the new place."""
    for page in sorted((target / module / "documentation").rglob("index.html")):
        old = target / page.relative_to(target / module)
        link = html.escape(urllib.parse.quote(
            os.path.relpath(page.parent, old.parent).replace(os.sep, "/")) + "/")
        old.parent.mkdir(parents=True, exist_ok=True)
        old.write_text(f'<!doctype html>\n<html lang="en"><meta charset="utf-8"><title>Moved</title>\n'
                       f'<meta http-equiv="refresh" content="0; url={link}"><link rel="canonical" href="{link}">\n'
                       f'<p>This page has <a href="{link}">moved</a>.</p></html>\n', encoding="utf-8")


def checkout(package, revision, folder):
    """A clean clone at the documented revision. It keeps its build products between runs."""
    if (folder / ".git").exists() and run("git", "rev-parse", "HEAD", cwd=folder).strip() == revision:
        return
    shutil.rmtree(folder, ignore_errors=True)
    folder.parent.mkdir(parents=True, exist_ok=True)
    run("git", "clone", "--quiet", "--shared", "--no-checkout", str(package), str(folder), cwd=package)
    run("git", "checkout", "--quiet", "--detach", revision, cwd=folder)


def load(design):
    site = json.loads((design / "site.json").read_text(encoding="utf-8"))
    if not KEYS <= set(site) <= KEYS | set(OPTIONAL):
        raise SiteError(f"site.json: missing {sorted(KEYS - set(site))}, "
                        f"unknown {sorted(set(site) - KEYS - set(OPTIONAL))}")
    if site.get("former_root") not in {None, *site["docs"]["modules"]}:
        raise SiteError(f"site.json: former_root {site['former_root']!r} is not a module")
    return {**OPTIONAL, **site}


def docc():
    if shutil.which("docc"):
        return ["docc"]
    beside = Path(shutil.which("swift") or "/").resolve().parent / "docc"
    return [str(beside)] if beside.is_file() else ["xcrun", "docc"]


def build(package, design, target):
    site = load(design)
    repository = site["repository"]
    base = f"/{repository}/"
    release = newest_release(package, site["prereleases"])
    sha = run("git", "rev-parse", f"{release or 'HEAD'}^{{commit}}", cwd=package).strip()
    source = package / ".build/docs-site" / repository
    checkout(package, sha, source)

    # The examples of the landing page are built against the documented revision.
    inner = source / design.relative_to(package)
    shutil.copytree(design, inner, dirs_exist_ok=True, ignore=shutil.ignore_patterns(".build"))
    outputs = {name: run(*command, cwd=source) for name, command in site["outputs"].items()}
    run(*site["docs"]["command"], cwd=source)

    modes = palette(site["family"])
    url = f"{OWNER}/{repository}"
    text = {key: html.escape(site[key]) for key in ("name", "title", "description")}
    version = release or "unreleased"
    notice = ("This package has no release yet." if not release else
              f"{release} is a prerelease and may still change." if "-" in release else "")
    values = {
        **text, "repo_url": url, "repository": repository, "base": base, "site_url": f"{PLATFORM}{repository}/",
        "platform_url": PLATFORM, "sha": sha, "sha_short": sha[:7], "version": version,
        "version_link": f'<a href="{url}/releases/tag/{release}">{release}</a>' if release else "Unreleased",
        "banner": notice and '<div class="preview-banner" role="note"><div class="wrap"><strong>Preview.</strong> '
                             f"{notice}</div></div>",
    }

    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True)
    header = render((TEMPLATE / "docc-header.html").read_text(encoding="utf-8"),
                    {**values, "bar": palette(site["family"])[0]["accent-strong"]}, {}, design)
    theme = json.dumps(docc_theme(modes), indent=2)
    for module in site["docs"]["modules"]:
        archive = source / site["docs"]["archives"] / f"{module}.doccarchive"
        run(*docc(), "process-archive", "transform-for-static-hosting", str(archive),
            "--hosting-base-path", f"{repository}/{module}", "--output-path", str(target / module), cwd=source)
        (target / module / "theme-settings.json").write_text(theme, encoding="utf-8")
        for page in (target / module).rglob("index.html"):
            content, count = re.subn(
                r"<body[^>]*>", lambda match: f'{match[0]}<template id="custom-header">{header}</template>',
                page.read_text(encoding="utf-8"), count=1)
            if count != 1:
                raise SiteError(f"{page} has no body")
            page.write_text(content, encoding="utf-8")

    (target / "site.css").write_text(color_css(modes) + (TEMPLATE / "site.css").read_text(encoding="utf-8"), encoding="utf-8")
    shutil.copy(TEMPLATE / "site.js", target / "site.js")
    shutil.copy(design / "card.png", target / "card.png")
    (target / "favicon.svg").write_text(icon(site["mark"], modes), encoding="utf-8")
    main = render((design / "main.html").read_text(encoding="utf-8"), values, outputs, design)
    (target / "index.html").write_text(frame(site, main, values), encoding="utf-8")
    check(target, site["docs"]["modules"], base)
    if site["former_root"]:
        redirects(target, site["former_root"])
    print(f"{target}: {repository} {version}, {sum(1 for _ in target.rglob('index.html'))} pages")
    return repository


def serve(target, repository):
    with tempfile.TemporaryDirectory() as folder:
        os.symlink(target, os.path.join(folder, repository))
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=folder)
        with http.server.ThreadingHTTPServer(("127.0.0.1", 8000), handler) as server:
            print(f"http://localhost:8000/{repository}/")
            server.serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("package", type=Path)
    parser.add_argument("--design", default="Documentation/Site", help="folder with site.json, main.html and card.png")
    parser.add_argument("--serve", action="store_true", help="serve the website on localhost after the build")
    options = parser.parse_args()
    root = options.package.resolve()
    output = root / ".build/site"
    try:
        name = build(root, root / options.design, output)
    except SiteError as error:
        sys.exit(str(error))
    if options.serve:
        serve(output, name)
