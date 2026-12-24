# Shared checks for the Swift packages

Tools and workflows that the Swift packages in this account use together. So far there is one: the release graph.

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
python3 release-graph/release_graph.py plan Swift-Styles=0.2.0   # which releases would shut it out?
python3 release-graph/release_graph.py order                     # release order, dependencies first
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
