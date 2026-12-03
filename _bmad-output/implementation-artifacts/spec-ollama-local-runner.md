---
title: 'Make the local Ollama model workflow runnable'
type: 'feature'
created: '2026-12-03'
status: 'done'
route: 'oneshot'
review_loop_iteration: 0
context:
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/circular_app/model_provider.py'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/README.md'
  - '/Users/nareshkukkala/Documents/Codex/RBI Circular Impact Analyzer/tests/test_model_provider.py'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The repository supports optional local Ollama drafts, but a fresh developer has no repeatable command that starts the Ollama service, ensures a local model is available, and launches the application with the required model settings. The missing setup prevents the model-backed acceptance check from being run locally.

**Approach:** Add a small local-only runner with a configurable model name and safe readiness checks, document its usage, and test its command construction without changing the application’s loopback-only or human-review safeguards. Use `llama3.2:3b` as the helper default while allowing `RBI_MODEL_NAME` to override it.

**Always:** Keep Ollama loopback-only, keep model output in `Needs review`, preserve the existing structured-output and citation validation, avoid printing credentials or source content, and fail with an actionable diagnostic when Ollama or the requested model is unavailable.

**Never:** Enable model generation by default in the application, call a remote model endpoint, bypass citation validation, auto-approve model claims, or alter staging/production configuration.

</frozen-after-approval>

## Implementation Notes

This is a one-shot local developer-experience change. The helper may download the selected Ollama model only when explicitly run by the developer; the repository will not download models during tests or CI.

Implemented `scripts/ollama_local.py`, README setup instructions, and runner contract tests. Verified the loopback service, pulled `llama3.2:3b` and `qwen2.5:1.5b`, passed the structured-output probe with both models, and confirmed one anchored `Needs review` candidate with Qwen. The full suite passes with 319 tests and one expected PostgreSQL integration skip.

## Review Triage Log

- `medium / patched` — Custom ports were not propagated to `ollama serve` or `ollama pull`; the helper now sets a validated loopback `OLLAMA_HOST` for both commands.
- `high / patched` — An inherited unsafe `OLLAMA_HOST` could expose the service; the helper now overrides it with the validated loopback host.
- `medium / patched` — Invalid ports could be accepted or raise an uncontrolled exception; ports are now validated from 1 through 65535.
- `medium / patched` — Model-provider failures and missing child commands could produce tracebacks; the runner now returns controlled diagnostics.
- `medium / patched` — Helper model validation could diverge from the application; it now reuses the application’s local-model contract.
- `low / patched` — Readiness checks could honor proxy variables; they now use a proxy-disabled opener for loopback requests.
- `low / rejected` — Broader CLI coverage was requested; the added tests cover custom ports, environment override, no-pull behavior, and model validation without requiring a live model in CI.
- `low / patched` — Setup prerequisites were implicit; README now documents installation, PATH, model pull behavior, and troubleshooting entry points.
