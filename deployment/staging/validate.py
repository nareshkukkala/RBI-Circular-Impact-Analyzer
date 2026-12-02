"""Validate the staging boundary without contacting AWS or printing secrets."""

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

from circular_app.config import ConfigurationError, RuntimeConfig
from circular_app.secrets import ManagedSecretError, SecretContract
from circular_app.telemetry import request_id


ROOT = Path(__file__).resolve().parent
TEMPLATE = ROOT / "template.json"
SECRET_ARN = re.compile(r"^arn:aws:secretsmanager:(ap-south-1):([0-9]{12}):secret:([A-Za-z0-9/_+=.@-]+)$")
ACCOUNT_ID = re.compile(r"^[0-9]{12}$")


class StagingConfigurationError(ConfigurationError):
    """Safe preflight failure; the message contains names, never values."""

    def __init__(self, code, fields=()):
        self.code = code
        self.fields = tuple(fields)
        detail = f" ({', '.join(self.fields)})" if self.fields else ""
        super().__init__(f"{code}{detail}")


@dataclass(frozen=True)
class StagingEnvironment:
    data_dir: Path
    accounts_file: Path
    staging_account_id: str
    production_account_id: str
    staging_origin: str
    production_origin: str
    accounts_secret_arn: str
    database_secret_arn: str
    oidc_secret_arn: str


REQUIRED_ENVIRONMENT = (
    "RBI_ENVIRONMENT",
    "RBI_STAGING_ACCOUNT_ID",
    "RBI_PRODUCTION_ACCOUNT_ID",
    "RBI_STAGING_ORIGIN",
    "RBI_PRODUCTION_ORIGIN",
    "RBI_STAGING_ACCOUNTS_SECRET_ARN",
    "RBI_STAGING_DATABASE_SECRET_ARN",
    "RBI_STAGING_OIDC_SECRET_ARN",
    "RBI_SECRET_NAMESPACE",
    "RBI_SECRET_CONTRACT_VERSION",
    "RBI_SECRET_ROTATION_MODE",
    "RBI_STAGING_DEPLOY_APPROVAL",
)


def _required(env, names):
    missing = [name for name in names if not isinstance(env.get(name), str) or not env[name].strip()]
    if missing:
        raise StagingConfigurationError("STAGING_CONFIG_MISSING", missing)


def _origin(value, name):
    parsed = urlsplit(value)
    try:
        port = parsed.port
    except ValueError:
        raise StagingConfigurationError("STAGING_ORIGIN_INVALID", (name,))
    if (parsed.scheme.lower() != "https" or not parsed.hostname or parsed.username or parsed.password
            or parsed.query or parsed.fragment or parsed.path not in ("", "/")):
        raise StagingConfigurationError("STAGING_ORIGIN_INVALID", (name,))
    hostname = parsed.hostname.lower()
    if port and port != 443:
        hostname = f"{hostname}:{port}"
    return f"https://{hostname}"


def _secret(value, name, account_id, environment="staging"):
    match = SECRET_ARN.fullmatch(value)
    if (not match or match.group(1) != "ap-south-1" or match.group(2) != account_id
            or not re.search(rf"(?:^|[/_.-]){re.escape(environment)}(?:$|[/_.-])", match.group(3), re.IGNORECASE)):
        raise StagingConfigurationError("STAGING_SECRET_REFERENCE_INVALID", (name,))
    return value


def from_env(env=None):
    """Build a validated staging environment, failing before any resource work."""
    env = os.environ if env is None else env
    _required(env, REQUIRED_ENVIRONMENT)
    if env["RBI_ENVIRONMENT"] != "staging":
        raise StagingConfigurationError("STAGING_ENVIRONMENT_MISMATCH", ("RBI_ENVIRONMENT",))
    if env["RBI_STAGING_DEPLOY_APPROVAL"] != "approved":
        raise StagingConfigurationError("STAGING_APPROVAL_REQUIRED", ("RBI_STAGING_DEPLOY_APPROVAL",))
    try:
        SecretContract.from_env(env, required=True)
    except ManagedSecretError as exc:
        raise StagingConfigurationError("STAGING_SECRET_CONTRACT_INVALID") from exc

    staging_account = env["RBI_STAGING_ACCOUNT_ID"]
    production_account = env["RBI_PRODUCTION_ACCOUNT_ID"]
    if not ACCOUNT_ID.fullmatch(staging_account) or not ACCOUNT_ID.fullmatch(production_account):
        raise StagingConfigurationError("STAGING_ACCOUNT_INVALID", ("RBI_STAGING_ACCOUNT_ID", "RBI_PRODUCTION_ACCOUNT_ID"))
    if staging_account == production_account:
        raise StagingConfigurationError("STAGING_ACCOUNT_BOUNDARY_INVALID", ("RBI_STAGING_ACCOUNT_ID", "RBI_PRODUCTION_ACCOUNT_ID"))

    staging_origin = _origin(env["RBI_STAGING_ORIGIN"], "RBI_STAGING_ORIGIN")
    production_origin = _origin(env["RBI_PRODUCTION_ORIGIN"], "RBI_PRODUCTION_ORIGIN")
    if staging_origin == production_origin:
        raise StagingConfigurationError("STAGING_ORIGIN_BOUNDARY_INVALID", ("RBI_STAGING_ORIGIN", "RBI_PRODUCTION_ORIGIN"))

    # RuntimeConfig retains the repository's strict absolute-path and permission checks.
    # The live OIDC JSON is materialized by staging_entrypoint from the secret reference;
    # offline preflight must not invent issuer or audience values.
    try:
        runtime_env = dict(env, RBI_ENVIRONMENT="test", RBI_AUTH_MODE="local")
        runtime = RuntimeConfig.from_env(runtime_env)
    except ConfigurationError as exc:
        raise StagingConfigurationError("STAGING_RUNTIME_CONFIG_INVALID") from exc

    return StagingEnvironment(
        data_dir=runtime.data_dir,
        accounts_file=runtime.accounts_file,
        staging_account_id=staging_account,
        production_account_id=production_account,
        staging_origin=staging_origin,
        production_origin=production_origin,
        accounts_secret_arn=_secret(env["RBI_STAGING_ACCOUNTS_SECRET_ARN"], "RBI_STAGING_ACCOUNTS_SECRET_ARN", staging_account, "staging"),
        database_secret_arn=_secret(env["RBI_STAGING_DATABASE_SECRET_ARN"], "RBI_STAGING_DATABASE_SECRET_ARN", staging_account, "staging"),
        oidc_secret_arn=_secret(env["RBI_STAGING_OIDC_SECRET_ARN"], "RBI_STAGING_OIDC_SECRET_ARN", staging_account, "staging"),
    )


def _contains(value, needle):
    if isinstance(value, dict):
        return any(_contains(key, needle) or _contains(item, needle) for key, item in value.items())
    if isinstance(value, list):
        return any(_contains(item, needle) for item in value)
    return needle.lower() in str(value).lower()


def _validate_task_secret_bindings(container, expected, code):
    entries = container.get("Secrets", [])
    if not isinstance(entries, list) or len(entries) != len(expected):
        raise StagingConfigurationError(code)
    actual = [(entry.get("Name"), entry.get("ValueFrom")) for entry in entries]
    if actual != expected or len({name for name, _value_from in actual}) != len(actual):
        raise StagingConfigurationError(code)


def _validate_execution_secret_policy(resources):
    role = resources.get("EcsExecutionRole", {}).get("Properties", {})
    policies = role.get("Policies", [])
    if not isinstance(policies, list) or len(policies) != 1:
        raise StagingConfigurationError("STAGING_SECRET_POLICY_INVALID")
    document = policies[0].get("PolicyDocument", {})
    statements = document.get("Statement", [])
    if not isinstance(statements, list) or len(statements) != 2:
        raise StagingConfigurationError("STAGING_SECRET_POLICY_INVALID")
    expected_resources = [
        {"Ref": "StagingAccountsSecretArn"},
        {"Ref": "StagingDatabaseSecretArn"},
        {"Ref": "StagingOidcSecretArn"},
        {"Ref": "StagingJiraCredentialsArn"},
    ]
    secret_statement = next((statement for statement in statements if "secretsmanager:GetSecretValue" in statement.get("Action", [])), None)
    if (secret_statement is None or secret_statement.get("Effect") != "Allow"
            or secret_statement.get("Action") != ["secretsmanager:GetSecretValue"]
            or secret_statement.get("Resource") != expected_resources):
        raise StagingConfigurationError("STAGING_SECRET_POLICY_INVALID")
    kms_statement = next((statement for statement in statements if "kms:Decrypt" in statement.get("Action", [])), None)
    if (kms_statement is None or kms_statement.get("Effect") != "Allow"
            or kms_statement.get("Action") != ["kms:Decrypt"]
            or kms_statement.get("Resource") != {"Fn::GetAtt": ["StagingKey", "Arn"]}):
        raise StagingConfigurationError("STAGING_SECRET_POLICY_INVALID")


def validate_manifest(path=TEMPLATE):
    """Validate the reviewable manifest's isolation and secret-reference shape."""
    try:
        document = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise StagingConfigurationError("STAGING_MANIFEST_INVALID") from exc
    if not isinstance(document, dict) or document.get("Metadata", {}).get("Environment") != "staging" or document.get("Metadata", {}).get("Region") != "ap-south-1":
        raise StagingConfigurationError("STAGING_MANIFEST_BOUNDARY_INVALID")

    parameters = document.get("Parameters", {})
    if not isinstance(parameters, dict):
        raise StagingConfigurationError("STAGING_MANIFEST_PARAMETERS_INVALID")
    required = {
        "ArtifactImageUri", "StagingDeploymentApproval", "StagingEnvironmentMarker",
        "StagingAccountId", "ProductionAccountId", "StagingOrigin", "ProductionOrigin",
        "StagingAccountsSecretArn", "StagingDatabaseSecretArn", "StagingOidcSecretArn", "StagingJiraCredentialsArn",
        "StagingJiraSandboxAllowlist", "StagingJiraReference", "StagingJiraCredentialVersion", "CertificateArn",
        "StagingHostedZoneId", "WorkerCommand",
    }
    missing = sorted(required - parameters.keys())
    if missing:
        raise StagingConfigurationError("STAGING_MANIFEST_PARAMETERS_MISSING", tuple(missing))
    if parameters["WorkerCommand"].get("Default") != "python,-m,circular_app.worker":
        raise StagingConfigurationError("STAGING_WORKER_COMMAND_DEFAULT_INVALID")
    if any("Default" in parameters[name] for name in required - {"WorkerCommand"}):
        raise StagingConfigurationError("STAGING_MANIFEST_DEFAULTS_UNSAFE")
    secret_parameters = {"StagingAccountsSecretArn", "StagingDatabaseSecretArn", "StagingOidcSecretArn", "StagingJiraCredentialsArn"}
    if any(parameters[name].get("NoEcho") is not True for name in secret_parameters):
        raise StagingConfigurationError("STAGING_SECRET_PARAMETER_NOT_PRIVATE")
    if parameters["StagingDeploymentApproval"].get("AllowedValues") != ["approved"]:
        raise StagingConfigurationError("STAGING_APPROVAL_PARAMETER_INVALID")
    if parameters["StagingEnvironmentMarker"].get("AllowedValues") != ["staging"]:
        raise StagingConfigurationError("STAGING_ENVIRONMENT_PARAMETER_INVALID")

    resources = document.get("Resources", {})
    if not isinstance(resources, dict):
        raise StagingConfigurationError("STAGING_MANIFEST_RESOURCES_INVALID")
    expected_types = {
        "StagingVpc": "AWS::EC2::VPC",
        "StagingBucket": "AWS::S3::Bucket",
        "StagingQueue": "AWS::SQS::Queue",
        "StagingDeadLetterQueue": "AWS::SQS::Queue",
        "StagingDatabase": "AWS::RDS::DBInstance",
        "StagingUserPool": "AWS::Cognito::UserPool",
        "WebTaskDefinition": "AWS::ECS::TaskDefinition",
        "WorkerTaskDefinition": "AWS::ECS::TaskDefinition",
        "WebService": "AWS::ECS::Service",
        "WorkerService": "AWS::ECS::Service",
        "HttpsListener": "AWS::ElasticLoadBalancingV2::Listener",
        "HttpRedirectListener": "AWS::ElasticLoadBalancingV2::Listener",
        "ApplicationLoadBalancer": "AWS::ElasticLoadBalancingV2::LoadBalancer",
    }
    if any(resources.get(name, {}).get("Type") != resource_type for name, resource_type in expected_types.items()):
        raise StagingConfigurationError("STAGING_MANIFEST_RESOURCES_INCOMPLETE")
    try:
        _validate_execution_secret_policy(resources)
        if resources["StagingBucket"]["Properties"].get("VersioningConfiguration", {}).get("Status") != "Enabled":
            raise StagingConfigurationError("STAGING_BUCKET_NOT_VERSIONED")
        if resources["StagingDatabase"]["Properties"].get("PubliclyAccessible") is not False:
            raise StagingConfigurationError("STAGING_DATABASE_NOT_PRIVATE")
        if resources["StagingDatabase"]["Properties"].get("EngineVersion") != "16":
            raise StagingConfigurationError("STAGING_DATABASE_VERSION_INVALID")
        if resources["ApplicationLoadBalancer"]["Properties"].get("Scheme") != "internet-facing":
            raise StagingConfigurationError("STAGING_INGRESS_INVALID")
        for security_group in ("AlbSecurityGroup", "ServiceSecurityGroup", "DatabaseSecurityGroup", "EndpointSecurityGroup"):
            egress = resources[security_group]["Properties"].get("SecurityGroupEgress", [])
            if any(rule.get("CidrIp") == "0.0.0.0/0" for rule in egress):
                raise StagingConfigurationError("STAGING_EGRESS_OPEN", (security_group,))

        web = resources["WebTaskDefinition"]["Properties"]["ContainerDefinitions"][0]
        worker = resources["WorkerTaskDefinition"]["Properties"]["ContainerDefinitions"][0]
        if "circular_app.wsgi:app" not in web.get("Command", []) or "gunicorn" not in web.get("Command", []):
            raise StagingConfigurationError("STAGING_WEB_ENTRYPOINT_INVALID")
        if worker.get("Command") != {"Ref": "WorkerCommand"}:
            raise StagingConfigurationError("STAGING_WORKER_COMMAND_NOT_CONFIGURABLE")
        web_environment = {entry.get("Name"): entry.get("Value") for entry in web.get("Environment", [])}
        worker_environment = {entry.get("Name"): entry.get("Value") for entry in worker.get("Environment", [])}
        if web_environment.get("RBI_PROCESS_ROLE") != "web" or worker_environment.get("RBI_PROCESS_ROLE") != "worker":
            raise StagingConfigurationError("STAGING_PROCESS_BOUNDARY_INVALID")
        web_secrets = {entry.get("Name") for entry in web.get("Secrets", [])}
        worker_secrets = {entry.get("Name") for entry in worker.get("Secrets", [])}
        _validate_task_secret_bindings(web, [
            ("RBI_STAGING_ACCOUNTS_JSON", {"Ref": "StagingAccountsSecretArn"}),
            ("RBI_DATABASE_URL", {"Fn::Sub": "${StagingDatabaseSecretArn}:url::"}),
            ("RBI_STAGING_OIDC_SECRET_ARN", {"Ref": "StagingOidcSecretArn"}),
            ("RBI_JIRA_CREDENTIALS_JSON", {"Ref": "StagingJiraCredentialsArn"}),
        ], "STAGING_WEB_SECRET_BINDINGS_INVALID")
        _validate_task_secret_bindings(worker, [
            ("RBI_DATABASE_URL", {"Fn::Sub": "${StagingDatabaseSecretArn}:url::"}),
        ], "STAGING_WORKER_SECRET_BINDINGS_INVALID")
        for task_environment in (web_environment, worker_environment):
            if (task_environment.get("RBI_SECRET_NAMESPACE") != "staging"
                    or task_environment.get("RBI_SECRET_CONTRACT_VERSION") != "1"
                    or task_environment.get("RBI_SECRET_ROTATION_MODE") != "force-new-deployment"):
                raise StagingConfigurationError("STAGING_SECRET_CONTRACT_INVALID")
        if web_environment.get("RBI_AUTH_MODE") != "oidc" or "RBI_STAGING_ACCOUNTS_JSON" not in web_secrets or "RBI_STAGING_OIDC_SECRET_ARN" not in web_secrets:
            raise StagingConfigurationError("STAGING_HOSTED_IDENTITY_INVALID")
        if (web_environment.get("RBI_OIDC_ISSUER") != {"Fn::Sub": "https://cognito-idp.${AWS::Region}.amazonaws.com/${StagingUserPool}"}
                or web_environment.get("RBI_OIDC_AUDIENCE") != {"Ref": "StagingUserPoolClient"}):
            raise StagingConfigurationError("STAGING_HOSTED_IDENTITY_BOUNDARY_INVALID")
        if "RBI_AUTH_MODE" in worker_environment or "RBI_STAGING_OIDC_SECRET_ARN" in worker_secrets:
            raise StagingConfigurationError("STAGING_WORKER_IDENTITY_SCOPE_INVALID")
        if "RBI_STAGING_ACCOUNTS_JSON" in worker_secrets or "RBI_STAGING_OIDC_SECRET_ARN" in worker_secrets:
            raise StagingConfigurationError("STAGING_UNUSED_SECRET_INJECTION")
        if "RBI_STAGING_DATABASE_SECRET_ARN" in web_secrets or "RBI_STAGING_DATABASE_SECRET_ARN" in worker_secrets:
            raise StagingConfigurationError("STAGING_UNUSED_SECRET_INJECTION")
        for task in (web, worker):
            jira_values = [entry.get("Value") for entry in task.get("Environment", []) if entry.get("Name") == "RBI_JIRA_ENABLED"]
            if jira_values and jira_values != ["0"]:
                raise StagingConfigurationError("STAGING_LIVE_JIRA_ENABLED")
    except (KeyError, TypeError, IndexError) as exc:
        raise StagingConfigurationError("STAGING_MANIFEST_SHAPE_INVALID") from exc
    if _contains(document, "JiraSecret"):
        raise StagingConfigurationError("STAGING_LIVE_JIRA_ENABLED")
    serialized = json.dumps(document, sort_keys=True)
    if '"Name": "RBI_JIRA_ENABLED", "Value": "1"' in serialized or '"SecretString":' in serialized or "password123" in serialized or "fixture-secret" in serialized:
        raise StagingConfigurationError("STAGING_SECRET_VALUE_IN_MANIFEST")
    return document


def main():
    correlation = request_id(None)
    try:
        validate_manifest()
        from_env()
    except StagingConfigurationError as exc:
        print(f"STAGING_PREFLIGHT_FAILED code={exc.code} correlation_id={correlation}", file=sys.stderr)
        return 2
    print(f"STAGING_PREFLIGHT_OK correlation_id={correlation}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
