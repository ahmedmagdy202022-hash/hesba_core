"""CLIENT-TENANCY step 4: the customer server's blueprint (render.clients.yaml) and the single-client one (render.yaml).

PyYAML is not a project requirement, so the text checks always run and the parsed checks run when PyYAML is importable
(it is, locally); the two must agree on the properties that matter for safety.
"""

import re
from pathlib import Path

from django.test import SimpleTestCase

REPO = Path(__file__).resolve().parent.parent
CLIENTS = (REPO / "render.clients.yaml").read_text(encoding="utf-8")
SINGLE = (REPO / "render.yaml").read_text(encoding="utf-8")


def code_lines(text):
    """The file without comment-only lines (and without trailing comments), so a comment can't satisfy or break a check."""

    return "\n".join(re.sub(r"\s+#.*$", "", line) for line in text.splitlines() if not line.lstrip().startswith("#"))


def env_keys(text):
    return re.findall(r"^\s+- key: (\w+)", code_lines(text), flags=re.M)


class CustomerServerBlueprintTextTests(SimpleTestCase):
    def setUp(self):
        self.code = code_lines(CLIENTS)

    def test_one_starter_web_service_in_frankfurt(self):
        self.assertEqual(re.findall(r"^\s*- type: (\w+)", self.code, flags=re.M), ["web"])
        for line in ("name: hesba-clients-web", "runtime: python", "plan: starter", "region: frankfurt",
                     "buildCommand: ./build.sh", "healthCheckPath: /healthz/"):
            self.assertRegex(self.code, rf"(?m)^    {re.escape(line)}$")

    def test_migrations_run_in_the_pre_deploy_command_and_provision_missing_clients(self):
        self.assertIn("preDeployCommand: python manage.py migrate_tenants --provision-missing", self.code)

    def test_gunicorn_is_sync_without_threads(self):
        start = re.search(r"(?m)^    startCommand: (.+)$", self.code).group(1)
        self.assertTrue(start.startswith("gunicorn config.wsgi:application"))
        self.assertNotIn("--threads", start)
        self.assertNotIn("gthread", start)
        self.assertNotIn("--worker-class", start)  # the default worker class is sync

    def test_it_never_declares_a_database(self):
        self.assertNotRegex(self.code, r"(?m)^databases:")
        self.assertNotIn("type: pserv", self.code)
        self.assertNotIn("type: redis", self.code)
        self.assertIn("fromDatabase:\n          name: hesba-clients\n          property: connectionString", self.code)

    def test_tenancy_is_on_and_debug_is_off(self):
        self.assertRegex(self.code, r'- key: CLIENT_TENANCY\n\s+value: "True"')
        self.assertRegex(self.code, r'- key: DEBUG\n\s+value: "False"')
        self.assertRegex(self.code, r'- key: TRUST_PROXY_SSL_HEADER\n\s+value: "True"')

    def test_secrets_are_generated_or_filled_in_by_hand_never_written_here(self):
        self.assertRegex(self.code, r"- key: SECRET_KEY\n\s+generateValue: true")
        self.assertRegex(self.code, r"- key: NIGHTLY_TOKEN\n\s+generateValue: true")
        self.assertRegex(self.code, r"- key: CLIENT_TENANTS\n\s+sync: false")
        self.assertNotIn("TENANT_", self.code.replace("CLIENT_TENANTS", ""))  # per-client values are set by hand, by name

    def test_no_single_client_only_settings(self):
        for key in env_keys(CLIENTS):
            self.assertNotIn(key, ("DEMO_MODE", "DEMO_SANDBOXES", "ETA_CLIENT_SECRET", "PUBLIC_BASE_URL"))


class SingleClientBlueprintUnchangedTests(SimpleTestCase):
    """render.yaml (one client, free plan, Supabase) must keep working exactly as it does."""

    def test_it_is_still_the_single_free_client(self):
        code = code_lines(SINGLE)
        for line in ("name: hesba-client", "plan: free", "region: frankfurt", "buildCommand: ./build.sh"):
            self.assertRegex(code, rf"(?m)^    {re.escape(line)}$")
        self.assertNotIn("CLIENT_TENANCY", code)
        self.assertNotIn("preDeployCommand", code)
        self.assertNotIn("fromDatabase", code)
        self.assertNotIn("hesba-clients", code)
        self.assertIn("- key: DATABASE_URL", code)
        self.assertEqual(env_keys(SINGLE)[:4], ["PYTHON_VERSION", "DEBUG", "SECRET_KEY", "TRUST_PROXY_SSL_HEADER"])


class CustomerServerBlueprintParsedTests(SimpleTestCase):
    def setUp(self):
        try:
            import yaml
        except ImportError:  # pragma: no cover - the text tests above cover the same properties
            self.skipTest("PyYAML is not installed")
        self.yaml = yaml

    def test_parsed_blueprint_has_the_safety_properties(self):
        data = self.yaml.safe_load(CLIENTS)
        self.assertEqual(list(data), ["services"])  # no `databases:` key at all
        (service,) = data["services"]
        self.assertEqual(
            (service["type"], service["name"], service["plan"], service["region"], service["runtime"]),
            ("web", "hesba-clients-web", "starter", "frankfurt", "python"),
        )
        self.assertEqual(service["preDeployCommand"], "python manage.py migrate_tenants --provision-missing")
        self.assertEqual(service["healthCheckPath"], "/healthz/")
        env = {item["key"]: item for item in service["envVars"]}
        self.assertEqual(env["CLIENT_TENANCY"]["value"], "True")
        self.assertEqual(env["DEBUG"]["value"], "False")
        self.assertEqual(env["DATABASE_URL"], {"key": "DATABASE_URL", "fromDatabase": {"name": "hesba-clients", "property": "connectionString"}})
        self.assertTrue(env["SECRET_KEY"]["generateValue"])
        self.assertIs(env["CLIENT_TENANTS"]["sync"], False)
        self.assertEqual(sorted(env), sorted(env_keys(CLIENTS)))  # the text reader and the parser see the same keys

    def test_single_client_blueprint_parsed(self):
        data = self.yaml.safe_load(SINGLE)
        (service,) = data["services"]
        self.assertEqual((service["name"], service["plan"]), ("hesba-client", "free"))
        env = {item["key"] for item in service["envVars"]}
        self.assertFalse({"CLIENT_TENANCY", "CLIENT_TENANTS"} & env)
        self.assertNotIn("preDeployCommand", service)
        self.assertNotIn("databases", data)
