"""Tests for hooks/pre-start-deskops.sh: how it picks the source of sldb and deskops.

A fake `uv` on PATH records its arguments and creates the tool entry points, so
the tests need no network and install nothing. Run: python3 -m unittest
hooks/pre_start_deskops_test.py (from the repo root).
"""

import os
import pathlib
import stat
import subprocess
import tempfile
import textwrap
import unittest

HOOK = pathlib.Path(__file__).with_name("pre-start-deskops.sh")

FAKE_UV = textwrap.dedent(
    """\
    #!/usr/bin/env bash
    printf '%s\\n' "$*" >> "$FAKE_UV_LOG"
    case "$1" in
      --version) echo "uv 0.0.0-fake" ;;
      tool)
        mkdir -p "$HOME/.local/bin"
        for t in sldb deskops; do
          printf '#!/bin/sh\\necho %s fake\\n' "$t" > "$HOME/.local/bin/$t"
          chmod +x "$HOME/.local/bin/$t"
        done ;;
      venv) mkdir -p "${@: -1}/bin"; touch "${@: -1}/bin/pytest" ;;
      run) echo test ;;
      python) echo /usr/bin/python3 ;;
    esac
    """
)


class PreStartDeskopsSourceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="hooktest-"))
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        uv = self.bin / "uv"
        uv.write_text(FAKE_UV)
        uv.chmod(uv.stat().st_mode | stat.S_IEXEC)
        self.log = self.tmp / "uv.log"
        self.ws = self.tmp / "ws"
        self.ws.mkdir()

    def tearDown(self):
        subprocess.run(["rm", "-rf", str(self.tmp)], check=False)

    def run_hook(self, **env):
        full = {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "HOME": str(self.home),
            "SCION_WORKSPACE": str(self.ws),
            "FAKE_UV_LOG": str(self.log),
            # Not root in tests, but never re-exec through runuser.
            "PRE_START_DESKOPS_AS_USER": "1",
        }
        full.update(env)
        return subprocess.run(["bash", str(HOOK)], env=full, capture_output=True, text=True)

    def uv_calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def make_checkouts(self):
        for name in ("sldb", "deskops"):
            (self.ws / name).mkdir()
            (self.ws / name / "pyproject.toml").write_text("[project]\nname='x'\n")

    def test_auto_without_checkouts_installs_from_git_at_main(self):
        proc = self.run_hook()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("tools source: git", proc.stdout)
        installs = [c for c in self.uv_calls() if c.startswith("tool install")]
        self.assertEqual(len(installs), 2)
        self.assertIn("git+https://github.com/jpcosec/sldb.git@main", installs[0])
        self.assertNotIn("--editable", installs[0])
        self.assertIn("git+https://github.com/jpcosec/deskops.git@main", installs[1])
        self.assertIn("--with structuredLanguageDB @ git+https://github.com/jpcosec/sldb.git@main", installs[1])

    def test_git_refs_and_urls_are_configurable(self):
        proc = self.run_hook(SLDB_REF="v1", DESKOPS_REF="abc123", SLDB_GIT_URL="https://example.com/s.git")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        joined = "\n".join(self.uv_calls())
        self.assertIn("git+https://example.com/s.git@v1", joined)
        self.assertIn("git+https://github.com/jpcosec/deskops.git@abc123", joined)

    def test_auto_with_checkouts_installs_editable_from_workspace(self):
        self.make_checkouts()
        proc = self.run_hook()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("tools source: workspace", proc.stdout)
        installs = [c for c in self.uv_calls() if c.startswith("tool install")]
        self.assertIn(f"--editable {self.ws}/sldb", installs[0])
        self.assertIn(f"--with-editable {self.ws}/sldb", installs[1])
        self.assertNotIn("git+", "\n".join(installs))

    def test_workspace_forced_without_checkouts_fails(self):
        proc = self.run_hook(DESKOPS_TOOLS_SOURCE="workspace")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("DESKOPS_TOOLS_SOURCE=workspace needs the SLDB_1 root", proc.stdout)
        self.assertEqual([c for c in self.uv_calls() if c.startswith("tool install")], [])

    def test_invalid_source_is_rejected(self):
        proc = self.run_hook(DESKOPS_TOOLS_SOURCE="bogus")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("must be auto, workspace or git", proc.stdout)

    def test_git_mode_test_venv_gets_sldb_extras_from_git(self):
        task = self.tmp / "task"
        task.mkdir()
        (task / "pyproject.toml").write_text("[project]\nname='t'\n")
        proc = self.run_hook(DESKOPS_DESK_ROOT=str(task))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        pip = [c for c in self.uv_calls() if c.startswith("pip install")]
        self.assertEqual(len(pip), 1)
        self.assertIn("structuredLanguageDB[mcp,code] @ git+https://github.com/jpcosec/sldb.git@main", pip[0])
        self.assertIn(f"-e {task}[test]", pip[0])


if __name__ == "__main__":
    unittest.main()
