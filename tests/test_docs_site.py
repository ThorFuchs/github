import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).parents[1] / "docs-site"))
import docs_site

DOCC = """#!/bin/sh
# docc process-archive transform-for-static-hosting ARCHIVE --hosting-base-path BASE --output-path TARGET
mkdir -p "$7/documentation/tool"
echo '<html><body data-color-scheme="auto"><p>Reference</p></body></html>' > "$7/documentation/tool/index.html"
"""


def contrast(first, second):
    a, b = (sum(w * c for w, c in zip((.2126, .7152, .0722), docs_site.linear(color))) for color in (first, second))
    return (max(a, b) + .05) / (min(a, b) + .05)


class Colors(unittest.TestCase):
    def test_every_family_is_readable(self):
        for family in json.loads((docs_site.TOOL / "colors.json").read_text()):
            for name, mode in zip(("light", "dark"), docs_site.palette(family)):
                for text, background in [
                    ("ink", "wash"), ("ink", "accent-soft"), ("ink", "code-bg"), ("ink", "surface"),
                    ("muted", "wash"), ("muted", "accent-soft"), ("muted", "surface"),
                    ("accent", "wash"), ("accent", "surface"), ("accent-strong", "wash"), ("accent", "accent-soft"),
                ]:
                    with self.subTest(family=family, mode=name, text=text, background=background):
                        self.assertGreaterEqual(contrast(mode[text], mode[background]), 4.5)
            self.assertGreaterEqual(contrast(docs_site.palette(family)[0]["accent-strong"], "#ffffff"), 4.5)

    def test_unknown_family(self):
        with self.assertRaisesRegex(docs_site.SiteError, "no family 'gold'"):
            docs_site.palette("gold")


class Render(unittest.TestCase):
    def render(self, text, outputs=None):
        return docs_site.render(text, {"version": "1.2.0"}, outputs or {}, Path())

    def test_code_is_escaped_and_can_be_copied(self):
        page = self.render('{{code|add|Package.swift|.package(\n  from: "{{version}}") // <T>}}')
        self.assertIn('.package(\n  from: &quot;1.2.0&quot;) // &lt;T&gt;</code>', page)
        self.assertIn('data-copy="add"', page)

    def test_output_has_no_copy_button(self):
        page = self.render("{{output|out|Output|run}}{{html|run}}", {"run": "<b>\n"})
        self.assertIn("&lt;b&gt;</code>", page)
        self.assertTrue(page.endswith("<b>\n"))
        self.assertNotIn("<button", page)

    def test_mistakes_are_named(self):
        for text in ("{{unknown}}", "{{output|a|b|missing}}", "{{html|missing}}", "{{code|a}}", "{{other|a|b|c}}"):
            with self.subTest(text), self.assertRaises(docs_site.SiteError):
                self.render(text)


class Build(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve() / "checkout"
        tools = Path(folder.name) / "bin"
        tools.mkdir()
        (tools / "docc").write_text(DOCC)
        (tools / "docc").chmod(0o755)
        patch = mock.patch.dict(os.environ, {
            "PATH": f"{tools}:{os.environ['PATH']}", "GIT_CONFIG_GLOBAL": "/dev/null",
            **{f"GIT_{who}_{what}": value for who in ("AUTHOR", "COMMITTER")
               for what, value in (("NAME", "Test"), ("EMAIL", "test@example.com"))}})
        patch.start()
        self.addCleanup(patch.stop)

        self.root.mkdir()
        self.git("init", "--quiet")
        self.commit("released")
        self.git("tag", "1.10.0")
        self.git("tag", "1.9.0")
        self.git("tag", "2.0.0-rc.1")
        self.commit("later")
        self.design = self.root / "Site"
        self.design.mkdir()
        (self.design / "card.png").write_bytes(b"png")
        (self.design / "site.json").write_text(json.dumps({
            "repository": "Swift-Tool", "name": "Tool", "title": "Tool & more", "description": "A tool.",
            "family": "json", "mark": "M8 8h16", "nav": [["#start", "Start"]],
            "docs": {"command": ["true"], "archives": "docs", "modules": ["Tool"]},
            "outputs": {"state": ["cat", "state.txt"]}}))
        self.write('<h1 id="start">Tool</h1><a href="Tool/documentation/tool/">Tool</a>{{output|o|State|state}}')

    def git(self, *command):
        subprocess.run(["git", *command], cwd=self.root, check=True, capture_output=True)

    def commit(self, state):
        (self.root / "state.txt").write_text(state)
        self.git("add", ".")
        self.git("commit", "--quiet", "--message", state)

    def write(self, main):
        (self.design / "main.html").write_text(main)

    def build(self):
        target = self.root / ".build/site"
        docs_site.build(self.root, self.design, target)
        return target

    def test_documents_the_newest_stable_release(self):
        target = self.build()
        page = (target / "index.html").read_text()
        self.assertIn("releases/tag/1.10.0", page)
        self.assertIn("released</code>", page)
        self.assertIn("<title>Tool &amp; more</title>", page)
        self.assertIn(f'<a href="{docs_site.PLATFORM}">← All packages</a>', page)
        self.assertNotIn("{{", page)
        self.assertNotIn("preview-banner", page)
        reference = (target / "Tool/documentation/tool/index.html").read_text()
        self.assertIn('<body data-color-scheme="auto"><template id="custom-header">', reference)
        self.assertIn('href="/Swift-Tool/"', reference)
        self.assertTrue((target / "Tool/theme-settings.json").is_file())

    def test_package_without_a_release(self):
        self.git("tag", "--delete", "1.10.0", "1.9.0")
        page = (self.build() / "index.html").read_text()
        self.assertIn("has no release yet", page)
        self.assertIn("later</code>", page)

    def settings(self, **values):
        settings = json.loads((self.design / "site.json").read_text())
        (self.design / "site.json").write_text(json.dumps({**settings, **values}))

    def test_prereleases_only_on_request(self):
        self.settings(prereleases=True)
        page = (self.build() / "index.html").read_text()
        self.assertIn("releases/tag/2.0.0-rc.1", page)
        self.assertIn("2.0.0-rc.1 is a prerelease", page)
        for tag, newest in [("2.0.0-beta.9", "2.0.0-rc.1"), ("2.0.0-rc.10", "2.0.0-rc.10"),
                            ("2.0.0-rc.9", "2.0.0-rc.10"), ("archive/2.1.0", "2.0.0-rc.10"), ("2.0.0", "2.0.0")]:
            self.git("tag", tag)
            with self.subTest(tag=tag):
                self.assertEqual(docs_site.newest_release(self.root, True), newest)

    def test_old_reference_links_lead_to_the_module(self):
        self.settings(former_root="Tool")
        target = self.build()
        old = target / "documentation/tool"
        link = "../../Tool/documentation/tool/"
        self.assertIn(f"url={link}", (old / "index.html").read_text())
        self.assertTrue((old / link / "index.html").is_file())
        self.settings(former_root="Other")
        with self.assertRaisesRegex(docs_site.SiteError, "'Other' is not a module"):
            self.build()

    def test_broken_links_are_named(self):
        self.write('<p id="a"></p><p id="a"></p><a href="#start">x</a><a href="missing.html">x</a>')
        with self.assertRaises(docs_site.SiteError) as failure:
            self.build()
        for text in ("id a is used twice", "no element for #start", "no file for missing.html", "reference of Tool"):
            self.assertIn(text, str(failure.exception))

    def test_failing_command_stops_the_build(self):
        settings = json.loads((self.design / "site.json").read_text())
        settings["outputs"]["state"] = ["cat", "missing.txt"]
        (self.design / "site.json").write_text(json.dumps(settings))
        with self.assertRaisesRegex(docs_site.SiteError, "cat missing.txt"):
            self.build()


if __name__ == "__main__":
    unittest.main()
