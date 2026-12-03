"""Tests for the reproducible package and production-runtime contract."""

from pathlib import Path
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile


ROOT = Path(__file__).parent.parent


class PackagingContractTests(unittest.TestCase):
    def read(self, name):
        return (ROOT / name).read_text(encoding="utf-8")

    def test_project_metadata_declares_exact_runtime_contract(self):
        metadata = self.read("pyproject.toml")
        self.assertIn('name = "rbi-circular-impact-analyzer"', metadata)
        self.assertIn('version = "0.1.0"', metadata)
        self.assertIn('requires-python = ">=3.10,<3.14"', metadata)
        dependency_block = re.search(r"dependencies\s*=\s*\[(.*?)\]", metadata, re.DOTALL)
        self.assertIsNotNone(dependency_block)
        self.assertEqual(
            re.findall(r'"([^"]+)"', dependency_block.group(1)),
            ["gunicorn==27.0.1", "psycopg==3.3.9", "psycopg-binary==3.3.9", "boto3==1.44.16", "botocore==1.44.16", "jmespath==1.1.0", "s3transfer==0.19.3", "python-dateutil==2.9.0.post0", "six==1.17.0", "urllib3==2.8.0", "typing-extensions==4.15.0"],
        )
        self.assertIn('requires = ["setuptools==84.1.0", "wheel==0.46.2", "packaging==26.4"]', metadata)

    def test_lock_files_are_exact_and_hash_enforced(self):
        production = self.read("requirements-prod.lock")
        self.assertIn("--only-binary=:all:", production)
        self.assertEqual(self.requirement_lines(production), [
            "gunicorn==27.0.1 --hash=sha256:378b26b9a38adcf4592f28828233c1716acc55e833ea06bf48719782efaa0d10",
            "psycopg==3.3.9 --hash=sha256:d2d7d04a1ce6dab4f5b27316bea3b52585cafa2f2d631e5b09dd69823f5c26f6",
            "psycopg-binary==3.3.9 --hash=sha256:b36b1f1488843301af90a25b135dd4373a9835c4df185e564f14e6565220c353 --hash=sha256:0953c1b94c73f97efce5b8fb1dad85cf5e4085b94902e439e27e6805ebc8be99 --hash=sha256:a99f0b9a19ed7a56bf5d6776456b8f15f5364db8853b0f5d184db394a45c391d --hash=sha256:180e4a99904d7a77f826fbb6dd16834bb3313675d8a6f055e39742fda00c33dc --hash=sha256:509affcdeeafd86077bdf037aa40e809989b935708e902613cd67f317c55fec6",
            "boto3==1.44.16 --hash=sha256:2cb7e76959733cdf5cc00feaf8de11c97d53e70a33bfdcb10f10ab46d9fa0a7b",
            "botocore==1.44.16 --hash=sha256:ce4214fde5f76d3a154284cd9476c31cbaf36d744215bfde31b2b0a5fbcce385",
            "jmespath==1.1.0 --hash=sha256:a5663118de4908c91729bea0acadca56526eb2698e83de10cd116ae0f4e97c64",
            "s3transfer==0.19.3 --hash=sha256:24eb7535804306355e31c952a90022bf5b2f9d760f9a11062c7493a217c08553",
            "python-dateutil==2.9.0.post0 --hash=sha256:a8b2bc7bffae282281c8140a97d3aa9c14da0b136dfe83f850eea9a5f7470427",
            "six==1.17.0 --hash=sha256:4721f391ed90541fddacab5acf947aa0d3dc7d27b2e1e8eda2be8970586c3274",
            "urllib3==2.8.0 --hash=sha256:0cf3cae568d36aa9576b28dfb35f11328f1cb974ca7647d9475ebb86c75ac6e3",
            "typing-extensions==4.15.0 --hash=sha256:f0fa19c6845758ab08074a0cfa8b7aecb71c999ca73d62883bc25cc018c4e548",
        ])
        metadata = self.read("pyproject.toml")
        project_dependencies = ["gunicorn==27.0.1", "psycopg==3.3.9", "psycopg-binary==3.3.9", "boto3==1.44.16", "botocore==1.44.16", "jmespath==1.1.0", "s3transfer==0.19.3", "python-dateutil==2.9.0.post0", "six==1.17.0", "urllib3==2.8.0", "typing-extensions==4.15.0"]
        self.assertEqual(
            [line.split("==", 1)[0] for line in self.requirement_lines(production)],
            [dependency.split("==", 1)[0] for dependency in project_dependencies],
        )

        build = self.read("requirements-build.lock")
        self.assertIn("--only-binary=:all:", build)
        self.assertEqual(self.requirement_lines(build), [
            "setuptools==84.1.0 --hash=sha256:5231689c6ac8156cd155cfb98c3fd6fb252c3e7e9bd3d78b64d3c55f132624c9",
            "wheel==0.46.2 --hash=sha256:33ae60725d69eaa249bc1982e739943c23b34b58d51f1cb6253453773aca6e65",
            "packaging==26.4 --hash=sha256:81383611a09c1bc0b08b76e0fd5829d7c6824c65b27a6aee339da133f4233ea2",
        ])

    def requirement_lines(self, lock):
        return [
            line.strip()
            for line in lock.splitlines()
            if line.strip() and not line.lstrip().startswith(("#", "--"))
        ]

    def test_repository_runtime_marker_and_operator_commands_are_documented(self):
        self.assertEqual(self.read("runtime.txt"), "3.10.11\n")
        readme = self.read("README.md")
        self.assertIn("CPython 3.10 through 3.13", readme)
        self.assertIn("python -m pip install --require-hashes -r requirements-build.lock", readme)
        self.assertIn("python -m pip install --require-hashes -r requirements-prod.lock", readme)
        self.assertIn("python -m pip wheel --no-deps --no-build-isolation .", readme)
        self.assertIn("gunicorn --check-config circular_app.wsgi:app", readme)
        self.assertIn("python3 -m circular_app", readme)

    def test_development_entrypoint_still_exposes_help_without_production_setup(self):
        result = subprocess.run(
            [sys.executable, "-m", "circular_app", "--help"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Run the local Circular Impact Analyzer workspace.", result.stdout)

    def test_package_metadata_rejects_python_outside_supported_bounds(self):
        metadata = self.read("pyproject.toml")
        requires_python = re.search(r'^requires-python\s*=\s*"([^"]+)"$', metadata, re.MULTILINE)
        self.assertIsNotNone(requires_python)
        self.assertEqual(requires_python.group(1), ">=3.10,<3.14")
        self.assertRegex(requires_python.group(1), r"^>=3\.10,<3\.14$")

    def test_built_wheel_contains_runtime_metadata_and_importable_wsgi(self):
        with tempfile.TemporaryDirectory() as temp:
            temp_root = Path(temp)
            source = temp_root / "source"
            shutil.copytree(
                ROOT,
                source,
                ignore=shutil.ignore_patterns(".git", ".venv", "__pycache__", "build", "*.egg-info"),
            )
            wheel_dir = temp_root / "wheel"
            wheel_dir.mkdir()
            built = subprocess.run(
                [sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation", ".", "--wheel-dir", str(wheel_dir)],
                cwd=source,
                capture_output=True,
                text=True,
                check=False,
                timeout=30,
            )
            self.assertEqual(built.returncode, 0, built.stdout + built.stderr)
            wheels = list(wheel_dir.glob("*.whl"))
            self.assertEqual(len(wheels), 1)
            with zipfile.ZipFile(wheels[0]) as archive:
                names = archive.namelist()
                self.assertIn("circular_app/wsgi.py", names)
                metadata_name = next(name for name in names if name.endswith(".dist-info/METADATA"))
                metadata = archive.read(metadata_name).decode("utf-8")
            self.assertIn("Requires-Python: <3.14,>=3.10", metadata)
            self.assertIn("Requires-Dist: gunicorn==27.0.1", metadata)
            self.assertIn("Requires-Dist: psycopg==3.3.9", metadata)
            self.assertIn("Requires-Dist: psycopg-binary==3.3.9", metadata)

            target = temp_root / "installed"
            installed = subprocess.run(
                [sys.executable, "-m", "pip", "install", "--no-deps", "--target", str(target), str(wheels[0])],
                capture_output=True,
                text=True,
                check=False,
                timeout=30,
            )
            self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
            account_file = temp_root / "accounts.json"
            account_file.write_text(
                '[{"name":"analyst","role":"analyst","password":"safe-password-123","entities":null}]',
                encoding="utf-8",
            )
            account_file.chmod(0o600)
            data_dir = temp_root / "data"
            data_dir.mkdir()
            data_dir.chmod(0o700)
            environment = {
                **os.environ,
                "PYTHONPATH": str(target),
                "RBI_DATA_DIR": str(data_dir),
                "RBI_ACCOUNTS_FILE": str(account_file),
                "RBI_ENVIRONMENT": "test",
                "RBI_AUTH_MODE": "local",
            }
            imported = subprocess.run(
                [sys.executable, "-c", "import circular_app.wsgi; assert circular_app.wsgi.app"],
                cwd=temp_root,
                env=environment,
                capture_output=True,
                text=True,
                check=False,
                timeout=30,
            )
            self.assertEqual(imported.returncode, 0, imported.stdout + imported.stderr)


if __name__ == "__main__":
    unittest.main()
