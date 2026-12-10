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
"""pi container-side provisioner.

Runs inside the agent container during the pre-start lifecycle hook. The
host has already staged this script and config.yaml under
$HOME/.scion/harness/ and projected any declared provider API-key variables
into the launch environment (they are stripped from THIS script's env, so
credential *names* come from inputs/auth-candidates.json).

This script:

  1. Selects the auth method (api-key env var, or a staged auth-file secret).
  2. Writes ~/.pi/agent/auth.json (0600) for auth-file, but never replaces an
     existing file: pi rewrites it when an OAuth token is refreshed, and a
     stale staged copy must not clobber the newer tokens.
  3. Merges settings into ~/.pi/agent/settings.json, keeping user edits.
     Everything is overridable by environment variable:
       SCION_PI_PROJECT_TRUST  never (default) | ask | always
       SCION_PI_PROVIDER       provider name for defaultProvider
       SCION_MODEL             concrete provider/id also sets defaultModel
       SCION_PI_SETTINGS       JSON object deep-merged into settings.json;
                               keys that look like credentials are rejected
  4. Projects scion instructions and the system prompt into pi's native
     AGENTS.md / APPEND_SYSTEM.md, and translates MCP servers into mcp.json.
  5. Writes outputs/resolved-auth.json and outputs/env.json.
  6. Installs the staged Agent Plugins (inputs/plugins.json): skills into
     ~/.pi/agent/skills/<plugin>/ and MCP servers into mcp.json (PiPluginInstaller).

stdlib-only and idempotent: it runs on every start and resume.
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import tempfile
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scion_harness as sh  # noqa: E402

assert sh.INTERFACE_VERSION >= 2, (
    "pi provision.py requires scion_harness INTERFACE_VERSION >= 2; "
    f"got {sh.INTERFACE_VERSION}. Update the staged scion_harness.py."
)

AGENT_DIR = "~/.pi/agent"
PI_AUTH_FILE = f"{AGENT_DIR}/auth.json"
PI_SETTINGS_FILE = f"{AGENT_DIR}/settings.json"
PI_MCP_FILE = f"{AGENT_DIR}/mcp.json"
PI_INSTRUCTIONS_FILE = f"{AGENT_DIR}/AGENTS.md"
PI_SYSTEM_PROMPT_FILE = f"{AGENT_DIR}/APPEND_SYSTEM.md"

PROJECT_TRUST_ENV = "SCION_PI_PROJECT_TRUST"
PROVIDER_ENV = "SCION_PI_PROVIDER"
SETTINGS_ENV = "SCION_PI_SETTINGS"
TRUST_VALUES = ("never", "ask", "always")
DEFAULT_PROJECT_TRUST = "never"

# Defaults applied only where the settings file does not already set a key.
DEFAULT_SETTINGS: dict[str, Any] = {
    "quietStartup": True,
    "enableInstallTelemetry": False,
}

VALID_AUTH_TYPES = ("api-key", "auth-file")
_TIER_NAMES = frozenset({"small", "medium", "large", "extra-large", "s", "m", "l", "xl"})
# pi's thinking levels, as accepted in a ":<level>" model suffix
# (VALID_THINKING_LEVELS in pi's packages/coding-agent/src/cli/args.ts).
# _THINKING_LEVELS_PI_VERSION is checked against Dockerfile's PI_VERSION by
# provision_test.py so a pi version bump has to re-check this list.
_THINKING_LEVELS_PI_VERSION = "1.6.1"
_THINKING_LEVELS = frozenset({"off", "minimal", "low", "medium", "high", "xhigh", "max"})
_PROVIDER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_CREDENTIAL_KEY_RE = re.compile(
    r"(api[_-]?key|secret|passw|credential|authoriz|bearer|token$|^(key|pat)$|[_-]key$)",
    re.IGNORECASE,
)
# camelCase names ending in Key (e.g. secretKey) without matching "monkey".
_CAMEL_KEY_RE = re.compile(r"[a-z0-9]Key$")

# Provider variables mirror config.yaml's auth.types.api-key.required_env.
# Fork (jpcosec): DeepSeek only. With upstream's list, Anthropic came first and a
# DEEPSEEK_API_KEY project secret was sent to Anthropic (see 1318fb842).
API_KEY_VARS = [
    "DEEPSEEK_API_KEY",
]

AUTH = sh.AuthSpec(
    harness="pi",
    methods=[
        sh.env_method(
            "api-key",
            any_of=API_KEY_VARS,
            hint="set DEEPSEEK_API_KEY (project secret)",
        ),
        sh.file_method("auth-file", path=PI_AUTH_FILE, secret_key="PI_AUTH"),
    ],
)


# ---------------------------------------------------------------------------
# Auth file
# ---------------------------------------------------------------------------


@contextlib.contextmanager
def _private_umask():
    """Create files 0600 from the start (no world-readable window before chmod)."""
    old = os.umask(0o077)
    try:
        yield
    finally:
        os.umask(old)


def _write_auth_file(ctx: sh.ProvisionContext) -> bool:
    """Write ~/.pi/agent/auth.json from the staged PI_AUTH secret.

    Returns True if the file was written. An existing file is kept (and its
    mode tightened) because pi refreshes OAuth tokens in place.
    """
    if "PI_AUTH" not in ctx.file_secret_files:
        return False
    content = ctx.read_file_secret("PI_AUTH")
    if not content.strip():
        raise sh.ProvisionError("PI_AUTH secret is empty")
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError as exc:
        # Report only the parser's position, never the secret text.
        raise sh.ProvisionError(
            f"PI_AUTH secret is not valid JSON (line {exc.lineno}, column {exc.colno})"
        ) from None
    if not isinstance(parsed, dict):
        raise sh.ProvisionError("PI_AUTH secret must be a JSON object")
    target = sh.expand_path(PI_AUTH_FILE)
    if os.path.exists(target):
        os.chmod(target, 0o600)
        ctx.info(f"{target} already exists; kept (delete it to apply the staged PI_AUTH secret)")
        return False
    with _private_umask():
        sh.atomic_write_text(target, content + "\n", mode=0o600)
    return True


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


def _load_json_object(path: str, what: str) -> dict[str, Any]:
    """Load a JSON object; {} if the file is absent. Raises on malformed input."""
    if not os.path.exists(path):
        return {}
    try:
        data = sh.load_json(path)
    except (OSError, ValueError) as exc:
        raise sh.ProvisionError(f"{what} {path} is not valid JSON: {exc}") from None
    if not isinstance(data, dict):
        raise sh.ProvisionError(f"{what} {path} must be a JSON object")
    return data


def _deep_merge(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    for key, value in overlay.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _deep_merge(base[key], value)
        else:
            base[key] = copy.deepcopy(value)
    return base


def _credential_paths(value: Any, prefix: str = "") -> list[str]:
    """Return dotted paths of keys that look like credentials (names only)."""
    found: list[str] = []
    if isinstance(value, dict):
        for k, v in value.items():
            path = f"{prefix}.{k}" if prefix else str(k)
            if _CREDENTIAL_KEY_RE.search(str(k)) or _CAMEL_KEY_RE.search(str(k)):
                found.append(path)
            else:
                found.extend(_credential_paths(v, path))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            found.extend(_credential_paths(v, f"{prefix}[{i}]"))
    return found


def _env_settings_overlay() -> dict[str, Any]:
    raw = os.environ.get(SETTINGS_ENV, "").strip()
    if not raw:
        return {}
    try:
        overlay = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise sh.ProvisionError(
            f"{SETTINGS_ENV} is not valid JSON (line {exc.lineno}, column {exc.colno})"
        ) from None
    if not isinstance(overlay, dict):
        raise sh.ProvisionError(f"{SETTINGS_ENV} must be a JSON object")
    bad = _credential_paths(overlay)
    if bad:
        raise sh.ProvisionError(
            f"{SETTINGS_ENV} must not carry credentials; rejected keys: {', '.join(sorted(bad))}. "
            "Use a provider API-key variable or the auth-file secret instead"
        )
    return overlay


def _validate_trust(value: Any, source: str) -> str:
    text = str(value).strip().lower() if isinstance(value, str) else ""
    if text not in TRUST_VALUES:
        raise sh.ProvisionError(
            f"{source}: invalid project trust {value!r}; valid values are: {', '.join(TRUST_VALUES)}"
        )
    return text


def effective_project_trust() -> str:
    raw = os.environ.get(PROJECT_TRUST_ENV, "").strip()
    if not raw:
        return DEFAULT_PROJECT_TRUST
    return _validate_trust(raw, PROJECT_TRUST_ENV)


def _is_concrete_model(raw: str) -> bool:
    return bool(raw) and raw.lower() not in _TIER_NAMES


def _strip_thinking(model_id: str) -> str:
    """model_id without a trailing pi thinking-level suffix (":high").

    Mirrors pi's own split: only the text after the last colon is checked,
    case-sensitively, against the thinking levels. Any other colon is part
    of the ID (ollama qwen3:8b, a Bedrock -v2:0 version, an OpenRouter :free
    variant) and is kept.
    """
    base, sep, suffix = model_id.rpartition(":")
    return base if sep and suffix in _THINKING_LEVELS else model_id


def _model_settings(ctx: sh.ProvisionContext) -> dict[str, str]:
    """defaultProvider/defaultModel from SCION_PI_PROVIDER and a concrete SCION_MODEL.

    The host resolves a size alias (small/medium/large/extra-large) through
    config.yaml's model_aliases before SCION_MODEL reaches the container
    (and re-resolves an alias injected through the env), so a "medium" agent
    arrives here as SCION_MODEL=anthropic/sonnet and that is written as
    defaultProvider=anthropic, defaultModel=sonnet, even though the alias
    value is a pi --model pattern rather than an exact model ID. Only an
    unresolved tier name that reaches this point is skipped. A trailing pi
    thinking-level suffix (":high") is not written, since defaultModel is a
    model ID; every other colon in the ID is kept (see _strip_thinking).

    Scion prepends --model <resolved value> to pi's command whenever the
    agent has an effective model: the Hub-resolved model, a SCION_MODEL in
    the start request or the settings harness-config env, or the
    configuration's model (resolveEffectiveModel in pkg/agent/run.go). pi
    then starts on that model rather than the defaultModel startup setting
    (a provider/id value also overrides defaultProvider). When pi starts
    without --model (no effective model, for example SCION_MODEL set only in
    a harness-config directory's config.yaml env:, which the effective model
    does not read), the values written here are what pi starts with. A
    template cannot set SCION_MODEL: SCION_* keys in a template's env: are
    ignored with a warning.
    """
    out: dict[str, str] = {}
    provider = os.environ.get(PROVIDER_ENV, "").strip()
    if provider:
        if not _PROVIDER_RE.match(provider):
            raise sh.ProvisionError(f"{PROVIDER_ENV}: invalid provider name {provider!r}")
        out["defaultProvider"] = provider
    raw = os.environ.get("SCION_MODEL", "").strip()
    if _is_concrete_model(raw):
        model = sh.resolve_model(ctx)
        prov, sep, model_id = model.partition("/")
        if sep and prov and model_id:
            out.setdefault("defaultProvider", prov)
            out["defaultModel"] = _strip_thinking(model_id)
        else:
            out["defaultModel"] = _strip_thinking(model)
    return out


def _write_settings(ctx: sh.ProvisionContext) -> dict[str, Any]:
    path = sh.expand_path(PI_SETTINGS_FILE)
    settings = _load_json_object(path, "pi settings")

    for key, value in DEFAULT_SETTINGS.items():
        settings.setdefault(key, copy.deepcopy(value))

    overlay = _env_settings_overlay()
    if "defaultProjectTrust" in overlay:
        print(
            f"pi provision: warning: {SETTINGS_ENV} cannot set defaultProjectTrust; "
            f"use {PROJECT_TRUST_ENV}",
            file=sys.stderr,
        )
        del overlay["defaultProjectTrust"]
    _deep_merge(settings, overlay)
    settings.update(_model_settings(ctx))

    # The policy is recomputed on every start from the env alone (default
    # "never"): a value persisted by an earlier run, a hand edit or the overlay
    # can neither keep trust raised nor raise it. The bridge extension enforces
    # the same value above pi's saved trust.json decisions.
    settings["defaultProjectTrust"] = effective_project_trust()

    sh.atomic_write_json(path, settings)
    return settings


# ---------------------------------------------------------------------------
# MCP translation
# ---------------------------------------------------------------------------

_MCP_NAME_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def _translate_mcp_server(name: str, spec: dict[str, Any]) -> dict[str, Any] | None:
    """Translate a universal MCPServerConfig into pi's mcp.json entry.

    pi supports stdio and streamable HTTP only; SSE is rejected by pi and is
    skipped here with a warning. Returns None for unusable entries.
    """
    if not _MCP_NAME_RE.match(name):
        print(f"pi provision: mcp server {name!r}: pi allows only letters, digits, '_' and '-' in names", file=sys.stderr)
        return None
    transport = (spec.get("transport") or "").strip()

    if transport == "stdio":
        cmd = spec.get("command")
        if not isinstance(cmd, str) or not cmd:
            print(f"pi provision: mcp server {name!r}: stdio transport missing command", file=sys.stderr)
            return None
        out: dict[str, Any] = {"command": cmd}
        args = spec.get("args")
        if isinstance(args, list) and args:
            out["args"] = [str(a) for a in args]
        env = spec.get("env")
        if isinstance(env, dict) and env:
            out["env"] = {str(k): str(v) for k, v in env.items()}
        return out

    if transport == "streamable-http":
        url = spec.get("url")
        if not isinstance(url, str) or not url:
            print(f"pi provision: mcp server {name!r}: streamable-http transport missing url", file=sys.stderr)
            return None
        out = {"url": url}
        headers = spec.get("headers")
        if isinstance(headers, dict) and headers:
            out["headers"] = {str(k): str(v) for k, v in headers.items()}
        return out

    if transport == "sse":
        print(f"pi provision: warning: mcp server {name!r}: pi does not support the SSE transport; skipped", file=sys.stderr)
        return None

    print(f"pi provision: mcp server {name!r}: unsupported transport {transport!r}", file=sys.stderr)
    return None


def _write_mcp_config(servers: dict[str, Any]) -> None:
    path = sh.expand_path(PI_MCP_FILE)
    try:
        config = _load_json_object(path, "pi mcp config")
    except sh.ProvisionError as exc:
        raise OSError(str(exc)) from None
    block = config.get("mcpServers")
    if not isinstance(block, dict):
        block = {}
    block.update(servers)
    config["mcpServers"] = block
    # Entries can carry env/headers tokens, so the file is owner-only.
    with _private_umask():
        sh.atomic_write_json(path, config)


# ---------------------------------------------------------------------------
# Agent Plugins (hub.agent_plugins)
# ---------------------------------------------------------------------------
#
# pi has no command that installs a local plugin bundle, so Scion writes a
# staged Agent Plugins bundle's two components into pi's own locations
# (checked against pi 1.6.1):
#
#   * skills: each skills/<skill>/ of the bundle is copied to
#     ~/.pi/agent/skills/<plugin>/<skill>/ (config.yaml skills_dir), where pi
#     discovers SKILL.md recursively. The installed SKILL.md's frontmatter
#     name becomes "<plugin>:<skill>", the namespaced name claude gives the
#     same skill. pi's Agent Skills validator flags the ":" as a warning but
#     loads the skill (core/skills.js); the warning is hidden by quietStartup.
#   * MCP servers: the Go-validated plugins.json mcp.servers are written to
#     ~/.pi/agent/mcp.json as "<plugin>-<server>". pi's built-in mcp extension
#     (builtin:mcp, pi >= 0.99.0) reads that file and starts the servers.
#     stdio servers run from Scion's bundle copy in
#     ~/.scion/agent-plugins/bundles/<plugin>/, the plugin root.
#
# Nothing else in a bundle is installed: pi is not pointed at the bundle as a
# pi package, so its extensions/, prompts/, themes/ and the like are never
# loaded (each one a bundle ships is warned about at install).
#
# Scion removes only what it wrote: every installed file is recorded with its
# sha256 in the plugin's native_ref (state-pi.json) and in a marker file in
# the plugin dir; removal deletes only recorded files whose content is
# unchanged, and only mcp.json entries whose command/url part is still the one
# Scion wrote (pi's /mcp may change enabled and exposure). Symlinks are never
# followed: every read or delete below the plugin dir is fd-relative with
# O_NOFOLLOW.

PI_PLUGINS_MIN_VERSION = (0, 99, 0)  # built-in MCP support (pi CHANGELOG 0.99.0)
DEFAULT_SKILLS_DIR = ".pi/agent/skills"
PLUGIN_MARKER = ".scion-agent-plugin.json"
SKILL_FILE = "SKILL.md"

# Bundle root entries pi never gets from an Agent Plugins install. A root
# SKILL.md is a dual-packaged bundle for skills-only harnesses; Agent Plugins
# skills live under skills/. The others are harness-specific components
# (pi package resources, claude plugin parts) that would bypass Scion's
# validation.
PI_IGNORED_BUNDLE_PATHS = (
    "SKILL.md", ".mcp.json", ".lsp.json", ".pi", ".claude-plugin", "agents",
    "commands", "extensions", "hooks", "monitors", "output-styles", "prompts",
    "settings.json", "themes", "workflows",
)

# mcp.json keys pi's /mcp may change in place; the rest is what Scion wrote.
_MCP_USER_KEYS = frozenset({"enabled", "exposure", "toolExposure", "timeout", "description"})
_PLUGIN_PLACEHOLDER_RE = re.compile(r"\$\{PLUGIN_(ROOT|DATA)\}")
_FRONTMATTER_NAME_RE = re.compile(r"name\s*:")

_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
_FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)


class McpServerSkipped(Exception):
    """A plugin MCP server pi cannot run as the spec defines it."""


def pi_literal(value: str) -> str:
    """value escaped so pi's config-value resolution gives it back unchanged.

    pi resolves env and header values (core/resolve-config-value.js): $VAR and
    ${VAR} read the environment and a leading "!" runs a shell command. The
    spec requires those values to stay literal, so "$" becomes "$$" and a
    leading "!" becomes "$!", pi's escapes for a literal "$" and "!".
    """
    out = value.replace("$", "$$")
    if out.startswith("!"):
        out = "$" + out
    return out


def _expand_plugin_placeholders(value: str, root: str, data: str) -> str:
    """Single-pass expansion of ${PLUGIN_ROOT}/${PLUGIN_DATA} (spec 9.2)."""
    return _PLUGIN_PLACEHOLDER_RE.sub(lambda m: root if m.group(1) == "ROOT" else data, value)


def _home_like(value: str) -> bool:
    """pi expands "~" and a leading "~/" in command, args and cwd."""
    return value == "~" or value.startswith("~/")


def pi_mcp_server_name(plugin: str, server: str) -> str:
    """The mcp.json name of a plugin server: "<plugin>-<server>", with every
    character pi does not allow in a server name replaced by "-"."""
    return re.sub(r"[^A-Za-z0-9_-]", "-", f"{plugin}-{server}")


def _mcp_key(name: str) -> str:
    """pi treats server names that differ only in "-" and "_" as one."""
    return name.replace("-", "_")


def _mcp_core(entry: Any) -> Any:
    if not isinstance(entry, dict):
        return entry
    return {k: v for k, v in entry.items() if k not in _MCP_USER_KEYS}


def translate_plugin_mcp_server(server: dict[str, Any], root: str, data: str) -> dict[str, Any]:
    """One Go-validated plugin MCP server as a pi mcp.json entry.

    stdio: "./" commands and cwd resolve against the plugin root (the cwd
    defaults to it, spec 7.2.1); ${PLUGIN_ROOT}/${PLUGIN_DATA} are expanded in
    args, env and cwd, and PLUGIN_ROOT/PLUGIN_DATA are set last in env
    (spec 9.1). streamable-http keeps url and headers. Env and header values
    are escaped with pi_literal. Raises McpServerSkipped for sse, which pi
    rejects, and for a "~" pi would expand in command or args.
    """
    typ = server.get("type")
    if typ == "stdio":
        command = server.get("command")
        if not isinstance(command, str) or not command:
            raise McpServerSkipped("missing command")
        args = [
            _expand_plugin_placeholders(a, root, data)
            for a in (server.get("args") or []) if isinstance(a, str)
        ]
        env = {
            k: v for k, v in (server.get("env") or {}).items()
            if isinstance(k, str) and isinstance(v, str)
        }
        if command.startswith("./"):
            command = f"{root}/{command[2:]}"
        if _home_like(command) or any(_home_like(a) for a in args):
            raise McpServerSkipped("pi would expand a leading ~ in its command or args")
        cwd = server.get("cwd")
        if not isinstance(cwd, str) or not cwd:
            out_cwd = root
        elif cwd.startswith("./"):
            rest = cwd[2:].rstrip("/")
            out_cwd = f"{root}/{rest}" if rest else root
        else:
            out_cwd = _expand_plugin_placeholders(cwd, root, data)
        out_env = {k: _expand_plugin_placeholders(v, root, data) for k, v in env.items()}
        out_env.pop("PLUGIN_ROOT", None)
        out_env.pop("PLUGIN_DATA", None)
        out_env["PLUGIN_ROOT"] = root
        out_env["PLUGIN_DATA"] = data
        out: dict[str, Any] = {"type": "stdio", "command": command}
        if args:
            out["args"] = args
        out["cwd"] = out_cwd
        out["env"] = {k: pi_literal(v) for k, v in out_env.items()}
        return out
    if typ == "streamable-http":
        url = server.get("url")
        if not isinstance(url, str) or not url:
            raise McpServerSkipped("missing url")
        out = {"type": "streamable-http", "url": url}
        headers = {
            k: pi_literal(v) for k, v in (server.get("headers") or {}).items()
            if isinstance(k, str) and isinstance(v, str)
        }
        if headers:
            out["headers"] = headers
        return out
    if typ == "sse":
        raise McpServerSkipped("pi does not support the sse transport")
    raise McpServerSkipped(f"unsupported type {typ!r}")


def namespace_skill_md(data: bytes, name: str) -> bytes | None:
    """SKILL.md with its frontmatter name set to name, or None when the file
    has no frontmatter block (or is not UTF-8) and is installed unchanged.
    A top-level name key (and its indented continuation lines) is dropped
    and name is written as the first frontmatter line."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    bom = text.startswith("﻿")
    if bom:
        text = text[1:]
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].rstrip("\r\n") != "---":
        return None
    end = next((i for i in range(1, len(lines)) if lines[i].rstrip("\r\n") == "---"), None)
    if end is None:
        return None
    eol = lines[0][3:] or "\n"
    kept: list[str] = []
    dropping = False
    for line in lines[1:end]:
        if dropping and line[:1] in (" ", "\t"):
            continue
        dropping = bool(_FRONTMATTER_NAME_RE.match(line))
        if not dropping:
            kept.append(line)
    out = [lines[0], f"name: {json.dumps(name)}{eol}", *kept, *lines[end:]]
    return (("﻿" if bom else "") + "".join(out)).encode("utf-8")


def _safe_rel(rel: Any) -> bool:
    """A recorded relative path that can be joined below the plugin dir."""
    return (
        isinstance(rel, str) and bool(rel) and "\x00" not in rel
        and not os.path.isabs(rel) and os.path.normpath(rel) == rel
        and rel != "." and ".." not in rel.split(os.sep)
    )


def _open_parent(root_fd: int, rel: str) -> tuple[int, str] | None:
    """(fd of rel's parent, last component), never through a symlink."""
    parts = rel.split(os.sep)
    fd = os.dup(root_fd)
    try:
        for part in parts[:-1]:
            nfd = os.open(part, _DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = nfd
    except OSError:
        os.close(fd)
        return None
    return fd, parts[-1]


def _read_at(dir_fd: int, name: str) -> bytes | None:
    """Content of the regular file name in dir_fd, never through a symlink."""
    try:
        fd = os.open(name, _FILE_FLAGS, dir_fd=dir_fd)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        chunks = []
        while True:
            chunk = os.read(fd, 1 << 20)
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks)
    except OSError:
        return None
    finally:
        os.close(fd)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _walk_dir_fd(root_fd: int, prefix: str = "") -> tuple[list[str], list[str]]:
    """(non-directory entries, directories) below root_fd as relative paths;
    a symlink is listed as a non-directory and never followed."""
    files: list[str] = []
    dirs: list[str] = []
    try:
        names = sorted(os.listdir(root_fd))
    except OSError:
        return files, dirs
    for n in names:
        rel = f"{prefix}{n}"
        try:
            st = os.stat(n, dir_fd=root_fd, follow_symlinks=False)
        except OSError:
            continue
        if stat.S_ISDIR(st.st_mode):
            dirs.append(rel)
            try:
                sub = os.open(n, _DIR_FLAGS, dir_fd=root_fd)
            except OSError:
                files.append(rel)
                continue
            try:
                f2, d2 = _walk_dir_fd(sub, rel + os.sep)
            finally:
                os.close(sub)
            files.extend(f2)
            dirs.extend(d2)
        else:
            files.append(rel)
    return files, dirs


class PiPluginInstaller(sh.PluginInstaller):
    """Installs Agent Plugins into pi's skills dir and mcp.json (see above)."""

    harness = "pi"
    cli = "pi"
    min_version = PI_PLUGINS_MIN_VERSION

    def __init__(self, ctx: sh.ProvisionContext, pi_version: str | None = None):
        self.ctx = ctx
        skills_rel = str(ctx.harness_config.get("skills_dir") or DEFAULT_SKILLS_DIR)
        self.skills_root = os.path.join(ctx.home, skills_rel)
        self.data_root = os.path.join(sh.agent_plugins_dir(), "data")
        self.bundles_root = os.path.join(sh.agent_plugins_dir(), "bundles")
        self.mcp_path = sh.expand_path(PI_MCP_FILE)
        self._pi_version = pi_version
        # What Scion had recorded at the start of this provision. install
        # judges an existing plugin dir against it: reconcile may already have
        # dropped the record (after an uninstall) by the time install runs.
        self.refs: dict[str, dict[str, Any]] = {}
        path = os.path.join(sh.agent_plugins_dir(), f"state-{self.harness}.json")
        try:
            if os.path.isfile(path) and not os.path.islink(path):
                doc = sh.load_json(path)
                plugins = doc.get("plugins") if isinstance(doc, dict) else None
                for n, rec in (plugins or {}).items():
                    if isinstance(rec, dict) and isinstance(rec.get("native_ref"), dict):
                        self.refs[n] = rec["native_ref"]
        except (OSError, ValueError):
            pass  # reconcile warns about an unreadable state file

    # --- paths and version -----------------------------------------------

    def target(self, name: str) -> str:
        return os.path.join(self.skills_root, name)

    def data_dir(self, name: str) -> str:
        return os.path.join(self.data_root, name)

    def detect_version(self) -> tuple[int, int, int] | None:
        if self._pi_version is not None:
            return sh.parse_semver(self._pi_version)
        proc = sh.run_cli(["pi", "--version"], timeout=self.cli_timeout(sh.AGENT_PLUGIN_VERSION_TIMEOUT))
        if proc.returncode != 0:
            return None
        return sh.parse_semver((proc.stdout or "") + " " + (proc.stderr or ""))

    # --- mcp.json ----------------------------------------------------------

    def _load_mcp(self) -> dict[str, Any]:
        if os.path.islink(self.mcp_path):
            raise sh.PluginInstallError(f"{self.mcp_path} is a symlink; not following it")
        try:
            return _load_json_object(self.mcp_path, "pi mcp config")
        except sh.ProvisionError as exc:
            raise sh.PluginInstallError(str(exc)) from None

    def _save_mcp(self, doc: dict[str, Any]) -> None:
        with _private_umask():
            sh.atomic_write_json(self.mcp_path, doc)

    def _translate(self, plugin: sh.AgentPlugin, root: str, data: str) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        keys: set[str] = set()
        for server in sorted(plugin.mcp_servers or {}):
            try:
                entry = translate_plugin_mcp_server(plugin.mcp_servers[server], root, data)
            except McpServerSkipped as exc:
                self.ctx.warn(f"agent plugin {plugin.name}: mcp server {server} skipped for pi: {exc}")
                continue
            name = pi_mcp_server_name(plugin.name, server)
            if _mcp_key(name) in keys:
                self.ctx.warn(
                    f"agent plugin {plugin.name}: mcp server {server} skipped for pi: "
                    f"its pi name {name} clashes with another server of the plugin"
                )
                continue
            keys.add(_mcp_key(name))
            out[name] = entry
        return out

    def _drop_foreign_clashes(
        self, plugin: sh.AgentPlugin, servers: dict[str, dict[str, Any]], block: dict[str, Any]
    ) -> dict[str, dict[str, Any]]:
        """servers without those whose name pi would confuse with an mcp.json
        entry Scion did not install for this plugin."""
        own = set((self.refs.get(plugin.name) or {}).get("mcp") or {})
        out: dict[str, dict[str, Any]] = {}
        for name, entry in servers.items():
            clash = next(
                (e for e in block if _mcp_key(e) == _mcp_key(name) and e not in own), None
            )
            if clash is not None:
                self.ctx.warn(
                    f"agent plugin {plugin.name}: mcp server {name} skipped for pi: "
                    f"{self.mcp_path} already has a server named {clash} that Scion did not install for this plugin"
                )
                continue
            out[name] = entry
        return out

    def _remove_mcp(self, name: str, recorded: dict[str, Any]) -> None:
        doc = self._load_mcp()
        block = doc.get("mcpServers")
        if not isinstance(block, dict):
            return
        changed = False
        for server, entry in recorded.items():
            if server not in block:
                continue
            if _mcp_core(block[server]) != _mcp_core(entry):
                self.ctx.warn(
                    f"agent plugin {name}: mcp server {server} kept in {self.mcp_path}: it was changed after Scion wrote it"
                )
                continue
            del block[server]
            changed = True
        if changed:
            self._save_mcp(doc)

    # --- skills --------------------------------------------------------------

    def _warn_unsupported(self, plugin: sh.AgentPlugin, bundle_dir: str) -> None:
        for rel in PI_IGNORED_BUNDLE_PATHS:
            if os.path.lexists(os.path.join(bundle_dir, rel)):
                self.ctx.warn(
                    f"agent plugin {plugin.name}: ignored {rel} in bundle (pi installs only skills/ and the MCP servers)"
                )
        ext = plugin.raw.get("extensions")
        if isinstance(ext, dict) and ext:
            self.ctx.warn(
                f"agent plugin {plugin.name}: manifest extensions ignored for pi: {', '.join(sorted(map(str, ext)))}"
            )
        mcp = plugin.raw.get("mcp")
        invalid = mcp.get("invalid") if isinstance(mcp, dict) else None
        for diag in invalid if isinstance(invalid, list) else []:
            msg = diag.get("message") if isinstance(diag, dict) else None
            if isinstance(msg, str) and msg:
                self.ctx.warn(f"agent plugin {plugin.name}: {msg}")

    def _copy_skills(self, plugin: sh.AgentPlugin, bundle_dir: str, dest: str) -> tuple[dict[str, str], list[str]]:
        """Copy the plugin's skills into dest (a fresh private dir). Returns
        (files: rel -> sha256 of what was written, dirs)."""
        files: dict[str, str] = {}
        dirs: list[str] = []
        src_root = os.path.join(bundle_dir, "skills")
        if os.path.islink(src_root) or not os.path.isdir(src_root):
            return files, dirs
        root_fd = os.open(src_root, _DIR_FLAGS)
        try:
            for skill in sorted(set(plugin.skills)):
                if not sh.valid_agent_plugin_name(skill) or not _safe_rel(skill) or os.sep in skill:
                    self.ctx.warn(f"agent plugin {plugin.name}: skill {skill!r} skipped for pi: invalid name")
                    continue
                try:
                    skill_fd = os.open(skill, _DIR_FLAGS, dir_fd=root_fd)
                except OSError:
                    self.ctx.warn(f"agent plugin {plugin.name}: skill {skill} skipped for pi: not a directory")
                    continue
                try:
                    if _read_at(skill_fd, SKILL_FILE) is None:
                        self.ctx.warn(f"agent plugin {plugin.name}: skill {skill} skipped for pi: no {SKILL_FILE}")
                        continue
                    entries, subdirs = _walk_dir_fd(skill_fd)
                    os.mkdir(os.path.join(dest, skill), 0o755)
                    dirs.append(skill)
                    for d in subdirs:
                        os.mkdir(os.path.join(dest, skill, d), 0o755)
                        dirs.append(os.path.join(skill, d))
                    for rel in entries:
                        parent = _open_parent(skill_fd, rel)
                        data = None
                        mode = 0o644
                        if parent is not None:
                            pfd, last = parent
                            try:
                                st = os.stat(last, dir_fd=pfd, follow_symlinks=False)
                                if stat.S_ISREG(st.st_mode):
                                    data = _read_at(pfd, last)
                                    if st.st_mode & 0o111:
                                        mode = 0o755
                            except OSError:
                                data = None
                            finally:
                                os.close(pfd)
                        if data is None:
                            self.ctx.warn(
                                f"agent plugin {plugin.name}: skipped skills/{skill}/{rel} for pi "
                                "(symlink or special file, not followed)"
                            )
                            continue
                        if rel == SKILL_FILE:
                            renamed = namespace_skill_md(data, f"{plugin.name}:{skill}")
                            if renamed is None:
                                self.ctx.warn(
                                    f"agent plugin {plugin.name}: skill {skill} has no frontmatter; "
                                    "installed for pi without the namespaced name"
                                )
                            else:
                                data = renamed
                        out_rel = os.path.join(skill, rel)
                        fd = os.open(
                            os.path.join(dest, out_rel),
                            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0),
                            mode,
                        )
                        try:
                            view = memoryview(data)
                            while view:
                                view = view[os.write(fd, view):]
                            os.fchmod(fd, mode)
                        finally:
                            os.close(fd)
                        files[out_rel] = _sha256(data)
                finally:
                    os.close(skill_fd)
        finally:
            os.close(root_fd)
        return files, dirs

    def _marker_ref(self, target: str) -> dict[str, Any] | None:
        """The ref recorded in target's marker file, or None."""
        try:
            fd = os.open(target, _DIR_FLAGS)
        except OSError:
            return None
        try:
            data = _read_at(fd, PLUGIN_MARKER)
        finally:
            os.close(fd)
        if data is None:
            return None
        try:
            doc = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None
        return doc if isinstance(doc, dict) and isinstance(doc.get("files"), dict) else None

    def _foreign_entries(self, target: str, ref: dict[str, Any]) -> list[str] | None:
        """Entries in target that are not unchanged files Scion wrote (or its
        dirs and marker); None when target is not a real directory."""
        try:
            fd = os.open(target, _DIR_FLAGS)
        except OSError:
            return None
        try:
            entries, subdirs = _walk_dir_fd(fd)
            files = ref.get("files") if isinstance(ref.get("files"), dict) else {}
            dirs = set(d for d in (ref.get("dirs") or []) if isinstance(d, str))
            foreign = [d for d in subdirs if d not in dirs]
            for rel in entries:
                if rel == PLUGIN_MARKER:
                    continue
                want = files.get(rel)
                parent = _open_parent(fd, rel) if want else None
                if parent is None:
                    foreign.append(rel)
                    continue
                pfd, last = parent
                try:
                    data = _read_at(pfd, last)
                finally:
                    os.close(pfd)
                if data is None or _sha256(data) != want:
                    foreign.append(rel)
            return sorted(foreign)
        finally:
            os.close(fd)

    def _remove_ours(self, target: str, ref: dict[str, Any]) -> list[str]:
        """Delete recorded files whose content is unchanged, the marker and
        recorded dirs that end up empty. Returns what was left behind."""
        try:
            fd = os.open(target, _DIR_FLAGS)
        except OSError:
            return []
        try:
            files = ref.get("files") if isinstance(ref.get("files"), dict) else {}
            for rel, want in files.items():
                if not _safe_rel(rel):
                    continue
                parent = _open_parent(fd, rel)
                if parent is None:
                    continue
                pfd, last = parent
                try:
                    data = _read_at(pfd, last)
                    if data is not None and _sha256(data) == want:
                        os.unlink(last, dir_fd=pfd)
                except OSError:
                    pass
                finally:
                    os.close(pfd)
            if _read_at(fd, PLUGIN_MARKER) is not None:
                with contextlib.suppress(OSError):
                    os.unlink(PLUGIN_MARKER, dir_fd=fd)
            dirs = [d for d in (ref.get("dirs") or []) if _safe_rel(d)]
            for rel in sorted(dirs, key=lambda d: d.count(os.sep), reverse=True):
                parent = _open_parent(fd, rel)
                if parent is None:
                    continue
                pfd, last = parent
                try:
                    os.rmdir(last, dir_fd=pfd)
                except OSError:
                    pass
                finally:
                    os.close(pfd)
            left, subdirs = _walk_dir_fd(fd)
        finally:
            os.close(fd)
        if not left and not subdirs:
            with contextlib.suppress(OSError):
                os.rmdir(target)
        return left

    def _ensure_skills_root(self) -> None:
        if os.path.islink(self.skills_root):
            raise sh.PluginInstallError(f"{self.skills_root} is a symlink; not following it")
        os.makedirs(self.skills_root, exist_ok=True)

    def _clear_previous(self, name: str, target: str) -> None:
        """Remove an earlier install of name in target, or refuse to touch a
        directory Scion did not write."""
        if not os.path.lexists(target):
            return
        if os.path.islink(target) or not os.path.isdir(target):
            raise sh.PluginInstallError(f"{target} exists and was not installed by Scion")
        ref = self.refs.get(name) or self._marker_ref(target)
        if ref is None:
            raise sh.PluginInstallError(f"{target} exists and was not installed by Scion")
        foreign = self._foreign_entries(target, ref)
        if foreign:
            shown = ", ".join(foreign[:5]) + (" …" if len(foreign) > 5 else "")
            raise sh.PluginInstallError(
                f"plugin {name} not updated for pi: {target} holds files Scion did not write "
                f"or that were edited ({shown}); move them away to update"
            )
        self._remove_ours(target, ref)

    # --- PluginInstaller -----------------------------------------------------

    def install(self, plugin: sh.AgentPlugin, bundle_dir: str) -> dict[str, Any]:
        name = plugin.name
        if plugin.skills_dir_conflict:
            raise sh.PluginInstallError(
                f"plugin {name} not installed for pi: a skill named {name} is already installed in the skills dir"
            )
        root = os.path.abspath(bundle_dir)
        data = self.data_dir(name)
        self._warn_unsupported(plugin, root)
        servers = self._translate(plugin, root, data)
        doc = self._load_mcp() if servers else {}
        if servers:
            block = doc.get("mcpServers") if isinstance(doc.get("mcpServers"), dict) else {}
            servers = self._drop_foreign_clashes(plugin, servers, block)

        self._ensure_skills_root()
        target = self.target(name)
        self._clear_previous(name, target)
        tmp = tempfile.mkdtemp(prefix=f".{name}.tmp-", dir=self.skills_root)
        try:
            files, dirs = self._copy_skills(plugin, root, tmp)
            ref: dict[str, Any] = {"dir": target, "files": files, "dirs": dirs, "mcp": servers}
            if files:
                with open(os.path.join(tmp, PLUGIN_MARKER), "x", encoding="utf-8") as f:
                    json.dump({"plugin": name, "files": files, "dirs": dirs}, f, sort_keys=True)
                os.chmod(tmp, 0o755)
                os.rename(tmp, target)
            else:
                ref["dir"] = ""
        finally:
            if os.path.isdir(tmp):
                shutil.rmtree(tmp, ignore_errors=True)

        if servers:
            try:
                os.makedirs(data, mode=0o700, exist_ok=True)
                doc = self._load_mcp()
                block = doc.get("mcpServers")
                if not isinstance(block, dict):
                    block = {}
                for old in (self.refs.get(name) or {}).get("mcp") or {}:
                    if old in block and old not in servers:
                        block.pop(old, None)
                block.update(servers)
                doc["mcpServers"] = block
                self._save_mcp(doc)
            except (OSError, sh.PluginInstallError) as exc:
                if files:
                    self._remove_ours(target, ref)
                raise sh.PluginInstallError(f"cannot write {self.mcp_path}: {exc}") from None
        return ref

    def uninstall(self, name: str, native_ref: dict[str, Any]) -> None:
        servers = native_ref.get("mcp")
        if isinstance(servers, dict) and servers:
            self._remove_mcp(name, servers)
        if native_ref.get("files"):
            target = self.target(name)
            if os.path.islink(target):
                self.ctx.warn(f"agent plugin {name}: {target} is a symlink; left alone")
                return
            left = self._remove_ours(target, native_ref)
            if left:
                self.ctx.warn(
                    f"agent plugin {name}: kept {len(left)} file(s) in {target} that Scion did not write "
                    "or that were edited; delete the directory by hand if you want it gone"
                )

    def is_present(self, name: str, native_ref: dict[str, Any]) -> bool:
        files = native_ref.get("files")
        if files:
            if not isinstance(files, dict):
                return False
            try:
                fd = os.open(self.target(name), _DIR_FLAGS)
            except OSError:
                return False
            try:
                for rel in files:
                    if not _safe_rel(rel):
                        return False
                    parent = _open_parent(fd, rel)
                    if parent is None:
                        return False
                    pfd, last = parent
                    try:
                        st = os.stat(last, dir_fd=pfd, follow_symlinks=False)
                    except OSError:
                        return False
                    finally:
                        os.close(pfd)
                    if not stat.S_ISREG(st.st_mode):
                        return False
            finally:
                os.close(fd)
        servers = native_ref.get("mcp")
        if servers:
            if not isinstance(servers, dict):
                return False
            bundle = os.path.join(self.bundles_root, name)
            if os.path.islink(bundle) or not os.path.isdir(bundle) or not os.path.isdir(self.data_dir(name)):
                return False
            try:
                block = self._load_mcp().get("mcpServers")
            except sh.PluginInstallError:
                return False
            if not isinstance(block, dict) or any(s not in block for s in servers):
                return False
        return True


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------


def _write_system_prompt(ctx: sh.ProvisionContext) -> None:
    prompt = ctx.read_input_text("system-prompt.md")
    target = sh.expand_path(PI_SYSTEM_PROMPT_FILE)
    if not prompt.strip():
        # No system prompt this start: remove one an earlier start wrote, so a
        # stale prompt does not stay in effect.
        try:
            os.remove(target)
        except FileNotFoundError:
            return
        ctx.info(f"removed stale system prompt {target}")
        return
    sh.atomic_write_text(target, prompt)
    ctx.info(f"wrote system prompt to {target}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def provision(ctx: sh.ProvisionContext) -> None:
    explicit = ctx.explicit_type
    if explicit and explicit not in VALID_AUTH_TYPES:
        raise sh.ProvisionError(
            f"pi: unknown auth type {explicit!r}; valid types are: {', '.join(VALID_AUTH_TYPES)}"
        )
    resolved = ctx.select_auth(AUTH)

    extra: dict[str, Any] = {}
    if resolved.method == "auth-file":
        extra["auth_file_written"] = _write_auth_file(ctx)

    settings = _write_settings(ctx)

    instructions_target = sh.expand_path(PI_INSTRUCTIONS_FILE)
    os.makedirs(os.path.dirname(instructions_target), exist_ok=True)
    sh.project_instructions(ctx, instructions_target, system_prompt_mode="none")
    _write_system_prompt(ctx)
    sh.apply_mcp_translated(ctx, _translate_mcp_server, _write_mcp_config)

    # The container env (config.yaml env:) already sets PI_SKIP_VERSION_CHECK
    # and PI_TELEMETRY; repeating them here keeps them set if a project
    # override of env: drops the block. Container env still wins when set.
    # pi has no native OTel usage emitter (capabilities.telemetry.native_emitter
    # is "no"), so model calls and tokens are published from hooks via
    # scion-bridge.js's assistant message_end -> model-end events.
    env = {
        "PI_SKIP_VERSION_CHECK": "1",
        "PI_TELEMETRY": "0",
        "SCION_USAGE_SOURCE": "hooks",
    }
    ctx.write_outputs(resolved, env=env, extra=extra)

    ctx.info(f"method={resolved.method} project_trust={settings['defaultProjectTrust']}")

    # Last: install Agent Plugins into pi's skills dir and mcp.json.
    try:
        installer = PiPluginInstaller(ctx)
    except Exception as exc:  # noqa: BLE001 - never fail provisioning for plugins
        ctx.warn(f"agent plugins: reconcile failed: {exc}")
        return
    sh.reconcile_agent_plugins(ctx, installer)


if __name__ == "__main__":
    sh.run("pi", provision)
