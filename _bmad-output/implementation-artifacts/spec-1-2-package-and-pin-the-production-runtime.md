---
title: 'Package and pin the production runtime'
type: 'feature'
created: '2026-12-01'
status: 'done'
route: 'dispatch'
baseline_commit: '5e17214079feb88200d653f701e577a97ccf629d'
review_loop_iteration: 0
context:
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/_bmad-output/implementation-artifacts/epic-1-context-phase2.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The application has a tested production WSGI boundary, but a clean deployment has no package metadata, pinned runtime dependency, Python compatibility declaration, or repeatable installation instructions. Operators would have to reconstruct the production artifact from an otherwise working source tree.

**Approach:** Add a buildable Python package with an explicit supported Python range, pin Gunicorn as the production WSGI server, lock the runtime and build dependencies with hashes where applicable, and document the clean-install and WSGI configuration checks. Add focused tests for the packaging contract while preserving the existing local CLI and application behavior.

**Decisions:** Support CPython 3.10 through 3.13 (`>=3.10,<3.14`) and record the repository validation runtime as 3.10.11. Pin Gunicorn to 27.0.1, installable from its published universal wheel hash. Use `pyproject.toml`/setuptools packaging for the `circular_app` package. This story produces source/package metadata and validation commands; it does not provision AWS resources or publish an artifact registry release.

## Boundaries & Constraints

**Always:** Keep `circular_app.wsgi:app` as the production callable; keep the development `python3 -m circular_app` path on the standard-library server; install production dependencies from the lock file; fail installation or validation on an unsupported Python version or changed dependency hash; preserve the existing fail-closed configuration, authorization, telemetry redaction, and health behavior.

**Never:** Add cloud resources, change the platform provider contract, introduce a database migration, enable Jira writes, add application dependencies without pinning them, or expose the development `wsgiref` server as a production edge.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| CLEAN_INSTALL | Supported Python and the checked-in build/runtime lock files | Package installs without resolving unpinned production dependencies and exposes `circular_app.wsgi:app` | Installation fails if a lock hash or Python constraint is not satisfied |
| WSGI_CHECK | Installed package plus valid production environment variables | Gunicorn configuration check imports the WSGI callable without serving traffic | Invalid account/data configuration fails closed without printing credentials |
| LOCAL_DEVELOPMENT | Source checkout with no production installation | `python3 -m circular_app` remains the documented development entrypoint | No production-only dependency is required to exercise the existing unit suite |
| UNSUPPORTED_RUNTIME | Python below 3.10 or at least 3.14 | Package metadata rejects the environment before deployment | No best-effort install or silent downgrade is allowed |

</frozen-after-approval>

## Code Map

- `pyproject.toml` -- package identity, supported Python range, and exact Gunicorn runtime dependency.
- `requirements-prod.lock` -- hashed production dependency lock consumed by clean installation.
- `requirements-build.lock` and `runtime.txt` -- pinned package-build inputs and repository runtime marker.
- `README.md` -- operator-facing clean-install, package-build, and WSGI validation instructions.
- `circular_app/wsgi.py` -- existing production callable that the package must preserve.
- `tests/test_packaging.py` -- focused assertions for metadata, locks, runtime marker, and documented boundary.
- `tests/test_runtime.py` -- existing production configuration and WSGI fail-closed coverage.

## Tasks & Acceptance

**Execution:**
- [x] `pyproject.toml`, `requirements-prod.lock`, `requirements-build.lock`, `runtime.txt` -- define a buildable package and reproducible production/build inputs.
- [x] `README.md` -- document the clean installation, package build, and `gunicorn --check-config circular_app.wsgi:app` validation path.
- [x] `tests/test_packaging.py` -- verify exact metadata, Python bounds, dependency pins/hashes, runtime marker, and production callable documentation.
- [x] `tests/test_runtime.py` and the full suite -- confirm the new packaging contract does not change WSGI behavior or existing application behavior.

**Acceptance Criteria:**
- Given a supported Python environment, when the checked-in production lock is installed and the project is packaged, then the resulting runtime has exactly Gunicorn 27.0.1 and the production callable remains `circular_app.wsgi:app`.
- Given a changed or missing lock hash, when a hash-enforced install is attempted, then installation is rejected rather than silently accepting a different artifact.
- Given an unsupported Python version, when package metadata is evaluated, then the environment is rejected before the production artifact is considered valid.
- Given the existing local development command, when it is run from the source checkout, then the existing stdlib development behavior remains available and documented.

## Implementation Notes

- Added `pyproject.toml`, hash-enforced build/runtime locks, and the `runtime.txt` marker for CPython 3.10–3.13 with Gunicorn 27.0.1.
- Updated the production README path to install the locked inputs, build the package, and validate `circular_app.wsgi:app` without exposing the development server.
- Added packaging-contract tests and an isolated wheel test that inspects generated metadata and imports the installed WSGI callable with safe temporary configuration.
- Review patches tightened lock exactness, linked project dependencies to the production lock, added a CLI timeout, and made the setup command usable with any supported Python executable.

## Verification

**Commands:**
- `python3 -m unittest tests.test_packaging tests.test_runtime` -- expected: focused packaging and WSGI tests pass.
- `python3 -m unittest discover -s tests` -- expected: full suite passes.
- `python3 -m compileall -q circular_app tests` -- expected: no compilation errors.
- `git diff --check` -- expected: no whitespace errors.
- `python3 -m pip wheel --no-deps --no-build-isolation .` after build dependencies are installed from `requirements-build.lock` -- expected: a wheel is built from the package metadata.

**Results:** Focused packaging/runtime tests passed (13 tests); the complete suite passed (96 tests); an isolated wheel was built and its generated metadata plus installed `circular_app.wsgi:app` import passed; compilation and `git diff --check` passed. Network-dependent lock download verification and CI/release automation remain deferred to Story 1.4.

## Review Triage Log

| Verdict | Finding | Evidence / route |
|---|---|---|
| patch | The package and WSGI callable were only checked from the source checkout, not from a built wheel. | Added an isolated wheel-build/install test that inspects `Requires-Python`/`Requires-Dist`, checks `circular_app/wsgi.py` is packaged, and imports the installed callable with temporary valid configuration. |
| patch | The blind review separately reported that the wheel validation could still import the checkout rather than the artifact. | Carried finding; the test installs into a temporary target, runs from a temporary directory, and sets `PYTHONPATH` only to that target. |
| patch | The verification review separately reported that generated wheel metadata was not verified. | Carried finding; the same isolated test reads the wheel's `.dist-info/METADATA` and verifies the canonicalized Python bound and Gunicorn requirement. |
| patch | Lock tests could allow an extra dependency line while the expected entries still matched. | Lock tests now compare the complete non-option line set and bind production lock names to the exact project dependency list. |
| patch | The edge review separately reported that a valid extra lock dependency could pass the existing regex checks. | Carried finding; the complete-line equality assertion rejects any extra build or production requirement. |
| patch | The verification review separately reported that lock contents were not constrained to the intended dependency set. | Carried finding; the production lock names are now compared with every project dependency, and the full lock line set is asserted. |
| patch | The clean-install command required `python3.10` even though the package supports 3.11–3.13. | README now uses `python3 -m venv` and explicitly checks the active interpreter against the supported range. |
| patch | The packaging CLI subprocess had no timeout. | Added a 30-second timeout so a hung help process fails the test instead of blocking the suite. |
| patch | Source-text checks did not prove generated wheel metadata preserved the declared Python bounds or dependency. | The isolated wheel test now reads generated `.dist-info/METADATA` and asserts canonicalized `Requires-Python` and `Requires-Dist` values. |
| patch | A `--no-deps` package install could drift from the lock if project dependencies changed. | Metadata tests now parse `pyproject.toml` and require the production lock dependency names to equal the project dependency names. |
| defer | A unit test does not download a fresh package index artifact to independently prove every published hash remains available. | The lock itself is hash-enforced and the documented install command performs that check; live download verification belongs to Story 1.4 release verification and would make the unit suite network-dependent. |
| false | The spec tasks were still unchecked and no CI/release check was added at the first review snapshot. | Task checkboxes are finalized after review by this workflow; CI/release automation is explicitly a later Story 1.4 concern, not a package-boundary acceptance criterion. |
