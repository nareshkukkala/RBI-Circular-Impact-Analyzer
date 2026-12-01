"""Validation tests for the Phase 2 production platform contract."""

from pathlib import Path
import unittest


CONTRACT = Path(__file__).parents[1] / "_bmad-output" / "implementation-artifacts" / "platform-contract-phase2.md"


class PlatformContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = CONTRACT.read_text(encoding="utf-8")

    def table(self, heading, next_heading):
        section = self.text.split(heading, 1)[1].split(next_heading, 1)[0]
        lines = [line for line in section.splitlines() if line.startswith("|")]
        rows = {}
        for line in lines[2:]:
            cells = [cell.strip() for cell in line.strip("|").split("|")]
            rows[cells[0]] = cells[1:]
        return rows

    def assert_table(self, heading, next_heading, expected):
        rows = self.table(heading, next_heading)
        self.assertEqual(set(rows), set(expected))
        for key, values in expected.items():
            with self.subTest(row=key):
                self.assertEqual(rows[key], values)

    def test_complete_contract_records_exact_platform_summary(self):
        self.assert_table(
            "## Contract summary",
            "The AWS service descriptions above",
            {
                "Hosting": ["AWS pilot infrastructure", "Platform Owner", "Review the deployed account, IaC target, and AWS region before staging sign-off"],
                "Region": ["`ap-south-1` (Mumbai) for pilot services and primary data", "Platform Owner", "Deployment manifest and provider console must show `ap-south-1`; any exception requires a contract revision"],
                "Web compute": ["Containerized application process on managed AWS compute; web and worker are separate services. Exact compute service remains an approved implementation decision.", "Platform Owner", "Staging deployment proves separate service definitions, configuration, scaling, and health checks"],
                "Database": ["Managed PostgreSQL, private-network only. An AWS managed PostgreSQL service is the implementation target, not an approved resource-selection decision.", "Data Owner", "Verify encrypted connection, private reachability, schema migration state, backup policy, and workspace authorization tests"],
                "Object storage": ["Private, versioned, encrypted S3-compatible object storage with a customer-managed key. An AWS-compatible object service is the implementation target, not an approved resource-selection decision.", "Data Owner", "Verify bucket policy, encryption, versioning, object-key workspace scoping, and denied cross-workspace access"],
                "Identity": ["Hosted OIDC-compatible identity; staging and production use separate tenants/configuration and credentials", "Security Owner", "Verify issuer, audience, expiry, revocation, MFA policy, and environment-specific client configuration before identity enablement"],
                "Secrets": ["Managed secrets service with one secret namespace and encryption key per environment. The AWS secrets service is an implementation target, not an approved resource-selection decision.", "Security Owner", "Scan source, image, logs, telemetry, and backups; prove workload identity can read only its environment's secrets"],
                "Queue": ["Managed durable queue with redelivery and dead-letter handling. An AWS managed queue is the implementation target, not an approved resource-selection decision.", "Processing Owner", "Inject a worker failure and verify durable retry, dead-letter routing, correlation, and no duplicate workflow state"],
                "Worker": ["Separate managed worker service consuming only its environment's queue. An AWS managed container worker is the implementation target, not an approved resource-selection decision.", "Processing Owner", "Verify worker can use owner-module commands, rechecks authorization, and cannot access another environment's queue or data"],
                "WSGI runtime": ["Pinned Gunicorn serving `circular_app.wsgi:app`; the development `wsgiref` server is local-only", "Runtime Owner", "CI imports the exact entry point and staging serves liveness/readiness through the production process"],
                "TLS ingress": ["Approved managed TLS ingress with a certificate-managed HTTPS endpoint; Gunicorn is private and never the edge. The AWS ingress service is an implementation target, not an approved resource-selection decision.", "Platform Owner", "Verify HTTPS certificate, redirect/policy, TLS minimum, security groups, and no public Gunicorn listener"],
                "Telemetry": ["Structured operational events and metrics only: safe IDs, stage, duration, outcome, retries, and correlation IDs", "Operations Owner", "Redaction test and log review prove no document text, PRD content, request body, password, token, or provider secret"],
            },
        )

    def test_complete_contract_records_all_environment_boundaries(self):
        self.assert_table(
            "## Environment and data boundaries",
            "No environment may read",
            {
                "Development": ["Local feature work", "Synthetic or developer-owned fixtures only; local credentials", "Loopback application and developer-controlled files; never a production edge", "Maintainer verifies no production credential is required"],
                "Test/CI": ["Automated validation", "Synthetic fixtures and ephemeral credentials", "Isolated CI job, disposable database/storage, no production network access", "Release Owner verifies job isolation and secret masking"],
                "Staging": ["Release candidate and recovery rehearsal", "Staging-only workspace, identity tenant, database, bucket, queue, secrets, and integrations", "Separate AWS account or equivalent hard boundary from production; HTTPS ingress only", "Operations Owner runs environment-boundary and probe checks"],
                "Production": ["Controlled pilot", "Pilot customer data only after release gates; production-only identity, database, bucket, queue, secrets, and integrations", "Separate AWS account from staging; private data services; approved TLS ingress", "Platform and Security Owners approve evidence before data admission"],
            },
        )

    def test_complete_contract_records_all_operational_gates(self):
        self.assert_table(
            "## Operational targets and release gates",
            "Production admission requires",
            {
                "Retention": ["Operational logs: 30 days maximum and content-free. Workspace evidence, generated drafts, approvals, exports, and audit records remain while active or referenced; an approved customer retention schedule is required before production data admission. Eligible items are evaluated daily and purge completion is recorded.", "Data Owner", "Retention configuration, daily evaluation report, purge audit, and customer data agreement", "Missing schedule or failed purge blocks production data admission; it does not block packaging or staging runtime work"],
                "RPO": ["24 hours maximum for the pilot transactional and object data set", "Data Owner", "Backup timestamp, selected restore point, integrity manifest, and measured restore drill", "A restore point older than 24 hours blocks pilot release"],
                "RTO": ["4 hours maximum from declared recovery start to verified service readiness", "Operations Owner", "Recovery timeline, readiness result, authorization check, audit check, and representative-flow result", "A drill exceeding 4 hours blocks pilot release"],
                "Tenant isolation": ["Zero cross-workspace reads or writes across HTTP, artifacts, exports, queue jobs, and worker access", "Security Owner", "Positive and negative authorization tests for two workspaces and two entities", "Any leakage or bypass blocks the affected release"],
                "Transport and storage encryption": ["HTTPS at ingress; encrypted database connections/storage; encrypted object storage and backups", "Platform Owner", "TLS scan, database/storage encryption settings, and backup inspection", "Missing encryption blocks staging and production"],
                "Telemetry safety": ["Zero customer document text, PRD text, request bodies, passwords, tokens, or provider secrets in standard telemetry", "Operations Owner", "Automated redaction tests plus sampled log review", "Any sensitive content blocks release and requires incident handling"],
                "Health validation": ["Liveness `200`; readiness `200` only when required schema/data service is available; dependency failure returns safe `503`", "Runtime Owner", "Probe output, failure-injection result, and bounded request-ID evidence", "Failed or unsafe probes block deployment"],
                "Rollback": ["Restore the previous known-good application/configuration pair without deleting workflow state", "Release Owner", "Staging rollback rehearsal, probe/auth/audit/representative-flow checks", "Failed rollback evidence blocks production promotion"],
            },
        )

    def test_provider_gaps_record_exact_blocking_scopes(self):
        rows = self.table("## Provider gaps and blockers", "These are explicit gaps")
        expected_blocks = {
            "Exact AWS service selections for managed compute, PostgreSQL, object storage, secrets, queue/worker, and TLS ingress are not separately approved by Story 1.1": "Resource provisioning only; does not block Story 1.2 packaging or provider-neutral contract validation",
            "Hosted OIDC provider and tenant/MFA policy are not named in the approved story decisions": "Hosted identity enablement and production admission; does not block Story 1.2 packaging or isolated runtime probes",
            "Exact managed PostgreSQL engine major version, instance tier, and backup retention are not fixed by this contract": "Database migration and recovery readiness; does not block the Gunicorn package or provider-neutral staging contract",
            "Customer-specific workspace evidence retention duration and provider data-use terms are not yet approved": "Production customer-data admission and purge gate; does not block synthetic staging validation",
        }
        self.assertEqual(set(rows), set(expected_blocks))
        for gap, blocks in expected_blocks.items():
            with self.subTest(gap=gap):
                self.assertEqual(rows[gap][3], blocks)

    def test_conflicts_record_each_authority_and_resolution(self):
        rows = self.table("## Conflict resolution and source authority", "Unresolved conflicts block")
        expected_authority = {
            "Architecture leaves provider and deployment details as assumptions; Story 1.1 requires a pilot contract": "Frozen Story 1.1 intent is authoritative for this contract; review this table whenever a planning artifact changes",
            "README documents local SQLite and WSGI development behavior; production requires managed services and an edge": "README's explicit development-versus-production boundary plus the WSGI import/probe verification",
            "A later provider proposal conflicts with this contract": "Platform Owner and Security/Compliance Owner approval; contract-diff review is required",
        }
        expected_resolution = {
            "Architecture leaves provider and deployment details as assumptions; Story 1.1 requires a pilot contract": "Use the frozen Story 1.1 decisions: AWS `ap-south-1`, managed PostgreSQL, encrypted S3-compatible object storage, hosted OIDC, managed queue/worker, pinned Gunicorn, and approved TLS ingress. The AWS service targets in this document are implementation targets, not permission to create resources.",
            "README documents local SQLite and WSGI development behavior; production requires managed services and an edge": "Keep local SQLite/wsgiref for development only. Production uses the services and ingress in this contract and `circular_app.wsgi:app`.",
            "A later provider proposal conflicts with this contract": "Do not deploy it. Record the proposal, capability/security/recovery impact, owner, and replacement decision in a new contract version before implementation.",
        }
        self.assertEqual(set(rows), set(expected_authority))
        for conflict in expected_authority:
            with self.subTest(conflict=conflict):
                self.assertEqual(rows[conflict][0], expected_resolution[conflict])
                self.assertEqual(rows[conflict][1], expected_authority[conflict])


if __name__ == "__main__":
    unittest.main()
