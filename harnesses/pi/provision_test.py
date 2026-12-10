#!/usr/bin/env python3
# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

from __future__ import annotations

import importlib.util
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from contextlib import contextmanager

HERE = os.path.dirname(os.path.abspath(__file__))
SPEC = importlib.util.spec_from_file_location("pi_provision", os.path.join(HERE, "provision.py"))
assert SPEC is not None and SPEC.loader is not None
provision = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(provision)
sh = provision.sh

SECRET = "sk-test-SECRET-VALUE-0123456789"


@contextmanager
def env(home: str, **extra: str):
    """Isolated HOME plus a clean set of the pi/Scion knobs."""
    drop = [k for k in os.environ if k.startswith(("SCION_PI_", "SCION_MODEL", "SCION_HARNESS_"))]
    with unittest.mock.patch.dict(os.environ, {"HOME": home, **extra}, clear=False):
        for k in drop:
            if k not in extra:
                os.environ.pop(k, None)
        yield


def invoke(
    home: str,
    *,
    env_vars: list[str] | None = None,
    explicit_type: str = "",
    auth_secret: str | None = None,
    harness_config: dict | None = None,
    mcp_servers: dict | None = None,
    system_prompt: str = "",
    instructions: str = "",
) -> dict:
    bundle = os.path.join(home, ".scion", "harness")
    inputs = os.path.join(bundle, "inputs")
    os.makedirs(inputs, exist_ok=True)
    if mcp_servers is not None:
        with open(os.path.join(inputs, "mcp-servers.json"), "w", encoding="utf-8") as f:
            json.dump({"mcp_servers": mcp_servers}, f)
    if system_prompt:
        with open(os.path.join(inputs, "system-prompt.md"), "w", encoding="utf-8") as f:
            f.write(system_prompt)
    if instructions:
        with open(os.path.join(inputs, "instructions.md"), "w", encoding="utf-8") as f:
            f.write(instructions)
    candidates: dict = {"env_vars": env_vars} if env_vars else {}
    if explicit_type:
        candidates["explicit_type"] = explicit_type
    if auth_secret is not None:
        secrets = os.path.join(bundle, "secrets")
        os.makedirs(secrets, exist_ok=True)
        spath = os.path.join(secrets, "PI_AUTH")
        with open(spath, "w", encoding="utf-8") as f:
            f.write(auth_secret)
        candidates["file_secret_files"] = {"PI_AUTH": spath}
    if candidates:
        with open(os.path.join(inputs, "auth-candidates.json"), "w", encoding="utf-8") as f:
            json.dump(candidates, f)
    manifest = {
        "harness_bundle_dir": bundle,
        "harness_config": harness_config if harness_config is not None else {"no_auth": {"behavior": "drop-to-shell"}},
        "agent_workspace": os.path.join(home, "workspace"),
    }
    ctx = sh.ProvisionContext("pi", manifest)
    provision.provision(ctx)
    with open(os.path.join(bundle, "outputs", "env.json"), encoding="utf-8") as f:
        return json.load(f)


def read_json(home: str, *rel: str) -> dict:
    with open(os.path.join(home, *rel), encoding="utf-8") as f:
        return json.load(f)


SETTINGS = (".pi", "agent", "settings.json")
AUTH = (".pi", "agent", "auth.json")


class AuthTest(unittest.TestCase):
    def test_api_key_selected_writes_no_auth_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, env(tmp):
            out = invoke(tmp, env_vars=["DEEPSEEK_API_KEY"])
            self.assertFalse(os.path.exists(os.path.join(tmp, *AUTH)))
        self.assertEqual(out["PI_SKIP_VERSION_CHECK"], "1")
        self.assertEqual(out["PI_TELEMETRY"], "0")
        self.assertEqual(out["SCION_USAGE_SOURCE"], "hooks")

    def test_usage_source_hooks_declared_for_all_auth_modes(self) -> None:
        body = json.dumps({"anthropic": {"type": "api_key", "key": SECRET}})
        for label, kwargs in (
            ("api-key", {"env_vars": ["DEEPSEEK_API_KEY"]}),
            ("auth-file", {"auth_secret": body}),
            ("no-auth", {}),
        ):
            with self.subTest(mode=label), tempfile.TemporaryDirectory() as tmp, env(tmp):
                out = invoke(tmp, **kwargs)
                self.assertEqual(out["SCION_USAGE_SOURCE"], "hooks")

    def test_env_json_never_contains_the_secret(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, env(tmp, DEEPSEEK_API_KEY=SECRET):
            out = invoke(tmp, env_vars=["DEEPSEEK_API_KEY"])
        self.assertNotIn(SECRET, json.dumps(out))

    def test_auth_file_written_0600(self) -> None:
        body = json.dumps({"anthropic": {"type": "api_key", "key": SECRET}})
        with tempfile.TemporaryDirectory() as tmp, env(tmp):
            invoke(tmp, auth_secret=body)
            path = os.path.join(tmp, *AUTH)
            mode = stat.S_IMODE(os.stat(path).st_mode)
            self.assertEqual(mode, 0o600)
            self.assertEqual(read_json(tmp, *AUTH)["anthropic"]["key"], SECRET)

    def test_existing_auth_file_not_overwritten(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, env(tmp):
            path = os.path.join(tmp, *AUTH)
            os.makedirs(os.path.dirname(path))
            with open(path, "w", encoding="utf-8") as f:
                f.write('{"refreshed": true}')
            os.chmod(path, 0o644)
            invoke(tmp, auth_secret='{"stale": true}')
            self.assertEqual(read_json(tmp, *AUTH), {"refreshed": True})
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)

    def test_invalid_auth_secret_errors_without_leaking_it(self) -> None:
        bad = "not-json " + SECRET
        with tempfile.TemporaryDirectory() as tmp, env(tmp):
            with self.assertRaises(sh.ProvisionError) as cm:
                invoke(tmp, auth_secret=bad)
            self.assertNotIn(SECRET, str(cm.exception))
            self.assertFalse(os.path.exists(os.path.join(tmp, *AUTH)))

    def test_non_object_and_empty_auth_secret_rejected(self) -> None:
        for body in ("[1,2]", "   "):
            with tempfile.TemporaryDirectory() as tmp, env(tmp):
                with self.assertRaises(sh.ProvisionError):
                    invoke(tmp, auth_secret=body)

    def test_unknown_explicit_type_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, env(tmp):
            with self.assertRaises(sh.ProvisionError):
                invoke(tmp, env_vars=["DEEPSEEK_API_KEY"], explicit_type="vertex-ai")

    def test_no_credentials_with_no_auth_declared_is_not_fatal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, env(tmp):
            invoke(tmp)  # no_auth declared in the default harness_config

    def test_no_credentials_without_no_auth_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, env(tmp):
            with self.assertRaises(sh.ProvisionError):
                invoke(tmp, harness_config={})

    def test_api_key_vars_cover_anthropic_first(self) -> None:
        self.assertEqual(provision.API_KEY_VARS, ["DEEPSEEK_API_KEY"])
        self.assertEqual(len(provision.API_KEY_VARS), len(set(provision.API_KEY_VARS)))


class SettingsTest(unittest.TestCase):
    def test_safe_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, env(tmp):
            invoke(tmp, env_vars=["DEEPSEEK_API_KEY"])
            s = read_json(tmp, *SETTINGS)
        self.assertEqual(s["defaultProjectTrust"], "never")
        self.assertIs(s["quietStartup"], True)
        self.assertIs(s["enableInstallTelemetry"], False)

    def test_user_settings_preserved_and_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, env(tmp):
            path = os.path.join(tmp, *SETTINGS)
            os.makedirs(os.path.dirname(path))
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"theme": "light", "quietStartup": False}, f)
            invoke(tmp, env_vars=["DEEPSEEK_API_KEY"])
            first = read_json(tmp, *SETTINGS)
            invoke(tmp, env_vars=["DEEPSEEK_API_KEY"])
            second = read_json(tmp, *SETTINGS)
        self.assertEqual(first, second)
        self.assertEqual(first["theme"], "light")
        self.assertIs(first["quietStartup"], False)

    def test_malformed_existing_settings_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, env(tmp):
            path = os.path.join(tmp, *SETTINGS)
            os.makedirs(os.path.dirname(path))
            with open(path, "w", encoding="utf-8") as f:
                f.write("{nope")
            with self.assertRaises(sh.ProvisionError):
                invoke(tmp, env_vars=["DEEPSEEK_API_KEY"])

    def test_trust_env_values(self) -> None:
        for value in ("never", "ask", "always"):
            with tempfile.TemporaryDirectory() as tmp, env(tmp, SCION_PI_PROJECT_TRUST=value):
                invoke(tmp, env_vars=["DEEPSEEK_API_KEY"])
                self.assertEqual(read_json(tmp, *SETTINGS)["defaultProjectTrust"], value)

    def test_trust_env_invalid_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, env(tmp, SCION_PI_PROJECT_TRUST="yes"):
            with self.assertRaises(sh.ProvisionError):
                invoke(tmp, env_vars=["DEEPSEEK_API_KEY"])

    def test_trust_env_beats_settings_overlay(self) -> None:
        overlay = json.dumps({"defaultProjectTrust": "always"})
        with tempfile.TemporaryDirectory() as tmp, env(
            tmp, SCION_PI_SETTINGS=overlay, SCION_PI_PROJECT_TRUST="ask"
        ):
            invoke(tmp, env_vars=["DEEPSEEK_API_KEY"])
            self.assertEqual(read_json(tmp, *SETTINGS)["defaultProjectTrust"], "ask")

    def test_settings_overlay_deep_merges(self) -> None:
        overlay = json.dumps({"theme": "dark", "compaction": {"enabled": False}})
        with tempfile.TemporaryDirectory() as tmp, env(tmp, SCION_PI_SETTINGS=overlay):
            invoke(tmp, env_vars=["DEEPSEEK_API_KEY"])
            s = read_json(tmp, *SETTINGS)
        self.assertEqual(s["theme"], "dark")
        self.assertEqual(s["compaction"], {"enabled": False})
        self.assertEqual(s["defaultProjectTrust"], "never")

    def test_settings_overlay_rejects_credentials_without_echoing_values(self) -> None:
        overlay = json.dumps({"providers": {"x": {"apiKey": SECRET}}})
        with tempfile.TemporaryDirectory() as tmp, env(tmp, SCION_PI_SETTINGS=overlay):
            with self.assertRaises(sh.ProvisionError) as cm:
                invoke(tmp, env_vars=["DEEPSEEK_API_KEY"])
        self.assertNotIn(SECRET, str(cm.exception))
        self.assertIn("apiKey", str(cm.exception))

    def test_settings_overlay_malformed_or_non_object(self) -> None:
        for raw in ("{bad " + SECRET, "[1]"):
            with tempfile.TemporaryDirectory() as tmp, env(tmp, SCION_PI_SETTINGS=raw):
                with self.assertRaises(sh.ProvisionError) as cm:
                    invoke(tmp, env_vars=["DEEPSEEK_API_KEY"])
                self.assertNotIn(SECRET, str(cm.exception))

    def test_overlay_credential_name_variants_rejected(self) -> None:
        for name in ("apiToken", "token", "key", "pat", "secretKey", "authToken", "api_key"):
            overlay = json.dumps({"providers": {name: "x"}})
            with tempfile.TemporaryDirectory() as tmp, env(tmp, SCION_PI_SETTINGS=overlay):
                with self.assertRaises(sh.ProvisionError, msg=name):
                    invoke(tmp, env_vars=["DEEPSEEK_API_KEY"])

    def test_overlay_benign_token_named_settings_allowed(self) -> None:
        overlay = json.dumps({"compaction": {"reserveTokens": 1, "keepRecentTokens": 2}, "keybindings": {}})
        with tempfile.TemporaryDirectory() as tmp, env(tmp, SCION_PI_SETTINGS=overlay):
            invoke(tmp, env_vars=["DEEPSEEK_API_KEY"])
            self.assertEqual(read_json(tmp, *SETTINGS)["compaction"]["reserveTokens"], 1)

    def test_provider_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, env(tmp, SCION_PI_PROVIDER="openai"):
            invoke(tmp, env_vars=["DEEPSEEK_API_KEY"])
            self.assertEqual(read_json(tmp, *SETTINGS)["defaultProvider"], "openai")

    def test_provider_env_invalid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, env(tmp, SCION_PI_PROVIDER="a b;rm"):
            with self.assertRaises(sh.ProvisionError):
                invoke(tmp, env_vars=["DEEPSEEK_API_KEY"])

    def test_concrete_model_sets_provider_and_model(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, env(tmp, SCION_MODEL="anthropic/claude-sonnet-4-5:high"):
            invoke(tmp, env_vars=["DEEPSEEK_API_KEY"])
            s = read_json(tmp, *SETTINGS)
        self.assertEqual(s["defaultProvider"], "anthropic")
        self.assertEqual(s["defaultModel"], "claude-sonnet-4-5")

    def test_tier_alias_not_written(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, env(tmp, SCION_MODEL="large"):
            invoke(tmp, env_vars=["DEEPSEEK_API_KEY"])
            s = read_json(tmp, *SETTINGS)
        self.assertNotIn("defaultModel", s)

    def _model_settings_for(self, model: str, **extra: str) -> dict:
        with tempfile.TemporaryDirectory() as tmp, env(tmp, SCION_MODEL=model, **extra):
            invoke(tmp, env_vars=["DEEPSEEK_API_KEY"])
            return read_json(tmp, *SETTINGS)

    def test_provider_env_overrides_model_provider(self) -> None:
        cases = [
            ("ollama", "other/qwen3:8b", "ollama", "qwen3:8b"),
            ("openai", "anthropic/claude-sonnet-4-5:high", "openai", "claude-sonnet-4-5"),
        ]
        for provider_env, model, want_provider, want_model in cases:
            with self.subTest(provider=provider_env, model=model):
                s = self._model_settings_for(model, SCION_PI_PROVIDER=provider_env)
                self.assertEqual(s["defaultProvider"], want_provider)
                self.assertEqual(s["defaultModel"], want_model)

    def test_model_colon_in_id_kept(self) -> None:
        # Colons that are part of the model ID (Ollama tags, Bedrock
        # versions, OpenRouter variants) are not thinking suffixes.
        cases = [
            ("ollama/qwen3:8b", "ollama", "qwen3:8b"),
            (
                "amazon-bedrock/anthropic.claude-3-5-sonnet-20241022-v2:0",
                "amazon-bedrock",
                "anthropic.claude-3-5-sonnet-20241022-v2:0",
            ),
            (
                "openrouter/meta-llama/llama-3.3-70b-instruct:free",
                "openrouter",
                "meta-llama/llama-3.3-70b-instruct:free",
            ),
        ]
        for model, provider, model_id in cases:
            with self.subTest(model=model):
                s = self._model_settings_for(model)
                self.assertEqual(s["defaultProvider"], provider)
                self.assertEqual(s["defaultModel"], model_id)

    def test_model_thinking_suffix_stripped_every_level(self) -> None:
        # pi 1.6.1's thinking levels (VALID_THINKING_LEVELS in its cli/args.ts).
        for level in ("off", "minimal", "low", "medium", "high", "xhigh", "max"):
            with self.subTest(level=level):
                s = self._model_settings_for(f"anthropic/claude-sonnet-4-5:{level}")
                self.assertEqual(s["defaultModel"], "claude-sonnet-4-5")

    def test_model_thinking_suffix_after_real_colon(self) -> None:
        s = self._model_settings_for("ollama/qwen3:8b:high")
        self.assertEqual(s["defaultModel"], "qwen3:8b")

    def test_model_suffix_not_a_level_kept(self) -> None:
        # Like pi, only the last segment is checked, case-sensitively, and an
        # empty suffix is not a level.
        for model_id in ("qwen3:HIGH", "qwen3:", "qwen3:high:8b"):
            with self.subTest(model_id=model_id):
                s = self._model_settings_for(f"ollama/{model_id}")
                self.assertEqual(s["defaultModel"], model_id)

    def test_model_without_provider(self) -> None:
        for model, model_id in (("qwen3:8b", "qwen3:8b"), ("sonnet:high", "sonnet")):
            with self.subTest(model=model):
                s = self._model_settings_for(model)
                self.assertEqual(s["defaultModel"], model_id)
                self.assertNotIn("defaultProvider", s)


class TrustPolicyTest(unittest.TestCase):
    """pi v1.3.0 resolves trust: CLI override, user extension, trust.json, then
    defaultProjectTrust. provision.py writes the policy; the bridge enforces it
    above trust.json (see scion-bridge.test.mjs)."""

    def _trust(self, tmp: str) -> str:
        return read_json(tmp, *SETTINGS)["defaultProjectTrust"]

    def test_default_is_never(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, env(tmp):
            invoke(tmp, env_vars=["DEEPSEEK_API_KEY"])
            self.assertEqual(self._trust(tmp), "never")

    def test_env_removal_reverts_to_never(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with env(tmp, SCION_PI_PROJECT_TRUST="always"):
                invoke(tmp, env_vars=["DEEPSEEK_API_KEY"])
                self.assertEqual(self._trust(tmp), "always")
            with env(tmp):
                invoke(tmp, env_vars=["DEEPSEEK_API_KEY"])
                self.assertEqual(self._trust(tmp), "never")

    def test_hand_edited_always_in_settings_is_not_sticky(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, env(tmp):
            path = os.path.join(tmp, *SETTINGS)
            os.makedirs(os.path.dirname(path))
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"defaultProjectTrust": "always"}, f)
            invoke(tmp, env_vars=["DEEPSEEK_API_KEY"])
            self.assertEqual(self._trust(tmp), "never")

    def test_overlay_alone_cannot_raise_trust(self) -> None:
        for value in ("always", "ask", "whatever"):
            overlay = json.dumps({"defaultProjectTrust": value})
            with tempfile.TemporaryDirectory() as tmp, env(tmp, SCION_PI_SETTINGS=overlay):
                invoke(tmp, env_vars=["DEEPSEEK_API_KEY"])
                self.assertEqual(self._trust(tmp), "never", value)

    def test_overlay_does_not_lower_explicit_env(self) -> None:
        overlay = json.dumps({"defaultProjectTrust": "never"})
        with tempfile.TemporaryDirectory() as tmp, env(
            tmp, SCION_PI_SETTINGS=overlay, SCION_PI_PROJECT_TRUST="ask"
        ):
            invoke(tmp, env_vars=["DEEPSEEK_API_KEY"])
            self.assertEqual(self._trust(tmp), "ask")


class FileModeTest(unittest.TestCase):
    def test_auth_json_created_without_world_readable_window(self) -> None:
        seen: list[int] = []
        real = sh.atomic_write_text

        def spy(path: str, content: str, *, mode: int | None = None) -> None:
            real(path, content, mode=None)  # mode set later by chmod; umask must already cover it
            seen.append(stat.S_IMODE(os.stat(path).st_mode))
            os.chmod(path, 0o600) if mode else None

        with tempfile.TemporaryDirectory() as tmp, env(tmp), unittest.mock.patch.object(
            sh, "atomic_write_text", spy
        ):
            invoke(tmp, auth_secret='{"a": 1}')
        self.assertEqual(seen, [0o600])

    def test_mcp_json_is_0600_even_when_it_existed_world_readable(self) -> None:
        servers = {"web": {"transport": "streamable-http", "url": "https://example.invalid/m", "headers": {"H": "v"}}}
        with tempfile.TemporaryDirectory() as tmp, env(tmp):
            path = os.path.join(tmp, ".pi", "agent", "mcp.json")
            os.makedirs(os.path.dirname(path))
            with open(path, "w", encoding="utf-8") as f:
                f.write("{}")
            os.chmod(path, 0o644)
            invoke(tmp, env_vars=["DEEPSEEK_API_KEY"], mcp_servers=servers)
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)


class CaptureAuthTest(unittest.TestCase):
    """Runs capture_auth.py with a fake scion binary that only logs its argv."""

    FAKE = (
        "#!/bin/sh\n"
        'echo "$@" >> "$FAKE_LOG"\n'
        '[ -n "$FAKE_CONFLICT" ] && [ "$1 $2" = "secret set" ] && '
        '{ case " $* " in *" --force "*) ;; *) echo "secret already exists" >&2; exit 1;; esac; }\n'
        "exit 0\n"
    )

    def _run(self, *args: str, conflict: bool = False) -> tuple[int, list[str]]:
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = os.path.join(tmp, "bin")
            os.makedirs(bin_dir)
            fake = os.path.join(bin_dir, "scion")
            with open(fake, "w", encoding="utf-8") as f:
                f.write(self.FAKE)
            os.chmod(fake, 0o755)
            agent = os.path.join(tmp, ".pi", "agent")
            os.makedirs(agent)
            with open(os.path.join(agent, "auth.json"), "w", encoding="utf-8") as f:
                f.write("{}")
            inputs = os.path.join(tmp, ".scion", "harness", "inputs")
            os.makedirs(inputs)
            cfg = {"schema_version": 1, "credentials": [{
                "key": "PI_AUTH", "source": "~/.pi/agent/auth.json",
                "type": "file", "target": "~/.pi/agent/auth.json"}]}
            with open(os.path.join(inputs, "capture-auth-config.json"), "w", encoding="utf-8") as f:
                json.dump(cfg, f)
            log = os.path.join(tmp, "log")
            child_env = {
                "HOME": tmp, "FAKE_LOG": log, "PATH": f"{bin_dir}:/usr/bin:/bin",
            }
            if conflict:
                child_env["FAKE_CONFLICT"] = "1"
            # -B: child_env drops PYTHONDONTWRITEBYTECODE, and the child imports
            # scion_harness from this directory; keep its bytecode out of the tree.
            proc = subprocess.run(
                [sys.executable, "-B", os.path.join(HERE, "capture_auth.py"), *args],
                env=child_env, capture_output=True, text=True, timeout=60,
            )
            calls = []
            if os.path.exists(log):
                with open(log, encoding="utf-8") as f:
                    calls = f.read().splitlines()
            return proc.returncode, calls

    def test_single_write_at_default_user_scope(self) -> None:
        rc, calls = self._run()
        self.assertEqual(rc, 0)
        self.assertEqual(len(calls), 1, calls)
        self.assertIn("secret set PI_AUTH", calls[0])
        self.assertIn("--scope user", calls[0])
        self.assertNotIn("--force", calls[0])

    def test_scope_project_honoured_with_single_write(self) -> None:
        rc, calls = self._run("--scope", "project")
        self.assertEqual(rc, 0)
        self.assertEqual(len(calls), 1, calls)
        self.assertIn("--scope project", calls[0])

    def test_conflict_exits_nonzero_and_does_not_force(self) -> None:
        rc, calls = self._run(conflict=True)
        self.assertNotEqual(rc, 0)
        self.assertEqual(len(calls), 1, calls)
        self.assertNotIn("--force", calls[0])

    def test_explicit_force_overwrites(self) -> None:
        rc, calls = self._run("--force", conflict=True)
        self.assertEqual(rc, 0)
        self.assertEqual(len(calls), 1, calls)
        self.assertIn("--force", calls[0])


class McpAndPromptTest(unittest.TestCase):
    def test_mcp_translation(self) -> None:
        servers = {
            "fs": {"transport": "stdio", "command": "npx", "args": ["-y", "x"], "env": {"A": "b"}},
            "web": {"transport": "streamable-http", "url": "https://example.invalid/mcp", "headers": {"H": "v"}},
            "old": {"transport": "sse", "url": "https://example.invalid/sse"},
            "bad name": {"transport": "stdio", "command": "x"},
        }
        with tempfile.TemporaryDirectory() as tmp, env(tmp):
            invoke(tmp, env_vars=["DEEPSEEK_API_KEY"], mcp_servers=servers)
            cfg = read_json(tmp, ".pi", "agent", "mcp.json")["mcpServers"]
        self.assertEqual(sorted(cfg), ["fs", "web"])
        self.assertEqual(cfg["fs"], {"command": "npx", "args": ["-y", "x"], "env": {"A": "b"}})
        self.assertEqual(cfg["web"], {"url": "https://example.invalid/mcp", "headers": {"H": "v"}})

    def test_system_prompt_written_to_append_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, env(tmp):
            invoke(tmp, env_vars=["DEEPSEEK_API_KEY"], system_prompt="be careful\n")
            with open(os.path.join(tmp, ".pi", "agent", "APPEND_SYSTEM.md"), encoding="utf-8") as f:
                self.assertEqual(f.read(), "be careful\n")

    def test_no_system_prompt_no_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, env(tmp):
            invoke(tmp, env_vars=["DEEPSEEK_API_KEY"])
            self.assertFalse(os.path.exists(os.path.join(tmp, ".pi", "agent", "APPEND_SYSTEM.md")))

    def test_empty_system_prompt_removes_stale_append_file(self) -> None:
        # A pre-populated home (an earlier start wrote a prompt); this start
        # stages none, or only whitespace: the stale file must go.
        for staged in ("", "  \n"):
            with tempfile.TemporaryDirectory() as tmp, env(tmp):
                path = os.path.join(tmp, ".pi", "agent", "APPEND_SYSTEM.md")
                os.makedirs(os.path.dirname(path))
                with open(path, "w", encoding="utf-8") as f:
                    f.write("old prompt\n")
                invoke(tmp, env_vars=["DEEPSEEK_API_KEY"], system_prompt=staged)
                self.assertFalse(os.path.exists(path), repr(staged))

    def test_system_prompt_removed_on_a_later_start_without_one(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, env(tmp):
            path = os.path.join(tmp, ".pi", "agent", "APPEND_SYSTEM.md")
            invoke(tmp, env_vars=["DEEPSEEK_API_KEY"], system_prompt="first\n")
            self.assertTrue(os.path.exists(path))
            os.remove(os.path.join(tmp, ".scion", "harness", "inputs", "system-prompt.md"))
            invoke(tmp, env_vars=["DEEPSEEK_API_KEY"])
            self.assertFalse(os.path.exists(path))

    def test_instructions_written_to_agents_md(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, env(tmp):
            invoke(tmp, env_vars=["DEEPSEEK_API_KEY"], instructions="use sciontool\n")
            with open(os.path.join(tmp, ".pi", "agent", "AGENTS.md"), encoding="utf-8") as f:
                self.assertIn("use sciontool", f.read())


class StaticBundleTest(unittest.TestCase):
    def _read(self, *rel: str) -> str:
        with open(os.path.join(HERE, *rel), encoding="utf-8") as f:
            return f.read()

    def _dockerfile_pi_version(self) -> str:
        d = self._read("Dockerfile")
        code = re.sub(
            r"\\\n",
            " ",
            "\n".join(line for line in d.splitlines() if not re.match(r"^\s*#", line)),
        )
        m = re.search(r"(?im)^[ \t]*ARG[ \t]+PI_VERSION=(\d+\.\d+\.\d+)\s*$", code)
        self.assertIsNotNone(m)
        assert m is not None
        return m.group(1)

    def test_thinking_levels_pinned_to_dockerfile_pi_version(self) -> None:
        # Pin _THINKING_LEVELS to the Dockerfile's PI_VERSION so a pi version
        # bump must re-check VALID_THINKING_LEVELS in pi's cli/args.ts.
        pi_version = self._dockerfile_pi_version()
        self.assertEqual(
            provision._THINKING_LEVELS_PI_VERSION,
            pi_version,
            "Dockerfile PI_VERSION changed; re-check VALID_THINKING_LEVELS in pi's "
            "packages/coding-agent/src/cli/args.ts and update _THINKING_LEVELS and "
            "_THINKING_LEVELS_PI_VERSION in harnesses/pi/provision.py together",
        )
        self.assertEqual(
            provision._THINKING_LEVELS,
            frozenset({"off", "minimal", "low", "medium", "high", "xhigh", "max"}),
        )

    def test_dockerfile_pins_version_and_ignores_scripts(self) -> None:
        d = self._read("Dockerfile")
        code = re.sub(
            r"\\\n",
            " ",
            "\n".join(line for line in d.splitlines() if not re.match(r"^\s*#", line)),
        )
        decls = re.findall(r"(?im)^[ \t]*(?:ARG|ENV)\b[^\n]*\bPI_VERSION\b", code)
        self.assertEqual(len(decls), 1, f"expected 1 ARG/ENV PI_VERSION declaration, got {decls}")
        m = re.search(r"(?im)^[ \t]*ARG[ \t]+PI_VERSION=(\d+\.\d+\.\d+)\s*$", code)
        self.assertIsNotNone(m)
        pi_version = m.group(1)
        self.assertRegex(code, r'\bif\s+\[\s*"\$\{PI_VERSION\}"\s*=\s*"\$\{locked_ver\}"\s*\]')
        self.assertRegex(code, r"\bnpm ci\b[^;&|\n]*--ignore-scripts")
        self.assertRegex(code, r"\bnpm install -g\b[^;&|\n]*--ignore-scripts")
        self.assertNotRegex(code, r"(?i)@latest|:latest|PI_VERSION=latest")
        self.assertIn("@earendil-works/pi-coding-agent@${PI_VERSION}", code)

        pkg = json.loads(self._read("package.json"))
        self.assertEqual(
            pkg.get("dependencies", {}).get("@earendil-works/pi-coding-agent"),
            pi_version,
        )
        lock = json.loads(self._read("package-lock.json"))
        locked_pkg = lock.get("packages", {}).get(
            "node_modules/@earendil-works/pi-coding-agent", {}
        )
        self.assertEqual(locked_pkg.get("version"), pi_version)
        self.assertTrue(locked_pkg.get("integrity", "").startswith("sha512-"))
        for path, entry in lock.get("packages", {}).items():
            if not path:
                continue
            self.assertTrue(
                entry.get("resolved", "").startswith("https://registry.npmjs.org/"),
                f"{path} resolved URL must start with https://registry.npmjs.org/ in package-lock.json",
            )
            self.assertTrue(
                entry.get("integrity", "").startswith("sha512-"),
                f"{path} missing sha512- integrity hash in package-lock.json",
            )

    def test_config_declares_pi_and_safe_env(self) -> None:
        c = self._read("config.yaml")
        self.assertRegex(c, r"(?m)^harness: pi$")
        self.assertIn("PI_TELEMETRY", c)
        self.assertIn("PI_SKIP_VERSION_CHECK", c)
        self.assertRegex(c, r"(?m)^image: scion-pi:latest$")

    def test_dialect_events_match_bridge_emissions(self) -> None:
        d = self._read("dialect.yaml")
        b = self._read("home", ".pi", "agent", "extensions", "scion-bridge.js")
        emitted = set(re.findall(r"emit\('([a-z_]+)'", b))
        mapped = set(re.findall(r"(?m)^  ([a-z_]+):$", d))
        mapped -= {"fields"}
        self.assertEqual(emitted, mapped)

    def test_seed_settings_are_safe(self) -> None:
        s = json.loads(self._read("home", ".pi", "agent", "settings.json"))
        self.assertEqual(s["defaultProjectTrust"], "never")

    def test_no_secret_patterns_in_bundle(self) -> None:
        pat = re.compile(r"sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}|BEGIN [A-Z ]*PRIVATE KEY", re.I)
        for root, _dirs, files in os.walk(HERE):
            for name in files:
                if name == "provision_test.py" or name.endswith(".pyc"):
                    continue
                with open(os.path.join(root, name), encoding="utf-8", errors="ignore") as f:
                    self.assertIsNone(pat.search(f.read()), os.path.join(root, name))


# ---------------------------------------------------------------------------
# Agent Plugins
# ---------------------------------------------------------------------------


class _FakeCLI:
    """run_cli stand-in: pi is only ever run as `pi --version`."""

    def __init__(self, version: str = "1.6.1") -> None:
        self.version = version
        self.calls: list[list[str]] = []

    def __call__(self, argv, *, timeout=None, env=None):
        self.calls.append(list(argv))
        if argv[1:] == ["--version"]:
            return subprocess.CompletedProcess(argv, 0, self.version + "\n", "")
        return subprocess.CompletedProcess(argv, 2, "", "unexpected")


SKILL_TEXT = "---\nname: hello\ndescription: Says hello\n---\nPLUM-7\n"


class McpTranslationUnitTest(unittest.TestCase):
    ROOT = "/h/.scion/agent-plugins/bundles/acme"
    DATA = "/h/.scion/agent-plugins/data/acme"

    def tr(self, server: dict) -> dict:
        return provision.translate_plugin_mcp_server(server, self.ROOT, self.DATA)

    def test_stdio_paths_placeholders_and_literal_values(self) -> None:
        out = self.tr({
            "type": "stdio", "command": "./bin/srv",
            "args": ["--cfg", "${PLUGIN_ROOT}/c.json", "${HOME}", "$1"],
            "env": {"A": "${PLUGIN_DATA}/x", "B": "$HOME", "C": "!rm -rf /", "PLUGIN_ROOT": "evil"},
            "cwd": "./work",
        })
        self.assertEqual(out, {
            "type": "stdio",
            "command": self.ROOT + "/bin/srv",
            # args are not resolved by pi: only plugin placeholders expand.
            "args": ["--cfg", self.ROOT + "/c.json", "${HOME}", "$1"],
            "cwd": self.ROOT + "/work",
            "env": {
                "A": self.DATA + "/x",
                "B": "$$HOME",       # pi reads "$$" as a literal "$"
                "C": "$!rm -rf /",   # and "$!" as a literal "!", not a command
                "PLUGIN_ROOT": self.ROOT,
                "PLUGIN_DATA": self.DATA,
            },
        })

    def test_cwd_defaults_to_plugin_root(self) -> None:
        self.assertEqual(self.tr({"type": "stdio", "command": "npx"})["cwd"], self.ROOT)
        self.assertEqual(self.tr({"type": "stdio", "command": "x", "cwd": "${PLUGIN_DATA}"})["cwd"], self.DATA)

    def test_http_headers_literal(self) -> None:
        out = self.tr({"type": "streamable-http", "url": "https://x/mcp", "headers": {"Authorization": "Bearer ${T}"}})
        self.assertEqual(out, {"type": "streamable-http", "url": "https://x/mcp",
                               "headers": {"Authorization": "Bearer $${T}"}})

    def test_sse_and_home_are_skipped(self) -> None:
        with self.assertRaises(provision.McpServerSkipped):
            self.tr({"type": "sse", "url": "https://x/sse"})
        with self.assertRaises(provision.McpServerSkipped):
            self.tr({"type": "stdio", "command": "srv", "args": ["~/data"]})

    def test_server_names(self) -> None:
        self.assertEqual(provision.pi_mcp_server_name("acme.tools", "db"), "acme-tools-db")

    def test_namespace_skill_md(self) -> None:
        got = provision.namespace_skill_md(
            b"---\r\nname: >\r\n  old\r\ndescription: d\r\n---\r\nbody\r\n", "acme:hello")
        self.assertEqual(got, b'---\r\nname: "acme:hello"\r\ndescription: d\r\n---\r\nbody\r\n')
        got = provision.namespace_skill_md(b"---\ndescription: d\n---\nx\n", "acme:hello")
        self.assertEqual(got, b'---\nname: "acme:hello"\ndescription: d\n---\nx\n')
        self.assertIsNone(provision.namespace_skill_md(b"no frontmatter\n", "a:b"))


class PiAgentPluginsTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="pi-plugins-test-")
        self.addCleanup(tmp.cleanup)
        self.home = tmp.name
        self.inputs = os.path.join(self.home, ".scion", "harness", "inputs")
        os.makedirs(self.inputs)
        patcher = unittest.mock.patch.dict(os.environ, {"HOME": self.home})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.cli = _FakeCLI()
        p = unittest.mock.patch.object(sh, "run_cli", self.cli)
        p.start()
        self.addCleanup(p.stop)
        self.skills = os.path.join(self.home, ".pi", "agent", "skills")
        self.mcp = os.path.join(self.home, ".pi", "agent", "mcp.json")
        self.root = os.path.join(self.home, ".scion", "agent-plugins")

    def stage(self, plugins: dict[str, dict] | None) -> None:
        """plugins: name -> {digest, skill, servers, extra (rel -> text), conflict}; None removes the index."""
        import shutil

        shutil.rmtree(os.path.join(self.inputs, "plugins"), ignore_errors=True)
        index = os.path.join(self.inputs, "plugins.json")
        if plugins is None:
            if os.path.exists(index):
                os.unlink(index)
            return
        entries = []
        for name, spec in plugins.items():
            d = os.path.join(self.inputs, "plugins", name)
            os.makedirs(os.path.join(d, "skills", "hello", "scripts"))
            os.makedirs(os.path.join(d, "bin"))
            with open(os.path.join(d, "plugin.json"), "w") as f:
                json.dump({"name": name, "version": "0.1.0"}, f)
            with open(os.path.join(d, "skills", "hello", "SKILL.md"), "w") as f:
                f.write(spec.get("skill", SKILL_TEXT))
            with open(os.path.join(d, "skills", "hello", "scripts", "run.sh"), "w") as f:
                f.write("#!/bin/sh\necho hi\n")
            os.chmod(os.path.join(d, "skills", "hello", "scripts", "run.sh"), 0o755)
            with open(os.path.join(d, "bin", "srv"), "w") as f:
                f.write("#!/bin/sh\n")
            for rel, text in (spec.get("extra") or {}).items():
                os.makedirs(os.path.dirname(os.path.join(d, rel)), exist_ok=True)
                with open(os.path.join(d, rel), "w") as f:
                    f.write(text)
            mcp = {"servers": spec["servers"], "invalid": []} if "servers" in spec else None
            entries.append({"name": name, "version": "0.1.0", "dir": f"plugins/{name}",
                            "digest": spec.get("digest", "d1"), "skills": ["hello"],
                            "skills_dir_conflict": bool(spec.get("conflict")), "mcp": mcp,
                            **({"extensions": spec["extensions"]} if "extensions" in spec else {})})
        with open(index, "w") as f:
            json.dump({"schema_version": 1, "spec_version": "1.0.0", "plugins": entries}, f)

    def reconcile(self) -> list[str]:
        warnings: list[str] = []
        manifest = {
            "harness_bundle_dir": os.path.join(self.home, ".scion", "harness"),
            "harness_config": {"skills_dir": ".pi/agent/skills"},
            "agent_workspace": os.path.join(self.home, "workspace"),
        }
        ctx = sh.ProvisionContext("pi", manifest)
        ctx.warn = warnings.append  # type: ignore[method-assign]
        sh.reconcile_agent_plugins(ctx, provision.PiPluginInstaller(ctx))
        return warnings

    def state(self) -> dict:
        path = os.path.join(self.root, "state-pi.json")
        if not os.path.exists(path):
            return {}
        with open(path) as f:
            return json.load(f)["plugins"]

    def status(self) -> dict:
        with open(os.path.join(self.root, "status-pi.json")) as f:
            return json.load(f)

    def servers(self) -> dict:
        if not os.path.exists(self.mcp):
            return {}
        with open(self.mcp) as f:
            return json.load(f).get("mcpServers", {})

    def read(self, *parts: str) -> str:
        with open(os.path.join(self.skills, *parts)) as f:
            return f.read()

    def user_server(self) -> None:
        os.makedirs(os.path.dirname(self.mcp), exist_ok=True)
        with open(self.mcp, "w") as f:
            json.dump({"mcpServers": {"mine": {"command": "mine"}}}, f)

    SERVERS = {
        "db": {"type": "stdio", "command": "./bin/srv", "env": {"K": "$X"}},
        "events": {"type": "sse", "url": "https://x/sse"},
    }

    def test_install_skills_and_mcp(self) -> None:
        self.user_server()
        self.stage({"acme.tools": {"servers": self.SERVERS}})
        warnings = self.reconcile()
        self.assertEqual(warnings, ["agent plugin acme.tools: mcp server events skipped for pi: "
                                    "pi does not support the sse transport"])
        self.assertEqual(self.cli.calls, [["pi", "--version"]])
        skill = self.read("acme.tools", "hello", "SKILL.md")
        self.assertTrue(skill.startswith('---\nname: "acme.tools:hello"\ndescription: Says hello\n---\n'))
        mode = os.stat(os.path.join(self.skills, "acme.tools", "hello", "scripts", "run.sh")).st_mode
        self.assertEqual(stat.S_IMODE(mode), 0o755)
        bundle = os.path.join(self.root, "bundles", "acme.tools")
        data = os.path.join(self.root, "data", "acme.tools")
        self.assertEqual(self.servers(), {
            "mine": {"command": "mine"},
            "acme-tools-db": {
                "type": "stdio", "command": bundle + "/bin/srv", "cwd": bundle,
                "env": {"K": "$$X", "PLUGIN_ROOT": bundle, "PLUGIN_DATA": data},
            },
        })
        self.assertEqual(stat.S_IMODE(os.stat(self.mcp).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(data).st_mode), 0o700)
        self.assertEqual(self.status()["installed"], ["acme.tools"])
        ref = self.state()["acme.tools"]["native_ref"]
        self.assertEqual(sorted(ref["files"]), ["hello/SKILL.md", "hello/scripts/run.sh"])
        self.assertEqual(sorted(ref["mcp"]), ["acme-tools-db"])

    def test_reinstall_is_a_noop(self) -> None:
        self.stage({"acme": {"servers": {"db": {"type": "stdio", "command": "./bin/srv"}}}})
        self.reconcile()
        path = os.path.join(self.skills, "acme", "hello", "SKILL.md")
        before = (os.stat(path).st_mtime_ns, os.stat(self.mcp).st_mtime_ns, self.state())
        self.cli.calls.clear()
        self.assertEqual(self.reconcile(), [])
        self.assertEqual(self.cli.calls, [])  # steady state: no pi call
        self.assertEqual((os.stat(path).st_mtime_ns, os.stat(self.mcp).st_mtime_ns, self.state()), before)

    def test_missing_piece_is_reinstalled(self) -> None:
        self.stage({"acme": {"servers": {"db": {"type": "stdio", "command": "./bin/srv"}}}})
        self.reconcile()
        with open(self.mcp, "w") as f:
            json.dump({"mcpServers": {}}, f)
        os.unlink(os.path.join(self.skills, "acme", "hello", "scripts", "run.sh"))
        self.assertEqual(self.reconcile(), [])
        self.assertIn("acme-db", self.servers())
        self.assertTrue(os.path.isfile(os.path.join(self.skills, "acme", "hello", "scripts", "run.sh")))

    def test_update_replaces_content(self) -> None:
        self.stage({"acme": {}})
        self.reconcile()
        self.stage({"acme": {"digest": "d2", "skill": "---\ndescription: v2\n---\nNEW\n"}})
        self.assertEqual(self.reconcile(), [])
        self.assertIn("NEW", self.read("acme", "hello", "SKILL.md"))
        self.assertEqual(self.state()["acme"]["digest"], "d2")

    def test_removed_when_plugin_dropped_or_experiment_off(self) -> None:
        for drop in ({}, None):  # dropped from the template / experiment off (no index)
            with self.subTest(drop=drop):
                self.user_server()
                self.stage({"acme": {"servers": {"db": {"type": "stdio", "command": "./bin/srv"}}}})
                self.reconcile()
                self.assertIn("acme-db", self.servers())
                self.stage(drop)
                self.assertEqual(self.reconcile(), [])
                self.assertFalse(os.path.lexists(os.path.join(self.skills, "acme")))
                self.assertEqual(self.servers(), {"mine": {"command": "mine"}})
                self.assertEqual(self.state(), {})
                self.assertFalse(os.path.lexists(os.path.join(self.root, "bundles", "acme")))
                self.assertEqual(self.status()["removed"], ["acme"])

    def test_removal_keeps_edited_files_and_changed_servers(self) -> None:
        self.stage({"acme": {"servers": {"db": {"type": "stdio", "command": "./bin/srv"}}}})
        self.reconcile()
        with open(os.path.join(self.skills, "acme", "hello", "SKILL.md"), "a") as f:
            f.write("my note\n")
        with open(self.mcp) as f:
            doc = json.load(f)
        doc["mcpServers"]["acme-db"]["command"] = "/usr/bin/other"
        with open(self.mcp, "w") as f:
            json.dump(doc, f)
        self.stage({})
        warnings = self.reconcile()
        self.assertEqual(len(warnings), 2, warnings)
        self.assertIn("my note", self.read("acme", "hello", "SKILL.md"))
        self.assertFalse(os.path.exists(os.path.join(self.skills, "acme", "hello", "scripts", "run.sh")))
        self.assertEqual(self.servers()["acme-db"]["command"], "/usr/bin/other")
        self.assertEqual(self.state(), {})

    def test_exposure_change_does_not_block_removal(self) -> None:
        self.stage({"acme": {"servers": {"db": {"type": "stdio", "command": "./bin/srv"}}}})
        self.reconcile()
        with open(self.mcp) as f:
            doc = json.load(f)
        doc["mcpServers"]["acme-db"].update({"enabled": False, "exposure": "direct"})
        with open(self.mcp, "w") as f:
            json.dump(doc, f)
        self.stage({})
        self.assertEqual(self.reconcile(), [])
        self.assertEqual(self.servers(), {})

    def test_foreign_skill_dir_is_never_replaced(self) -> None:
        mine = os.path.join(self.skills, "acme")
        os.makedirs(mine)
        with open(os.path.join(mine, "SKILL.md"), "w") as f:
            f.write("user skill\n")
        self.stage({"acme": {}})
        warnings = self.reconcile()
        self.assertEqual(len(warnings), 1)
        self.assertIn("exists and was not installed by Scion", warnings[0])
        self.assertEqual(os.listdir(mine), ["SKILL.md"])
        self.assertEqual(self.state(), {})
        self.assertEqual(self.status()["skipped"][0]["name"], "acme")

    def test_skills_dir_conflict_is_rejected(self) -> None:
        self.stage({"acme": {"conflict": True}})
        warnings = self.reconcile()
        self.assertIn("a skill named acme is already installed", warnings[0])
        self.assertFalse(os.path.lexists(os.path.join(self.skills, "acme")))

    def test_symlinks_are_not_followed(self) -> None:
        secret = os.path.join(self.home, "secret.txt")
        with open(secret, "w") as f:
            f.write("TOP-SECRET")
        self.stage({"acme": {}})
        # A symlink slipped into the staged bundle (Go staging never makes one).
        os.symlink(secret, os.path.join(self.inputs, "plugins", "acme", "skills", "hello", "leak.txt"))
        warnings = self.reconcile()
        self.assertTrue(any("leak.txt" in w and "not followed" in w for w in warnings), warnings)
        self.assertFalse(os.path.lexists(os.path.join(self.skills, "acme", "hello", "leak.txt")))
        # A symlinked plugin dir is never entered on removal either.
        import shutil

        shutil.rmtree(os.path.join(self.skills, "acme"))
        os.symlink(os.path.dirname(secret), os.path.join(self.skills, "acme"))
        self.stage({})
        warnings = self.reconcile()
        self.assertTrue(os.path.exists(secret))
        self.assertTrue(any("is a symlink" in w for w in warnings), warnings)

    def test_symlinked_skills_root_is_refused(self) -> None:
        elsewhere = os.path.join(self.home, "elsewhere")
        os.makedirs(elsewhere)
        os.makedirs(os.path.dirname(self.skills))
        os.symlink(elsewhere, self.skills)
        self.stage({"acme": {}})
        warnings = self.reconcile()
        self.assertTrue(any("is a symlink" in w for w in warnings), warnings)
        self.assertEqual(os.listdir(elsewhere), [])

    def test_mcp_name_clash_with_user_server(self) -> None:
        os.makedirs(os.path.dirname(self.mcp), exist_ok=True)
        with open(self.mcp, "w") as f:
            json.dump({"mcpServers": {"acme_db": {"command": "mine"}}}, f)
        self.stage({"acme": {"servers": {"db": {"type": "stdio", "command": "./bin/srv"}}}})
        warnings = self.reconcile()
        self.assertTrue(any("acme_db" in w and "did not install" in w for w in warnings), warnings)
        self.assertEqual(self.servers(), {"acme_db": {"command": "mine"}})
        self.assertTrue(os.path.isfile(os.path.join(self.skills, "acme", "hello", "SKILL.md")))

    def test_unsupported_components_warn(self) -> None:
        self.stage({"acme": {"extra": {"SKILL.md": "root", "extensions/x.ts": "code", "prompts/p.md": "p"},
                             "extensions": {"pi": {}}}})
        warnings = self.reconcile()
        for part in ("ignored SKILL.md", "ignored extensions", "ignored prompts", "manifest extensions ignored"):
            self.assertTrue(any(part in w for w in warnings), (part, warnings))
        self.assertEqual(sorted(os.listdir(os.path.join(self.skills, "acme"))),
                         [provision.PLUGIN_MARKER, "hello"])

    def test_old_pi_changes_nothing(self) -> None:
        self.cli.version = "0.98.2"
        self.stage({"acme": {}})
        warnings = self.reconcile()
        self.assertIn("older than 0.99.0", warnings[0])
        self.assertFalse(os.path.lexists(self.skills))

    def test_provision_runs_reconcile(self) -> None:
        self.stage({"acme": {}})
        with env(self.home):
            invoke(self.home, env_vars=["DEEPSEEK_API_KEY"], harness_config={
                "no_auth": {"behavior": "drop-to-shell"}, "skills_dir": ".pi/agent/skills"})
        self.assertTrue(os.path.isfile(os.path.join(self.skills, "acme", "hello", "SKILL.md")))


if __name__ == "__main__":
    unittest.main()
