# Security policy

## Supported versions

Security fixes are made on the current default branch and included in the next
release. Users should run the newest released version available.

## Reporting a vulnerability

Please report suspected vulnerabilities privately through
[GitHub Security Advisories](https://github.com/bwhitn/pywimparser/security/advisories/new).
Do not open a public issue until a fix or coordinated disclosure is available.

Include the affected version or commit, platform, backend (`python` or
`libwim-c`), reproduction steps, impact, and a minimal non-confidential WIM or
fuzz input when possible. Reports about libwim itself may also need coordinated
disclosure to the upstream project.

## Threat model and guarantees

WIM files and their embedded XML are treated as untrusted input. The
pure-Python extraction path rejects traversal, Windows device/alternate-stream
paths, control characters, NULs, and pre-existing symlink hops before writing.
It validates resource SHA-1 identifiers to detect accidental or malicious
content mismatch. Embedded XML is parsed with `defusedxml`.

These checks do not make a WIM trustworthy:

- WIM uses SHA-1 identifiers. They provide format-level integrity checks, not
  cryptographic authenticity or publisher identity.
- The pure-Python parser currently reads the archive into memory. Enforce input
  size and processing limits in applications that accept uploads from untrusted
  users.
- The native backend dynamically loads libwim. Only configure
  `PYWIMPARSER_LIBWIM` or `PYWIMPARSER_WIMLIB_PREFIX` with a trusted library.
- Native extraction relies on libwim's handling of WIM reparse points and other
  Windows metadata. Extract hostile archives in an isolated, least-privileged
  directory, especially when the destination can be modified concurrently.
- Parsing and extraction do not scan file payloads for malware.

## Security maintenance

CI runs Ruff, branch-aware tests and coverage, Bandit static analysis,
`pip-audit`, deterministic mutation fuzzing, Linux Atheris coverage-guided
fuzzing, native backend integration tests, and package validation. Dependabot
checks Python and GitHub Actions dependencies monthly.
