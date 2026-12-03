"""Tests for harnesses/gemini/Gemini terminal title and headless behavior."""
from __future__ import annotations

import os
import pty
import re
import select
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

GEMINI_SCRIPT = Path(__file__).resolve().parent.parent / "harnesses" / "gemini" / "Gemini"
OSC0_RE = re.compile(rb"\x1b\]0;([^\x07]*)\x07")


def _make_fake_agy(tmpdir: Path, exit_code: int = 0) -> Path:
    fake = tmpdir / "fake-agy"
    fake.write_text(
        f"#!/bin/sh\n"
        f"printf 'ARGS:'\n"
        f"for a do printf ' [%s]' \"$a\"; done\n"
        f"printf '\\n'\n"
        f"exit {exit_code}\n",
        encoding="utf-8",
    )
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    return fake


def _run_in_pty(cmd: list[str], cwd: Path, env: dict[str, str]) -> tuple[int, bytes]:
    master, slave = pty.openpty()
    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd),
        env=env,
        stdin=slave,
        stdout=slave,
        stderr=slave,
        close_fds=True,
    )
    os.close(slave)
    chunks: list[bytes] = []
    try:
        while True:
            r, _, _ = select.select([master], [], [], 2.0)
            if not r:
                if proc.poll() is not None:
                    break
                continue
            try:
                data = os.read(master, 65536)
            except OSError:
                break
            if not data:
                break
            chunks.append(data)
        rc = proc.wait(timeout=5)
    finally:
        os.close(master)
    return rc, b"".join(chunks)


class GeminiWrapperTitleTests(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name)
        self.fake_agy = _make_fake_agy(self.root)
        self.base_env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("DESKRUN_REMOTE", "DESKRUN_SESSION", "GEMINI_MODEL")
        }
        self.base_env["AGY_BIN"] = str(self.fake_agy)

    def tearDown(self) -> None:
        self._td.cleanup()

    def _init_repo(self, name: str) -> Path:
        repo = self.root / name
        repo.mkdir()
        subprocess.run(
            ["git", "init", "-q"],
            cwd=str(repo),
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return repo

    def test_interactive_pty_in_git_repo_root_sets_and_restores_title(self) -> None:
        repo = self._init_repo("Lodestar")
        rc, out = _run_in_pty([str(GEMINI_SCRIPT)], cwd=repo, env=self.base_env)
        self.assertEqual(rc, 0)
        titles = [m.decode("utf-8") for m in OSC0_RE.findall(out)]
        self.assertEqual(titles, ["Gemini: Lodestar", ""])
        self.assertIn(b"[--model] [gemini-4-neon-high] [--dangerously-skip-permissions]", out)

    def test_interactive_pty_in_git_subdirectory_uses_repo_root_name(self) -> None:
        repo = self._init_repo("Lodestar")
        sub = repo / "bin" / "nested"
        sub.mkdir(parents=True)
        rc, out = _run_in_pty([str(GEMINI_SCRIPT)], cwd=sub, env=self.base_env)
        self.assertEqual(rc, 0)
        titles = [m.decode("utf-8") for m in OSC0_RE.findall(out)]
        self.assertEqual(titles, ["Gemini: Lodestar", ""])

    def test_interactive_pty_outside_git_uses_cwd_basename(self) -> None:
        plain = self.root / "ScratchBox"
        plain.mkdir()
        rc, out = _run_in_pty([str(GEMINI_SCRIPT)], cwd=plain, env=self.base_env)
        self.assertEqual(rc, 0)
        titles = [m.decode("utf-8") for m in OSC0_RE.findall(out)]
        self.assertEqual(titles, ["Gemini: ScratchBox", ""])

    def test_interactive_pty_preserves_nonzero_exit_and_restores_title(self) -> None:
        repo = self._init_repo("Lodestar")
        fail_agy = _make_fake_agy(self.root / "fail_bin" if False else self.root, exit_code=42)
        env = dict(self.base_env, AGY_BIN=str(fail_agy))
        rc, out = _run_in_pty([str(GEMINI_SCRIPT)], cwd=repo, env=env)
        self.assertEqual(rc, 42)
        titles = [m.decode("utf-8") for m in OSC0_RE.findall(out)]
        self.assertEqual(titles, ["Gemini: Lodestar", ""])

    def test_non_tty_stdout_never_emits_osc_title(self) -> None:
        repo = self._init_repo("Lodestar")
        res = subprocess.run(
            [str(GEMINI_SCRIPT), "-p", "hello"],
            cwd=str(repo),
            env=self.base_env,
            capture_output=True,
            check=True,
        )
        self.assertEqual(OSC0_RE.findall(res.stdout), [])
        self.assertEqual(OSC0_RE.findall(res.stderr), [])
        self.assertNotIn(b"\x1b]", res.stdout)

    def test_print_flag_and_subcommand_on_pty_skip_title(self) -> None:
        repo = self._init_repo("Lodestar")
        for args in (["-p", "hi"], ["--print", "hi"], ["--help"], ["models"]):
            rc, out = _run_in_pty([str(GEMINI_SCRIPT), *args], cwd=repo, env=self.base_env)
            self.assertEqual(rc, 0, msg=f"args={args}")
            self.assertEqual(OSC0_RE.findall(out), [], msg=f"args={args} emitted OSC0")

    def test_deskrun_remote_skips_local_title_and_keeps_remote_prompt(self) -> None:
        repo = self._init_repo("Lodestar")
        env = dict(self.base_env, DESKRUN_REMOTE="laptop", DESKRUN_SESSION="lodestar")
        rc, out = _run_in_pty([str(GEMINI_SCRIPT)], cwd=repo, env=env)
        self.assertEqual(rc, 0)
        self.assertEqual(OSC0_RE.findall(out), [])
        self.assertIn(b"REMOTE SESSION: started by deskrun from laptop", out)


if __name__ == "__main__":
    unittest.main()
