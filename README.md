# Shared checks for the Swift packages

Tools and workflows that the Swift packages in this account use together: the [release graph](#release-graph) and the [documentation websites](#documentation-websites).

## Release graph

**An app can use the newest releases of all packages at the same time.** So every newest release has to accept the newest release of each platform package it depends on.

### Rules for a release

1. **Accept versions up to the next major one.** Use `from: "0.3.1"`, also below 1.0. SwiftPM reads it as "below 1.0.0". `.upToNextMinor` shuts out the next release.
2. **No pins in a tagged package.** No `exact:`, `revision:` or `branch:` for a platform package.
3. **The lower bound is tested.** It is the oldest version the package was really built and tested with.
4. **A minor version below 1.0 may break source.** So the provider builds and tests the packages that depend on it before such a release.
5. **After a new major version, dependents follow at once.** If both versions work, they accept both, such as `"1.12.0"..<"3.0.0"`, and test with both.
6. **Evidence doesn't pin.** If evidence belongs to one version, the package names that version and uses it in CI. The manifest stays open.
7. **CI also builds with the newest versions**, because a committed `Package.resolved` keeps old ones.

A published tag is never moved or deleted.

### Before a release

```sh
python3 release-graph/release_graph.py plan Swift-Style-Engine=3.0.0   # which releases would shut it out?
python3 release-graph/release_graph.py order                            # release order, dependencies first
```

If `plan` names a package, release that one with a wider range first.

### In a package

`.github/workflows/release-graph.yml`:

```yaml
name: Release graph
on:
  pull_request:
    paths: [Package.swift, VERSION, "**/RELEASE-NOTES-*.md", .github/workflows/release-graph.yml]
  workflow_dispatch:
permissions:
  contents: read
jobs:
  release-graph:
    uses: ThorFuchs/github/.github/workflows/release-graph.yml@main
```

It fails if the manifest pins a platform package or doesn't accept its newest release. Pull requests that change neither the manifest nor a release aren't checked, so a release elsewhere doesn't block them.

Locally: `python3 release-graph/release_graph.py check PATH_TO_PACKAGE`.

### Every day

[Platform](.github/workflows/platform.yml) compares the newest releases of all packages in [packages.json](release-graph/packages.json) and lets SwiftPM resolve them together, with every trait. A red run means that two newest releases don't fit together. The fix belongs in the package it names. A new package has to be added to the list.

The check proves that the versions resolve. It doesn't build them together, and it says nothing about behaviour or Apple platforms.

## Documentation websites

**One template for the website of a package.** It has a landing page, the DocC reference of every module and a link back to [all packages](https://thorfuchs.github.io/). The color comes from the family of the package in [colors.json](docs-site/colors.json). The website documents the newest stable release, or a beta if the package asks for it: guides, reference and program output are built from its tag.

### In a package

A folder, by default `Documentation/Site`, with three files:

- `site.json`: name, family, icon, navigation, how DocC is built and which programs run. Every key is required, except these two:
  - `"prereleases": true` documents the newest release even if it is a beta. The page then says so.
  - `"former_root": "Module"` keeps old links working if the reference of this module used to be at the root of the website.
- `main.html`: the content between header and footer.
- `card.png`: the preview image for links, 1200 × 630. `node docs-site/card.cjs BANNER.svg card.png` draws it from the light banner. It needs Playwright.

| In `main.html` | Becomes |
|---|---|
| `{{version}}`, `{{version_link}}`, `{{repo_url}}`, `{{sha}}`, `{{sha_short}}` | The documented release |
| <code>{{code&#124;id&#124;title&#124;text}}</code> | Code with a copy button |
| <code>{{file&#124;id&#124;title&#124;path}}</code> | A file of the folder, such as the example's source |
| <code>{{output&#124;id&#124;title&#124;name}}</code> | What the program `name` from `site.json` printed |
| <code>{{html&#124;name}}</code> | The same, inserted as HTML |

Never type program output by hand. The build stops if a program fails, a link or anchor is broken, or the landing page doesn't link the reference of a module. [Swift-SQLite](https://github.com/ThorFuchs/Swift-SQLite/tree/main/Documentation/Site) is a complete example, also for the workflow.

Locally, with a Swift toolchain: `python3 docs-site/docs_site.py PATH_TO_PACKAGE --serve`.

The action `ThorFuchs/github/docs-site` builds the website. On a pull request it keeps it as the artifact `site-preview`. Otherwise it prepares it for GitHub Pages, and a job of the package publishes it from `main`. The action needs the tags (`fetch-depth: 0`) and only read access.
