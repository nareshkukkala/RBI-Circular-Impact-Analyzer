
- source_spec: `_bmad-output/implementation-artifacts/spec-1-1-register-an-official-circular.md`
  summary: Validate configured custom Jira required-field mappings against a partner Jira project.
  evidence: Local preview now validates `RBI_JIRA_FIELD_MAPPING` and emits mapped custom fields; a real Jira test project is still required to confirm field types and permissions.
- source_spec: `_bmad-output/implementation-artifacts/spec-1-1-register-an-official-circular.md`
  summary: Validate the substantive HTML heuristic against representative RBI and NPCI pages.
  evidence: The parser now excludes navigation/boilerplate and labels navigation-only pages `Needs manual inspection`; representative live publisher pages are still required to calibrate the threshold.
- source_spec: none
  summary: Add CI, packaging, migrations, backup/restore, and production retention operations.
  evidence: This is independently shippable operational infrastructure; the current slice is limited to the runtime entrypoint, validated configuration, health checks, and telemetry foundations.
- source_spec: none
  summary: Add hosted identity, secrets management, object storage, and tenant-isolation infrastructure.
  evidence: These require deployment-provider and partner-data decisions that are not settled by the local MVP; they must be designed and verified as a separate production platform slice.
- source_spec: `_bmad-output/implementation-artifacts/spec-production-runtime-hardening.md`
  summary: Package and pin the supported WSGI server with CI/deployment artifacts.
  evidence: The runtime documents Gunicorn as an example but this slice intentionally excludes packaging and CI; a reproducible deployment manifest is still required.
- source_spec: `_bmad-output/implementation-artifacts/spec-production-runtime-hardening.md`
  summary: Add schema migrations, backup/restore drills, purge execution, and disaster-recovery controls.
  evidence: Readiness now rejects missing or incomplete SQLite state, but lifecycle and recovery operations were explicitly split from this runtime slice.
