# Contributing

## Set up a development environment

Use Python 3.10 or newer from the repository root:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

The runtime `defusedxml` dependency is installed automatically. The `dev` extra
adds tests, coverage, linting, packaging, security-audit, and property-fuzz
tools. Do not install development tools globally.

## Run the quality gates

Run these before opening a pull request:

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

Coverage includes branches and must remain at or above 90%. `_libwim.py` is
omitted from the portable line-coverage calculation because its C boundary is
exercised by native libwim jobs on Linux. It remains subject to linting, Bandit,
platform-independent unit tests, and native integration tests. Do not broaden
coverage exclusions to hide untested code.

## Tests and fixtures

Use `pytest` for new tests. Add a focused regression test with every bug or
security fix. Tests must not depend on order or on a developer's system libwim;
native-only compression tests should skip clearly when the library is absent.

The archives in `tests/fixtures/` are small synthetic fixtures. Update
`tests/fixtures/README.md` with generation details and SHA-256 values when a
fixture changes. Never commit archives derived from licensed, personal, or
confidential Windows installations.

## Native libwim testing

Most changes can use the pure-Python fallback. To build the checksum-pinned
native library locally:

```bash
./scripts/build_libwim.sh
export PYWIMPARSER_WIMLIB_PREFIX="$(pwd)/.vendor/wimlib"
python -m pytest -q
```

The helper disables `ntfs-3g`. When overriding the version, also provide the
checksum published by upstream:

```bash
WIMLIB_VERSION=x.y.z WIMLIB_SHA256=<sha256> ./scripts/build_libwim.sh
```

Changes to `_libwim.py` must be checked against the matching upstream C headers
and exercised with the native backend. Do not commit `.vendor/`.

## Fuzzing

The portable deterministic runner works on every supported development
platform:

```bash
python -m fuzz.run_smoke --iterations 25000
```

On Linux with Python 3.11 or newer, run the coverage-guided Atheris target:

```bash
python -m pip install -e ".[fuzz]"
python -m fuzz.fuzz_parser --seed-corpus tests/fixtures -atheris_runs=20000 -max_len=8192
```

See `fuzz/README.md` before preserving a crash input or changing the corpus.

## Pull-request checklist

- Add or update tests for behavior changes.
- Keep public API, error behavior, and user documentation accurate.
- Run lint, coverage, security, fuzz-smoke, and package checks.
- Update fixture, security, or third-party notices when applicable.
- Exclude generated output and unrelated local changes.

## Release process

Releases use Semantic Versioning and tags in the form `vMAJOR.MINOR.PATCH`.

1. Update `project.version` in `pyproject.toml` and add dated release notes to
   `CHANGELOG.md`.
2. Run the complete quality and package gates and merge the release-preparation
   pull request only after CI passes.
3. Create an annotated tag matching the package version and push that tag.
4. Confirm the Publish workflow validates and uploads the exact wheel and sdist
   through PyPI trusted publishing.
5. Create the GitHub release from the same tag and attach the published
   artifacts.

Never reuse or move a published release tag. If publication fails before PyPI
accepts artifacts, fix the workflow on a new commit and create a new patch
version rather than rewriting a release that users may already have observed.
