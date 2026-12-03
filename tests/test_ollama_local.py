import json
import unittest
from unittest.mock import Mock, patch

from scripts import ollama_local


class OllamaLocalRunnerTests(unittest.TestCase):
    def test_base_url_requires_loopback_http(self):
        self.assertEqual(ollama_local._base_url("http://127.0.0.1:11434/"), "http://127.0.0.1:11434")
        self.assertEqual(ollama_local._base_url("http://127.0.0.1:11435"), "http://127.0.0.1:11435")
        for value in ("https://127.0.0.1:11434", "http://example.test:11434", "http://127.0.0.1:11434/path",
                      "http://127.0.0.1:0", "http://127.0.0.1:65536"):
            with self.subTest(value=value), self.assertRaises(ollama_local.OllamaRunnerError):
                ollama_local._base_url(value)

    def test_model_name_matches_application_local_only_contract(self):
        self.assertEqual(ollama_local._model_name("qwen2.5:1.5b"), "qwen2.5:1.5b")
        for value in ("", "bad model", "model:cloud", "model-cloud"):
            with self.subTest(value=value), self.assertRaises(ollama_local.OllamaRunnerError):
                ollama_local._model_name(value)

    @patch("scripts.ollama_local._json_get")
    def test_installed_models_reads_only_valid_names(self, get):
        get.return_value = {"models": [{"name": "llama3.2:3b"}, {"name": "qwen2.5:3b"}, {"name": 4}]}
        self.assertEqual(
            ollama_local._installed_models("http://127.0.0.1:11434"),
            {"llama3.2:3b", "qwen2.5:3b"},
        )

    @patch("scripts.ollama_local._installed_models", return_value={"llama3.2:3b"})
    def test_no_pull_fails_without_model(self, installed):
        with self.assertRaisesRegex(ollama_local.OllamaRunnerError, "not installed"):
            ollama_local.ensure_model("http://127.0.0.1:11434", "qwen2.5:3b", allow_pull=False)

    @patch("scripts.ollama_local.subprocess.run")
    @patch("scripts.ollama_local._installed_models", side_effect=[set(), {"qwen2.5:3b"}])
    def test_pull_is_explicit_and_rechecked(self, installed, run):
        run.return_value = Mock(returncode=0)
        with patch("scripts.ollama_local.shutil.which", return_value="/usr/bin/ollama"):
            self.assertTrue(ollama_local.ensure_model("http://127.0.0.1:11434", "qwen2.5:3b"))
        run.assert_called_once()
        command, = run.call_args.args
        self.assertEqual(command, ["/usr/bin/ollama", "pull", "qwen2.5:3b"])
        self.assertEqual(run.call_args.kwargs["env"]["OLLAMA_HOST"], "127.0.0.1:11434")

    @patch("scripts.ollama_local._wait_for_service")
    @patch("scripts.ollama_local._json_get", side_effect=[ollama_local.OllamaRunnerError("down"), {}])
    @patch("scripts.ollama_local.subprocess.Popen")
    @patch("scripts.ollama_local.shutil.which", return_value="/usr/bin/ollama")
    def test_service_start_overrides_inherited_host_and_custom_port(self, which, popen, get, wait):
        with patch.dict("os.environ", {"OLLAMA_HOST": "0.0.0.0:11434"}):
            self.assertTrue(ollama_local.ensure_service("http://127.0.0.1:11435"))
        self.assertEqual(popen.call_args.kwargs["env"]["OLLAMA_HOST"], "127.0.0.1:11435")


if __name__ == "__main__":
    unittest.main()
