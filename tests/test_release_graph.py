import importlib.util
import io
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location("release_graph", Path(__file__).parents[1] / "release-graph/release_graph.py")
graph = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(graph)


def package(name, requirement):
    return f'.package(url: "https://github.com/ThorFuchs/{name}.git", {requirement}),\n'


class Requirements(unittest.TestCase):
    def one(self, requirement):
        return graph.requirements(package("Swift-JSON", requirement))["Swift-JSON"]

    def test_every_form(self):
        self.assertEqual(self.one('from: "0.3.1"')[2:], ((0, 3, 1), (1, 0, 0)))
        self.assertEqual(self.one('.upToNextMajor(from: "1.2.0")')[2:], ((1, 2, 0), (2, 0, 0)))
        self.assertEqual(self.one('.upToNextMinor(from: "0.3.1")')[2:], ((0, 3, 1), (0, 4, 0)))
        self.assertEqual(self.one('"1.12.0"..<"3.0.0"')[2:], ((1, 12, 0), (3, 0, 0)))
        self.assertEqual(self.one('exact: "2.0.0"')[0], "exact")
        self.assertEqual(self.one('revision: "abc"')[0], "revision")
        self.assertEqual(self.one('branch: "main"')[0], "branch")

    def test_comments_do_not_count_and_conditions_do(self):
        source = "// " + package("Swift-CSV", 'from: "1.0.0"') + "#if os(macOS)\n" + package("Swift-Fonts", 'from: "0.3.1"') + "#endif\n"
        self.assertEqual(list(graph.requirements(source)), ["Swift-Fonts"])

    def test_the_case_of_a_name_does_not_matter(self):
        self.assertEqual(list(graph.requirements(package("swift-json", 'from: "2.0.0"'))), ["Swift-JSON"])

    def test_an_unknown_form_is_not_a_pass(self):
        with self.assertRaises(graph.GraphError):
            graph.requirements(package("Swift-JSON", "someVariable") + "targets: []")

    def test_two_different_requirements_are_refused(self):
        with self.assertRaises(graph.GraphError):
            graph.requirements(package("Swift-JSON", 'from: "1.0.0"') + package("Swift-JSON", 'from: "2.0.0"'))


class Judgement(unittest.TestCase):
    def errors(self, requirement, newest="2.0.2"):
        return graph.judge("X", package("Swift-JSON", requirement), {"Swift-JSON": newest}, released=True)[0]

    def test_the_newest_release_has_to_fit(self):
        self.assertEqual(self.errors('"1.12.0"..<"3.0.0"'), [])
        self.assertEqual(len(self.errors('from: "1.12.0"')), 1)
        self.assertEqual(len(self.errors('from: "2.1.0"')), 1)

    def test_a_pin_is_an_error_even_if_it_fits(self):
        self.assertIn("pins", self.errors('exact: "2.0.2"')[0])
        self.assertIn("pins", self.errors('revision: "abc"')[0])

    def test_a_tag_may_start_with_v(self):
        self.assertEqual(self.errors('from: "2.0.0"', newest="v2.0.2"), [])

    def test_a_dependency_without_a_release(self):
        self.assertIn("no release", self.errors('from: "0.1.0"', newest=None)[0])

    def test_a_retired_package(self):
        data = {"packages": ["X"], "retired": {"Swift-DesignTokens": "Swift-Styles"}}
        lines = graph.judge_platform(data, {"X": "1.0.0", "Swift-DesignTokens": "0.3.0"},
                                     {"X": package("Swift-DesignTokens", 'from: "0.3.0"')})
        self.assertEqual(lines, ["X still depends on Swift-DesignTokens, replaced by Swift-Styles"])


class Order(unittest.TestCase):
    def test_dependencies_come_first(self):
        manifests = {"Swift-LSP": package("Swift-JSON", 'from: "2.0.0"'), "Swift-JSON": ""}
        self.assertEqual(graph.levels(manifests), [["Swift-JSON"], ["Swift-LSP"]])

    def test_a_cycle_is_an_error(self):
        with self.assertRaises(graph.GraphError):
            graph.levels({"Swift-LSP": package("Swift-JSON", 'from: "1.0.0"'),
                          "Swift-JSON": package("Swift-LSP", 'from: "1.0.0"')})


class Commands(unittest.TestCase):
    def test_a_plan_names_who_is_shut_out(self):
        data = {"packages": ["Swift-JSON", "Swift-LSP"], "retired": {}}
        found = {"Swift-JSON": "1.14.0", "Swift-LSP": "0.5.1"}, {"Swift-JSON": "", "Swift-LSP": package("Swift-JSON", 'from: "1.12.0"')}
        out = io.StringIO()
        with patch.object(graph, "load_packages", return_value=data), patch.object(graph, "read_platform", return_value=found), redirect_stdout(out):
            self.assertEqual(graph.main(["plan", "Swift-JSON=1.15.0"]), 0)
            self.assertEqual(graph.main(["plan", "Swift-JSON=2.0.0"]), 1)
        self.assertIn("Swift-LSP requires Swift-JSON", out.getvalue())

    def test_the_probe_enables_traits_and_leaves_out_apple_products(self):
        manifest = ('#if os(macOS)\n.library(name: "OnlyApple", targets: [])\n#endif\n'
                    'products: [.library(name: "JSON", targets: [])], traits: [.trait(name: "Extra")]')
        with TemporaryDirectory() as folder:
            graph.write_probe(folder, {"Swift-JSON": "v2.0.2"}, {"Swift-JSON": manifest})
            text = (Path(folder) / "Package.swift").read_text()
        self.assertIn('exact: "2.0.2", traits: ["Extra"]', text)
        self.assertIn('name: "JSON"', text)
        self.assertNotIn("OnlyApple", text)

    def test_the_package_list_is_consistent(self):
        data = graph.load_packages()
        self.assertEqual(data["packages"], sorted(data["packages"]))


if __name__ == "__main__":
    unittest.main()
