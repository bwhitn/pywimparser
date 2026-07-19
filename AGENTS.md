# Repository guidance for coding agents

This file applies to the entire repository.

## Project map

- `src/pywimparser/parser.py`: pure-Python WIM metadata and extraction path.
- `src/pywimparser/_libwim.py`: `ctypes` bindings to the optional native libwim API.
- `src/pywimparser/models.py`: immutable public result models.
- `src/pywimparser/cli.py`: `pywimparser` command-line interface.
- `tests/`: unit, integration, security-regression, and property-fuzz tests.
- `fuzz/`: portable mutation runner and the Linux Atheris target.
- `scripts/build_libwim.sh`: checksum-verified optional libwim build.

## Environment and commands

Use Python 3.10 or newer and an isolated environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

Before handing off a change, run all applicable gates from the repository root:

```bash
ruff check .
ruff format --check .
python -m coverage run -m pytest -q
python -m coverage report
python -m bandit -c pyproject.toml -r src
python -m pip_audit
python -m fuzz.run_smoke --iterations 10000
python -m build
python -m twine check dist/*
```

`coverage report` enforces the configured 90% branch-aware threshold. The native
binding module is excluded from that local threshold because it is exercised by
the dedicated libwim CI matrix. Do not broaden coverage exclusions to make a
failing gate pass.

## Implementation expectations

- Preserve the public API exported from `pywimparser.__init__` unless a breaking
  change is explicitly requested and documented.
- Keep Python 3.10 compatibility; Ruff's target version is authoritative.
- Keep the pure-Python fallback free of subprocess or shell dependencies.
- Convert corrupt or unsupported archive data into the package exception
  hierarchy. Do not expose incidental `IndexError`, `OverflowError`, or similar
  implementation failures for malformed input.
- Do not silently ignore native extraction failures. Read-only native operations
  may fall back only when the failure is logged at debug level.
- Avoid loading additional copies of large resources or caching all extracted
  payloads in memory.

## Security invariants

Treat every WIM field, XML node, archive path, and size as attacker-controlled.

- Route archive paths through `normalize_archive_path()` and output paths through
  `safe_output_path()` before filesystem writes.
- Reject traversal components, drive or alternate-stream paths, Windows device
  names, control characters, NULs, and existing symlink hops. Add regression
  tests for any extraction-path change.
- Parse embedded XML only with `defusedxml`; do not restore stdlib ElementTree
  parsing for archive-controlled XML.
- Keep downloaded native sources pinned by SHA-256. A version override must
  require its matching `WIMLIB_SHA256`.
- Pin third-party GitHub Actions to full commit SHAs and retain a version comment
  so Dependabot can safely propose updates.
- SHA-1 fields are WIM-format integrity identifiers, not proof of authenticity.
- Do not weaken Bandit or dependency-audit findings with blanket skips. A narrow
  suppression needs an adjacent explanation.

## Tests, fuzzing, and fixtures

- Add a regression test before or with each bug fix.
- Keep tests deterministic and independent of a system libwim unless explicitly
  marked/skipped as native-only.
- Run `python -m fuzz.run_smoke` for parser-boundary changes. On Linux, install
  `.[fuzz]` and run the Atheris target documented in `fuzz/README.md`.
- The tracked WIM fixtures are intentionally small. Document provenance and
  checksums when adding or replacing one; never add confidential archive data.

## Documentation and packaging

Update `README.md` for user-visible behavior, `CHANGELOG.md` for every release,
`CONTRIBUTING.md` for development workflow changes, `SECURITY.md` for security
assumptions, `AUDIT.md` for a new formal audit, and `THIRD_PARTY_NOTICES.md` for
native dependency or licensing changes. Validate distributable artifacts when
changing packaging or public metadata:

```bash
python -m build
python -m twine check dist/*
```

Do not commit `.venv/`, `.vendor/`, `dist/`, coverage output, fuzz artifacts, or
other generated files.

## Native libwim testing

Most work does not require libwim. The pure-Python fallback supports the
uncompressed fixture and CI tests the native path on Linux x64 and arm64.

To build the pinned native library locally:

```bash
./scripts/build_libwim.sh
export PYWIMPARSER_WIMLIB_PREFIX="$(pwd)/.vendor/wimlib"
python -m pytest -q
```

The build intentionally disables `ntfs-3g` and verifies the release SHA-256.
When overriding `WIMLIB_VERSION`, also supply the upstream-published
`WIMLIB_SHA256`.

## Fuzzing

The portable deterministic mutation runner works anywhere the package works:

```bash
python -m fuzz.run_smoke --iterations 50000
```

Linux contributors using Python 3.11 or newer can install `.[fuzz]` and use the
coverage-guided Atheris target. See `fuzz/README.md` for commands and corpus
guidance.

## Reporting security issues

Do not open a public issue for a suspected vulnerability. Follow the private
reporting process in `SECURITY.md`.
