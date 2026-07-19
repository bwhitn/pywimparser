# Code audit report

Audit date: 2026-07-18  
Scope: Python parser, extraction paths, native `ctypes` boundary, CLI, packaging,
build helper, documentation, tests, and GitHub Actions.

## Outcome

The audit found and remediated unsafe archive-path handling, untrusted XML
parsing, an unverified native-source download, ambiguous native extraction
fallback, and several malformed-input/resource-use weaknesses. Automated lint,
test, coverage, security, fuzz, and package gates are now configured locally and
in CI.

## Remediated findings

### High: archive path traversal and unsafe Windows paths

The pure-Python extractor joined archive-controlled names directly to the
destination. Traversal components or Windows drive/device/alternate-stream paths
could escape or subvert the intended output location. Existing destination
symlinks could also redirect writes.

Remediation:

- Centralized validation in `src/pywimparser/_paths.py`.
- Rejected traversal, drive-qualified paths, alternate data streams, Windows
  device names, control characters, NULs, and ambiguous components.
- Resolved every pure-Python output below the destination and rejected existing
  symlink hops.
- Added direct and integration security-regression tests.

### Medium: archive-controlled XML used the standard parser

WIM XML metadata was parsed with `xml.etree.ElementTree`, which Python documents
as unsuitable for maliciously constructed XML.

Remediation:

- Added the runtime `defusedxml` dependency.
- Disabled DTD input and handled hardened-parser failures as invalid metadata.
- Added malformed XML and entity-declaration regression tests.

### Medium: native source download lacked integrity verification

The libwim helper downloaded and extracted a release archive without verifying
its contents. It also removed an environment-selected work directory recursively.

Remediation:

- Pinned the upstream-published SHA-256 for libwim 1.14.5.
- Required `WIMLIB_SHA256` with any version override.
- Required HTTPS, enabled curl failure handling/retries, and validated version
  syntax.
- Replaced the reusable destructive work directory with a uniquely generated
  temporary directory.

### Medium: native extraction failures were silently retried

After a native extraction error, the implementation silently attempted the
Python fallback. A native operation could have partially populated the
destination before fallback, obscuring both the error and resulting state.

Remediation:

- Native extraction failures now raise `ExtractionError` with the original
  exception chained.
- Read-only native parse/list fallbacks remain available but log at debug level.
- Empty `extract([])` calls now fail explicitly instead of expanding into an
  unintended full extraction.

### Low: resource integrity, memory use, and malformed-input handling

The fallback cached all unique extracted payloads, did not verify WIM resource
hashes, and allowed a few malformed values to surface incidental exceptions.

Remediation:

- Processed one output payload at a time and verified its format-level SHA-1
  identifier before writing.
- Added minimum header-size and lookup-entry completeness checks.
- Bounded directory recursion and made out-of-range FILETIME conversion safe.
- Improved UTF-8/UTF-16 metadata decoding and added unit/fuzz coverage.

### Process: missing quality and security gates

The project had a small `unittest` suite but no lint, coverage, dependency audit,
static security scan, fuzz target, contributor guide, security policy, or agent
instructions. The README also linked to a missing `NEXT_STEPS.md`.

Remediation:

- Added Ruff, pytest/Hypothesis, branch coverage, Bandit, `pip-audit`, Atheris,
  artifact validation, and Dependabot configuration.
- Added `AGENTS.md`, `CONTRIBUTING.md`, `SECURITY.md`, fuzzing documentation, and
  this audit record; corrected and expanded the README.
- Added a CI quality job, a bounded Linux Atheris job, least-privilege workflow
  permissions, immutable action pins, and full pytest execution across existing
  matrices.

## Verification evidence

The final local verification used Python 3.12.10:

- Ruff 0.15.22: lint and format checks passed.
- pytest 9.1.1: 87 passed, including native XPRESS, LZX, and LZMS extraction.
- coverage.py 7.15.2: 95% branch-aware coverage; configured minimum is 90%.
- Bandit 1.9.4: no issues across 1,835 scanned source lines.
- pip-audit 2.10.1: no known vulnerabilities in the isolated audit environment.
- Hypothesis: 500 deterministic arbitrary-byte parser examples passed.
- Portable mutation runner: 25,005 corpus/mutated inputs passed.
- Atheris 3.0.0: 20,000 coverage-guided inputs passed without a crash.
- `compileall`, workflow YAML parsing, shell syntax, and `git diff --check` passed.
- Wheel and sdist built successfully; `twine check` passed for both. SPDX license
  metadata, runtime dependency metadata, required documents, and the sdist fuzz
  target were inspected successfully.
- The checksum-pinned libwim 1.14.5 source built successfully without `ntfs-3g`;
  the resulting native backend passed the complete test and coverage run.

Existing Linux x64/arm64 native CI jobs independently build checksum-verified
libwim and execute the same native tests.

## Coverage boundary

The 90% local threshold omits `src/pywimparser/_libwim.py` and the three-line
`__main__.py` launcher. The binding remains linted and statically scanned; its
behavior is covered by mock-boundary tests, the successful local native run, and
the dedicated native CI matrix. Omitting it avoids conflating Python line
coverage with execution inside the external C library.

## Residual risks and operating guidance

- The pure-Python parser calls `Path.read_bytes()` and therefore holds the WIM in
  memory. Applications accepting uploads should enforce file-size, concurrency,
  and time limits before parsing.
- WIM SHA-1 identifiers detect content mismatch but do not authenticate an
  archive or publisher.
- The native path trusts the selected libwim binary and its C ABI. Use only a
  trusted build and continue the existing native matrix when changing bindings.
- Filesystem validation cannot eliminate a time-of-check/time-of-use race if an
  adversary can concurrently replace destination components. Use an isolated,
  access-controlled extraction directory for hostile inputs.
- Coverage-guided fuzzing currently targets Python parsing primitives. Native C
  fuzzing with sanitizer-instrumented libwim remains a separate upstream-level
  hardening opportunity.
