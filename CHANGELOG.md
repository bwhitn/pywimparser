# Changelog

All notable changes to this project are documented here. The project follows
Semantic Versioning. While the major version is zero, minor releases may include
intentional compatibility changes and patch releases remain backward-compatible.

## [0.2.0] - 2026-07-19

### Security

- Validate archive paths before pure-Python extraction, rejecting traversal,
  drive-qualified and alternate-stream paths, Windows device names, control
  characters, NULs, and existing symlink hops.
- Parse archive-controlled XML with `defusedxml` and reject DTD input.
- Verify WIM resource hashes before writing extracted payloads.
- Pin the optional libwim source archive by its upstream SHA-256 and require a
  checksum when overriding its version.
- Stop silently retrying native extraction failures after a destination may have
  been partially populated.

### Added

- Comprehensive unit, integration, security-regression, and Hypothesis tests.
- Portable mutation fuzzing and a coverage-guided Atheris target.
- Ruff, branch-coverage, Bandit, `pip-audit`, packaging, native libwim, and fuzz
  gates in CI.
- Contributor, agent, security, audit, fixture, and fuzzing documentation.
- Dependabot monitoring for Python and GitHub Actions dependencies.

### Changed

- `WimParser.extract([])` now raises `InvalidWimError`; callers requesting a full
  image must use `extract_all()` explicitly.
- Pure-Python extraction processes one payload at a time instead of caching all
  extracted resources.
- Malformed headers, lookup entries, XML text, directory trees, and FILETIME
  values now produce bounded package-level outcomes.
- Packaging now publishes SPDX license metadata and declares `defusedxml` as a
  runtime dependency.

## [0.1.0] - 2026-02-12

- Initial public release.

[0.2.0]: https://github.com/bwhitn/pywimparser/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/bwhitn/pywimparser/releases/tag/v0.1.0
