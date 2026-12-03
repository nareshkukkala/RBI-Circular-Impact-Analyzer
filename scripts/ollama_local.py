#!/usr/bin/env python3
"""Start a local Ollama service and run the app with a local model enabled."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

DEFAULT_MODEL = "llama3.2:3b"
DEFAULT_BASE_URL = "http://127.0.0.1:11434"

from circular_app.model_provider import MODEL_NAME


class OllamaRunnerError(RuntimeError):
    """A safe, actionable local Ollama setup error."""


def _base_url(value):
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise OllamaRunnerError("Ollama URL is invalid; use http://127.0.0.1:11434.") from exc
    if (
        parsed.scheme != "http"
        or parsed.hostname not in {"127.0.0.1", "::1"}
        or port is None
        or not 1 <= port <= 65535
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise OllamaRunnerError("Ollama URL must be a loopback HTTP address with an explicit port.")
    return value.rstrip("/")


def _ollama_host(base_url):
    parsed = urlsplit(base_url)
    host = f"[{parsed.hostname}]" if parsed.hostname == "::1" else parsed.hostname
    return f"{host}:{parsed.port}"


def _model_name(value):
    if (
        not isinstance(value, str)
        or not MODEL_NAME.fullmatch(value)
        or value.lower().endswith((":cloud", "-cloud"))
    ):
        raise OllamaRunnerError("Model name must be a valid installed local Ollama model.")
    return value


def _json_get(base_url, path, timeout=2):
    request = Request(f"{base_url}{path}", headers={"Accept": "application/json"})
    try:
        with build_opener(ProxyHandler({})).open(request, timeout=timeout) as response:
            return json.load(response)
    except (HTTPError, OSError, URLError, ValueError, TypeError) as exc:
        raise OllamaRunnerError("Ollama is not responding; start the local service and try again.") from exc


def _installed_models(base_url):
    payload = _json_get(base_url, "/api/tags")
    models = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(models, list):
        raise OllamaRunnerError("Ollama returned an invalid model list.")
    names = set()
    for model in models:
        if isinstance(model, dict) and isinstance(model.get("name"), str):
            names.add(model["name"])
    return names


def _wait_for_service(base_url, timeout=20):
    deadline = time.monotonic() + timeout
    last_error = None
    while time.monotonic() < deadline:
        try:
            _json_get(base_url, "/api/tags", timeout=1)
            return
        except OllamaRunnerError as exc:
            last_error = exc
            time.sleep(0.25)
    raise OllamaRunnerError("Ollama did not become ready within 20 seconds.") from last_error


def ensure_service(base_url):
    try:
        _json_get(base_url, "/api/tags", timeout=1)
        return False
    except OllamaRunnerError:
        binary = shutil.which("ollama")
        if not binary:
            raise OllamaRunnerError("The ollama command is not installed or is not on PATH.")
        try:
            environment = os.environ.copy()
            environment["OLLAMA_HOST"] = _ollama_host(base_url)
            subprocess.Popen(
                [binary, "serve"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                env=environment,
            )
        except OSError as exc:
            raise OllamaRunnerError("Could not start the local Ollama service.") from exc
        _wait_for_service(base_url)
        return True


def ensure_model(base_url, model, allow_pull=True):
    model = _model_name(model)
    if model in _installed_models(base_url):
        return False
    if not allow_pull:
        raise OllamaRunnerError(
            f"Model {model!r} is not installed. Run with pulling enabled or install it with 'ollama pull {model}'."
        )
    binary = shutil.which("ollama")
    if not binary:
        raise OllamaRunnerError("The ollama command is not installed or is not on PATH.")
    environment = os.environ.copy()
    environment["OLLAMA_HOST"] = _ollama_host(base_url)
    try:
        result = subprocess.run([binary, "pull", model], check=False, env=environment)
    except OSError as exc:
        raise OllamaRunnerError("Could not invoke the ollama pull command.") from exc
    if result.returncode != 0:
        raise OllamaRunnerError(f"Ollama could not pull model {model!r}.")
    if model not in _installed_models(base_url):
        raise OllamaRunnerError(f"Ollama did not report model {model!r} after pulling it.")
    return True


def _probe(model, base_url):
    from circular_app.model_provider import ModelError, generate_proposals

    try:
        rows = generate_proposals(
            "Banks must retain customer records for the prescribed period.",
            {
                "RBI_MODEL_ENABLED": "1",
                "RBI_MODEL_NAME": model,
                "RBI_MODEL_BASE_URL": base_url,
            },
        )
    except ModelError as exc:
        raise OllamaRunnerError(f"The Ollama probe failed safely: {exc}") from exc
    if any(row.get("state") != "Needs review" for row in rows):
        raise OllamaRunnerError("The Ollama probe returned a candidate outside the review state.")
    print(f"OLLAMA_PROBE_OK model={model} candidates={len(rows)}")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run the app with a local Ollama model enabled.")
    parser.add_argument("--model", default=os.environ.get("RBI_MODEL_NAME", DEFAULT_MODEL))
    parser.add_argument("--base-url", default=os.environ.get("RBI_MODEL_BASE_URL", DEFAULT_BASE_URL))
    parser.add_argument("--no-pull", action="store_true", help="fail if the model is not already installed")
    parser.add_argument("--probe", action="store_true", help="run one safe structured-output model probe")
    parser.add_argument("command", nargs=argparse.REMAINDER, help="command to run after '--'")
    args = parser.parse_args(argv)
    try:
        base_url = _base_url(args.base_url)
        model = _model_name(args.model)
        started = ensure_service(base_url)
        pulled = ensure_model(base_url, model, allow_pull=not args.no_pull)
        if started:
            print("OLLAMA_SERVICE_STARTED")
        if pulled:
            print(f"OLLAMA_MODEL_READY model={model} pulled=1")
        else:
            print(f"OLLAMA_MODEL_READY model={model} pulled=0")
        if args.probe:
            _probe(model, base_url)
        if args.command:
            command = args.command[1:] if args.command[0] == "--" else args.command
            env = os.environ.copy()
            env.update({
                "RBI_MODEL_ENABLED": "1",
                "RBI_MODEL_NAME": model,
                "RBI_MODEL_BASE_URL": base_url,
            })
            try:
                return subprocess.run(command, env=env, check=False).returncode
            except OSError as exc:
                raise OllamaRunnerError("Could not start the requested application command.") from exc
        return 0
    except OllamaRunnerError as exc:
        print(f"OLLAMA_NOT_READY reason={exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
